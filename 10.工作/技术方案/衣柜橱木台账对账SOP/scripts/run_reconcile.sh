#!/usr/bin/env bash
# 衣柜橱木台账 × starlord 接口对账 一键编排。
# 前置：四个 xlsx 已下载到 /tmp/kdocs/（下载步骤见 SOP.md 第 3 节）。
# 步骤：提取 → 补跑净化 sheet → 拉接口 → 比对 → 实时复核。
# 产出：/tmp/kdocs/out/api/{compare.json,compare-samples.json,progress-live.json,live-summary.json,live-samples.json,fuzzy-summary.json}
set -euo pipefail
cd "$(dirname "$0")"

step() { echo; echo "===== [$1] $2 ====="; }

step 1 "Excel 事件提取（全量四个台账）"
python3 extract_events.py

step 2 "补跑 kdocs 非标准 XML 的 4 个净化 sheet"
python3 extract_events.py --fix

step 3 "全量拉取接口进度（87,334 项目号，断点续跑）"
python3 api_fetch.py

step 4 "五表口径比对（2026-10 后项目）"
python3 compare.py

step 5 "实时复核闸门（结论以本步为准）"
python3 recheck_live.py

step 6 "在库&出库信息项目级模糊比对（缺项目自动补拉实时数据）"
python3 fuzzy.py

echo
echo "DONE。看结论：cat /tmp/kdocs/out/api/live-summary.json"
