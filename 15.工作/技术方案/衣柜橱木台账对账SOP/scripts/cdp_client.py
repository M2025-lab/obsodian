#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""极简 CDP WebSocket 客户端：连接无头 Edge，取解密后的 cookie / 执行 JS"""
import socket, base64, os, hashlib, json, struct, sys, urllib.request

def recv_exact(s, n):
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("socket closed")
        buf += chunk
    return buf


def ws_connect(url):
    """ws://127.0.0.1:9333/devtools/... -> socket"""
    rest = url.replace("ws://", "")
    hostport, _, path = rest.partition("/")
    host, port = hostport.split(":")
    path = "/" + path
    key = base64.b64encode(os.urandom(16)).decode()
    s = socket.create_connection((host, port), timeout=15)
    req = (f"GET {path} HTTP/1.1\r\n"
           f"Host: {host}:{port}\r\n"
           f"Upgrade: websocket\r\n"
           f"Connection: Upgrade\r\n"
           f"Sec-WebSocket-Key: {key}\r\n"
           f"Sec-WebSocket-Version: 13\r\n"
           f"Origin: http://{host}:{port}\r\n\r\n")
    s.sendall(req.encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        buf += s.recv(4096)
    status = buf.split(b"\r\n")[0]
    if b"101" not in status:
        raise ConnectionError(f"WS 握手失败: {status}")
    return s
def ws_send(s, text):
    payload = text.encode("utf-8")
    mask = os.urandom(4)
    n = len(payload)
    if n < 126:
        header = bytes([0x81, 0x80 | n])
    elif n < 65536:
        header = bytes([0x81, 0x80 | 126]) + struct.pack(">H", n)
    else:
        header = bytes([0x81, 0x80 | 127]) + struct.pack(">Q", n)
    header += mask
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    s.sendall(header + masked)


def ws_recv(s):
    """收一个完整文本消息；ping 自动回 pong；None 表示连接关闭"""
    while True:
        hdr = recv_exact(s, 2)
        opcode = hdr[0] & 0x0F
        n = hdr[1] & 0x7F
        if n == 126:
            n = struct.unpack(">H", recv_exact(s, 2))[0]
        elif n == 127:
            n = struct.unpack(">Q", recv_exact(s, 8))[0]
        masked = bool(hdr[1] & 0x80)
        mask = recv_exact(s, 4) if masked else b""
        payload = recv_exact(s, n)
        if masked:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        if opcode == 0x9:  # ping -> pong（服务器帧不带 mask）
            s.sendall(bytes([0x8A, len(payload)]) + payload)
            continue
        if opcode == 0x1:
            return payload.decode("utf-8")
        if opcode == 0x8:
            return None
def cdp_call(s, method, params=None, msg_id=1):
    payload = {"id": msg_id, "method": method}
    if params is not None:
        payload["params"] = params
    ws_send(s, json.dumps(payload))
    while True:
        raw = ws_recv(s)
        if raw is None:
            raise ConnectionError("WS 已关闭")
        msg = json.loads(raw)
        if msg.get("id") == msg_id:
            return msg


def get_page_ws():
    """从 /json/list 找第一个 page target 的 ws 地址"""
    with urllib.request.urlopen("http://127.0.0.1:9333/json/list", timeout=5) as r:
        targets = json.loads(r.read())
    for t in targets:
        if t.get("type") == "page":
            return t["webSocketDebuggerUrl"]
    raise RuntimeError("没有 page target")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "cookies"
    ws_url = get_page_ws()
    s = ws_connect(ws_url)

    if mode == "cookies":
        resp = cdp_call(s, "Network.getAllCookies", msg_id=1)
        cookies = resp.get("result", {}).get("cookies", [])
        domains = ("kdocs.cn", "wps.cn")
        for c in cookies:
            if any(d in c.get("domain", "") for d in domains):
                print(json.dumps({
                    "domain": c.get("domain"),
                    "name": c.get("name"),
                    "value": c.get("value"),
                    "path": c.get("path"),
                }, ensure_ascii=False))
        print(f"# TOTAL kdocs/wps cookies: {len(cookies)} (all: {len(resp.get('result',{}).get('cookies',[]))})",
              file=sys.stderr)
    elif mode == "eval":
        expr = sys.argv[2]
        resp = cdp_call(s, "Runtime.evaluate",
                        {"expression": expr, "returnByValue": True}, msg_id=2)
        print(json.dumps(resp, ensure_ascii=False))
    elif mode == "nav":
        import time
        url = sys.argv[2]
        wait = float(sys.argv[3]) if len(sys.argv) > 3 else 8
        cdp_call(s, "Page.enable", msg_id=10)
        cdp_call(s, "Page.navigate", {"url": url}, msg_id=11)
        time.sleep(wait)
        resp = cdp_call(s, "Runtime.evaluate",
                        {"expression": "JSON.stringify({url: location.href, title: document.title})",
                         "returnByValue": True}, msg_id=12)
        print(resp.get("result", {}).get("result", {}).get("value"))
    elif mode == "shot":
        resp = cdp_call(s, "Page.captureScreenshot", {"format": "png"}, msg_id=20)
        data = resp.get("result", {}).get("data", "")
        with open(sys.argv[2], "wb") as f:
            f.write(base64.b64decode(data))
        print("saved", sys.argv[2])
    s.close()


if __name__ == "__main__":
    main()

def sniff(url, wait=10):
    """navigate 并打印页面发出的所有 api 请求"""
    import time
    s = ws_connect(get_page_ws())
    cdp_call(s, "Page.enable", msg_id=10)
    cdp_call(s, "Network.enable", msg_id=11)
    cdp_call(s, "Page.navigate", {"url": url}, msg_id=12)
    seen = []
    t0 = time.time()
    while time.time() - t0 < wait:
        raw = ws_recv(s)
        if raw is None:
            break
        try:
            msg = json.loads(raw)
        except Exception:
            continue
        m = msg.get("method", "")
        if m == "Network.requestWillBeSent":
            u = msg["params"]["request"]["url"]
            if any(k in u for k in ("/api/", "collab", "export", "download", "file_id", "ksheet")):
                if u not in seen:
                    seen.append(u)
        if m == "Network.loadingFailed":
            pass
    s.close()
    return seen

if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "sniff":
    for u in sniff(sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 10):
        print(u)
    sys.exit(0)

def sniff_body(url, wait=12):
    """navigate，抓指定 url 子串的响应体"""
    import time
    s = ws_connect(get_page_ws())
    cdp_call(s, "Page.enable", msg_id=10)
    cdp_call(s, "Network.enable", msg_id=11)
    cdp_call(s, "Page.navigate", {"url": url}, msg_id=12)
    found = {}
    t0 = time.time()
    while time.time() - t0 < wait:
        raw = ws_recv(s)
        if raw is None:
            break
        try:
            msg = json.loads(raw)
        except Exception:
            continue
        m = msg.get("method", "")
        if m == "Network.responseReceived":
            u = msg["params"]["response"]["url"]
            rid = msg["params"]["requestId"]
            if any(k in u for k in ("open/ksheet", "session/")):
                if rid not in found:
                    found[rid] = u
        if m == "Network.loadingFinished":
            rid = msg["params"]["requestId"]
            if rid in found:
                try:
                    r = cdp_call(s, "Network.getResponseBody", {"requestId": rid}, msg_id=1000)
                    body = r.get("result", {}).get("body", "")
                    print("=== URL:", found[rid])
                    print(body[:3000])
                    print("---(truncated)---" if len(body) > 3000 else "---end---")
                except Exception as e:
                    print("=== URL:", found[rid], "ERR", e)
    s.close()

if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "sniff_body":
    sniff_body(sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 12)
    sys.exit(0)

def eval_page(expr, msg_id=2):
    s = ws_connect(get_page_ws())
    resp = cdp_call(s, "Runtime.evaluate",
                    {"expression": expr, "returnByValue": True}, msg_id=msg_id)
    s.close()
    v = resp.get("result", {}).get("result", {}).get("value")
    if v is None:
        raise RuntimeError("eval 无返回值: " + str(resp)[:300])
    return json.loads(v)


def export_flow(link_id, host="365.kdocs.cn", max_wait=240):
    """在浏览器页面上下文：POST async-export -> 轮询 asynctasks -> 返回下载 URL"""
    import time
    post = ("var x=new XMLHttpRequest();x.open('POST',"
            "'https://{h}/api/v3/office/file/{l}/async-export',false);"
            "x.setRequestHeader('Content-Type','application/json');"
            "x.send(JSON.stringify({{format:'xlsx',options:{{}},print:false}}));"
            "JSON.stringify({{status:x.status,body:x.responseText}})").format(h=host, l=link_id)
    r = eval_page(post)
    if r.get("status") != 200:
        return {"error": "POST 导出失败: %s %s" % (r.get("status"), r.get("body", "")[:200])}
    body = json.loads(r["body"])
    task_id, task_type = body.get("task_id"), body.get("task_type", "normal_export")
    t0 = time.time()
    while time.time() - t0 < max_wait:
        time.sleep(3)
        poll = ("var x=new XMLHttpRequest();x.open('GET',"
                "'https://{h}/api/v3/office/asynctasks/{tt}?id='+encodeURIComponent('{t}'),false);"
                "x.send();JSON.stringify({{status:x.status,body:x.responseText}})").format(
                    h=host, tt=task_type, t=task_id)
        pr = eval_page(poll)
        if pr.get("status") != 200:
            continue
        pb = json.loads(pr["body"])
        if pb.get("status") == "finished":
            return {"url": pb.get("data", {}).get("url"),
                    "file_id": pb.get("data", {}).get("file_id")}
        if pb.get("status") in ("failed", "error"):
            return {"error": "导出任务失败: " + str(pb)[:300]}
    return {"error": "轮询超时 %ss" % max_wait}


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "export":
    link_id = sys.argv[2]
    host = sys.argv[3] if len(sys.argv) > 3 else "365.kdocs.cn"
    # 先导航到链接建立会话
    s = ws_connect(get_page_ws())
    cdp_call(s, "Page.enable", msg_id=10)
    cdp_call(s, "Page.navigate", {"url": "https://{h}/l/{l}".format(h=host, l=link_id)}, msg_id=11)
    s.close()
    import time
    time.sleep(8)
    print(json.dumps(export_flow(link_id, host), ensure_ascii=False))
    sys.exit(0)
