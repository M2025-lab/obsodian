# -*- coding: utf-8 -*-
"""奥丁自助查询客户端：本机 Edge 登录态 -> SQL 提交/轮询/分页拉取。

用法（供其它脚本 import）：
    odin = OdinClient()
    d = odin.run(sql)          # 单次查询（<=200 行）
    r = odin.run_all(sql)      # 自动 ROW_NUMBER 分页拉全量
"""
import base64
import hashlib
import http.cookiejar
import json
import os
import sqlite3
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

from Crypto.Cipher import AES

ODIN_BASE = 'http://odin.adhoc.ke.com'
AES_KEY = b'lianjia_bigdata_'
EDGE_COOKIES = os.path.expanduser('~/Library/Application Support/Microsoft Edge/Default/Cookies')
KEYCHAIN_SERVICE = 'Microsoft Edge Safe Storage'
UA = 'Mozilla/5.0'


class OdinClient:
    def __init__(self, cookie_db=EDGE_COOKIES, service=KEYCHAIN_SERVICE, base=ODIN_BASE):
        self.base = base.rstrip('/')
        self.ck = self._load_session(cookie_db, service)

    @staticmethod
    def _decrypt_edge_value(enc, key):
        """解密 Edge v10 cookie：AES-CBC(key, iv=16空格)，去掉 32 字节域前缀。"""
        if not enc or enc[:3] != b'v10':
            return None
        p = AES.new(key, AES.MODE_CBC, b' ' * 16).decrypt(enc[3:])
        pad = p[-1]
        if not (1 <= pad <= 16 and all(x == pad for x in p[-pad:])):
            return None
        body = p[:-pad]
        if not all(32 <= x < 127 for x in body[-32:]):
            return None
        val = body[32:].decode('utf8', 'ignore')
        for sep in ('\t', '\x00'):
            if sep in val:
                val = val.split(sep, 1)[1]
                break
        if not val or not all(32 <= ord(c) < 127 for c in val):
            return None
        return val

    @classmethod
    def _load_session(cls, cookie_db, service):
        """从本机 Edge 取有效 .ke.com 会话 cookie；失效时尝试 CAS TGC 刷新。"""
        con = sqlite3.connect('file:' + cookie_db + '?mode=ro', uri=True)
        pw = subprocess.check_output(
            ['security', 'find-generic-password', '-s', service, '-w']
        ).strip()
        key = hashlib.pbkdf2_hmac('sha1', pw, b'saltysalt', 1003, 16)
        cks = []
        for h, n, e in con.execute(
            "select host_key,name,encrypted_value from cookies where host_key like '%.ke.com'"
        ):
            v = cls._decrypt_edge_value(e, key)
            if v:
                cks.append((h, n, v))
        con.close()
        ck = '; '.join(
            f'{n}={v}' for h, n, v in cks
            if h == '.ke.com' and n in ('lianjia_ssid', 'factory_token', 'session_id')
        )
        if cls._is_logged_in(ck):
            return ck
        # 尝试用 login.ke.com 的 TGC 走 CAS 换票
        ck2 = cls._cas_refresh(cks)
        if ck2 and cls._is_logged_in(ck2):
            return ck2
        raise RuntimeError('未在本机 Edge 找到有效 .ke.com 登录态，请先在浏览器登录 odin 或 login.ke.com')

    @staticmethod
    def _is_logged_in(ck):
        if not ck:
            return False
        try:
            req = urllib.request.Request(
                ODIN_BASE + '/api/get-settings', headers={'User-Agent': UA, 'Cookie': ck}
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read()).get('errno') == 0
        except Exception:
            return False

    @staticmethod
    def _cas_refresh(cks):
        tgc = '; '.join(f'{n}={v}' for h, n, v in cks if h == 'login.ke.com' and n.startswith('TGC'))
        if not tgc:
            return None
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        opener = urllib.request.build_opener(NoRedirect)
        url = 'https://login.ke.com/login?service=' + urllib.parse.quote(
            'http://backend.adhoc.ke.com:80/login/cas', safe=''
        )
        req = urllib.request.Request(url, headers={'User-Agent': UA, 'Cookie': tgc})
        try:
            opener.open(req, timeout=10)
        except urllib.error.HTTPError as e:
            loc = e.headers.get('Location')
            if not loc or 'ticket=' not in loc:
                return None
            cj = http.cookiejar.CookieJar()
            full = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
            try:
                full.open(urllib.request.Request(loc, headers={'User-Agent': UA}), timeout=10)
            except urllib.error.HTTPError:
                pass
            return '; '.join(f'{c.name}={c.value}' for c in cj if c.name in ('lianjia_ssid', 'factory_token'))
        return None

    @staticmethod
    def enc_sql(sql):
        """与前端 aa() 一致：AES-ECB + PKCS7 + base64。"""
        raw = sql.encode('utf8')
        pad = 16 - len(raw) % 16
        return base64.b64encode(
            AES.new(AES_KEY, AES.MODE_ECB).encrypt(raw + bytes([pad]) * pad)
        ).decode()

    def api(self, path, payload=None, method='POST', timeout=60):
        data = json.dumps(payload).encode('utf8') if payload is not None else None
        req = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={
                'User-Agent': UA,
                'Content-Type': 'application/json',
                'X-Requested-With': 'XMLHttpRequest',
                'Cookie': self.ck,
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())

    def submit(self, sql, engine='默认引擎', queue='hue', project_id=0,
               store='Hive', cluster_id='100'):
        return self.api('/api/query/v2/linePermit', {
            'sql': self.enc_sql(sql), 'engine': engine, 'queueType': queue,
            'projectId': project_id, 'dataStoreName': store, 'clusterId': cluster_id,
        })

    def wait(self, qid, max_wait=240, interval=3):
        t0 = time.time()
        while time.time() - t0 < max_wait:
            d = self.api('/api/query/progress/v2', {'queryid': qid}).get('data') or {}
            if d.get('queryJobStatus') == 'SUCCESS' or d.get('state') == 100:
                return d
            if d.get('msg'):
                raise RuntimeError(f'查询 {qid} 失败: {d.get("msg")}')
            time.sleep(interval)
        raise TimeoutError(f'查询 {qid} 超时')

    def result(self, qid):
        """结果接口最多返回前 200 行；lineNumber 为总行数。"""
        return self.api('/api/history/get-query-data', {'queryid': qid}, 'POST').get('data') or {}

    def run(self, sql, max_wait=240):
        res = self.submit(sql)
        if res.get('errno') != 0:
            raise RuntimeError('提交失败: ' + str(res.get('errmsg')))
        qid = res['data']['queryId']
        self.wait(qid, max_wait)
        d = self.result(qid)
        d['queryId'] = qid
        return d

    def run_all(self, sql, max_wait=240, page_size=200, order_by=None):
        """按 ROW_NUMBER 分页拉取全量（结果接口单次上限 200 行）。"""
        sql = sql.strip().rstrip(';')
        # 直接用原 SQL 执行：结果接口最多返回 200 行，但 lineNumber 是全量
        first = self.run(sql, max_wait)
        total = int(first.get('lineNumber') or 0)
        if total == 0:
            return {'rows': [], 'lineNumber': 0, 'pages': [], 'headers': first.get('headers')}
        if total <= page_size:
            d = self.run(sql, max_wait)
            return {'rows': d.get('results', []), 'lineNumber': total,
                    'pages': [d['queryId']], 'headers': d.get('headers')}
        # 无 ORDER BY 时加了 LIMIT 会打乱行顺序，用 ROW_NUMBER 固定顺序
        if order_by:
            rn_sql = f'SELECT * FROM (SELECT *, ROW_NUMBER() OVER (ORDER BY {order_by}) AS rn FROM ({sql}) sub) t'
        else:
            rn_sql = f'SELECT * FROM (SELECT *, ROW_NUMBER() OVER () AS rn FROM ({sql}) sub) t'
        rows, pages = [], []
        for start in range(1, total + 1, page_size):
            end = min(start + page_size - 1, total)
            d = self.run(f'{rn_sql} WHERE rn BETWEEN {start} AND {end} ORDER BY rn', max_wait)
            part = d.get('results', [])
            rows.extend(part)
            pages.append({'start': start, 'end': end, 'queryId': d['queryId'], 'rows': len(part)})
            if len(part) != end - start + 1:
                raise RuntimeError(f'分页 {start}-{end} 行数不符: {len(part)}')
        return {'rows': rows, 'lineNumber': total, 'pages': pages, 'headers': first.get('headers')}
