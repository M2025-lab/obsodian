#!/usr/bin/env bash
# 下载四个 kdocs 线上台账到 /tmp/kdocs/（文件名与 extract_events.py ALL_FILES 一致）。
# 依赖：本机 Edge 已登录 kdocs（365.kdocs.cn / www.kdocs.cn）。
# 用法：./download_kdocs.sh          下载全部四个
#       ./download_kdocs.sh 衣柜到货进度  只下载指定文档
set -euo pipefail
cd "$(dirname "$0")"

DATA_DIR="${KDOCS_DATA_DIR:-/tmp/kdocs}"
mkdir -p "$DATA_DIR"

EDGE="/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
PORT=9333

start_edge() {
  if curl -s -m 2 "http://127.0.0.1:${PORT}/json/version" >/dev/null 2>&1; then
    echo "Edge CDP 已在 ${PORT} 运行，复用。"
    return
  fi
  echo "复制 Edge 配置到 /tmp/edge_kdocs（避免与前台 Edge 抢 profile 锁）…"
  SRC="$HOME/Library/Application Support/Microsoft Edge"
  rm -rf /tmp/edge_kdocs && mkdir -p /tmp/edge_kdocs
  cp "$SRC/Local State" /tmp/edge_kdocs/ 2>/dev/null || true
  rsync -a \
    --exclude 'Cache' --exclude 'Code Cache' --exclude 'GPUCache' \
    --exclude 'Service Worker' --exclude 'DawnCache' --exclude 'GrShaderCache' \
    --exclude 'ShaderCache' --exclude 'GraphiteDawnCache' \
    --exclude 'History' --exclude 'History-journal' --exclude 'Visited Links' \
    --exclude 'Session Storage' --exclude 'Media Cache' \
    "$SRC/Default/" /tmp/edge_kdocs/Default/ && echo "profile 复制完成"
  "$EDGE" --headless=new --remote-debugging-port=$PORT --user-data-dir=/tmp/edge_kdocs \
    --no-first-run --no-default-browser-check --disable-gpu --disable-extensions \
    --disable-background-networking about:blank >/tmp/edge_headless.log 2>&1 &
  for i in $(seq 1 30); do
    curl -s -m 2 "http://127.0.0.1:${PORT}/json/version" >/dev/null 2>&1 && { echo "CDP ready (${i}s)"; return; }
    sleep 1
  done
  echo "[!!] Edge 启动超时，看 /tmp/edge_headless.log" >&2; exit 1
}

# 文档名 分享链接 host
download_one() {
  local name="$1" link="$2" host="$3" link_id out
  link_id="${link##*/l/}"
  out="$DATA_DIR/$name.xlsx"
  echo "--- 导出 $name（$host $link_id）…"
  local resp
  resp=$(python3 cdp_client.py export "$link_id" "$host")
  echo "$resp" | python3 -c 'import json,sys; j=json.load(sys.stdin); sys.exit(0 if "url" in j else 1)' \
    || { echo "[!!] 导出失败：$resp" >&2; return 1; }
  local url
  url=$(echo "$resp" | python3 -c 'import json,sys; print(json.load(sys.stdin)["url"])')
  echo "下载中…"
  curl -sL -o "$out" "$url"
  ls -lh "$out"
}

start_edge

# 文档名 分享链接 host（macOS bash 3.2 无关联数组，用三个并列数组）
NAMES=(衣柜到货进度 欧派接龙送货表 橱木设计师返补下单台账 橱木下单新台账)
LINKS=(https://www.kdocs.cn/l/clgEYiDwrGo8 https://365.kdocs.cn/l/cjiLv5GUE4Pj https://www.kdocs.cn/l/cbsmlzZL18Xm https://365.kdocs.cn/l/cfxgUqaLzVfZ)
HOSTS=(www.kdocs.cn 365.kdocs.cn www.kdocs.cn 365.kdocs.cn)

if [ "$#" -gt 0 ]; then
  for name in "$@"; do
    found=""
    for i in "${!NAMES[@]}"; do
      if [ "${NAMES[$i]}" = "$name" ]; then
        download_one "$name" "${LINKS[$i]}" "${HOSTS[$i]}"
        found=1
      fi
    done
    [ -n "$found" ] || { echo "[!!] 未知文档：$name" >&2; exit 1; }
  done
else
  for i in "${!NAMES[@]}"; do
    download_one "${NAMES[$i]}" "${LINKS[$i]}" "${HOSTS[$i]}"
  done
fi
echo "DONE → $DATA_DIR"
