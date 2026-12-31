#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实时复核闸门：对账结论落定前，把匹配项目重打一遍接口，只对实时数据跑比对。

为什么必须跑（2026-12-22 实测教训）：接口当天回写，快照会出假"滞后/差异"——
快照里 7 行"接口备货中、Excel 已送货"当晚实时复核全部已推进（4 已送货/1 齐了/2 已排线）。
所以任何差异结论前必须实时复核，只有实时数据仍不一致才算真问题。

流程：
1. 读快照 progress-rows.jsonl，找 2026-10 后 + 五表可匹配的项目集合；
2. 对这批项目实时重打接口（200/批），落盘 progress-live.json；
3. 复用 compare.py 的 compare_rows 只对实时行跑五节点比对；
4. 输出 out/api/live-summary.json + live-samples.json 并打印。

用法：python3 recheck_live.py [--batch 200] [--all]   （--all = 不重打接口，直接用已有 progress-live.json）
"""

import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from compare import (  # noqa: E402
    API, PROJ_202610, NODES, load_excel, load_api, candidates_for, compare_rows)

API_URL = "http://preview-starlord.home.ke.com/task-supplier/progress/query-by-plan"
LIVE_PATH = os.path.join(API, "progress-live.json")
def matched_projects(sub2recs, proj2recs):
    """快照里 2026-10 后 + 五表可匹配的接口行 → 项目集合（实时复核范围）。"""
    projs = set()
    nrows = 0
    for r in load_api():
        p = r["project"]
        if PROJ_202610.match(p) and candidates_for(r, sub2recs, proj2recs):
            projs.add(p)
            nrows += 1
    return projs, nrows


def fetch_live(projs, batch=200):
    """批量实时调用接口，返回 progressList 全部行。"""
    projs = sorted(projs)
    live = []
    for i in range(0, len(projs), batch):
        part = projs[i:i + batch]
        req = urllib.request.Request(
            API_URL,
            data=json.dumps({"projectOrderIds": part}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST")
        for attempt in range(3):
            try:
                j = json.loads(urllib.request.urlopen(req, timeout=120).read())
                if j.get("code") != 2000:
                    raise RuntimeError("code=%s msg=%s" % (j.get("code"), j.get("message")))
                break
            except Exception as e:
                if attempt == 2:
                    raise
                print("[retry %d] %s" % (attempt + 1, e), file=sys.stderr, flush=True)
                time.sleep(2 * (attempt + 1))
        live += (j.get("data", {}).get("progressList") or [])
        print("[%d/%d] +%d 行" % (i // batch + 1, (len(projs) + batch - 1) // batch,
                                  len(j.get("data", {}).get("progressList") or [])), flush=True)
    return live
def main():
    use_cached = "--all" in sys.argv[1:] or "--cached" in sys.argv[1:]
    batch = 200
    for a in sys.argv[1:]:
        if a.startswith("--batch="):
            batch = int(a.split("=", 1)[1])

    sub2recs, proj2recs = load_excel()
    projs, nrows = matched_projects(sub2recs, proj2recs)
    print("快照匹配：%d 个项目 / %d 行" % (len(projs), nrows), flush=True)

    if use_cached and os.path.exists(LIVE_PATH):
        live = json.load(open(LIVE_PATH, encoding="utf-8"))
        print("使用已有实时数据 %s（%d 行）" % (LIVE_PATH, len(live)), flush=True)
    else:
        live = fetch_live(projs, batch=batch)
        with open(LIVE_PATH, "w", encoding="utf-8") as f:
            json.dump(live, f, ensure_ascii=False)
        print("实时数据落盘 %s（%d 行）" % (LIVE_PATH, len(live)), flush=True)

    live_rows = []
    for r in live:
        p = str(r.get("projectOrderId"))
        if not PROJ_202610.match(p):
            continue
        live_rows.append({
            "project": p, "orderNo": r.get("orderNo") or "",
            "progress": r.get("progress"), "material": r.get("materialName") or "",
            "supplierOrderNo": r.get("supplierOrderNo") or "",
            "plans": [(pl["taskType"], (pl.get("expectedTime") or "")[:10],
                       (pl.get("factTime") or "")[:10]) for pl in r["plans"]],
        })
    summary, samples = compare_rows(live_rows, sub2recs, proj2recs)
    with open(os.path.join(API, "live-summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    with open(os.path.join(API, "live-samples.json"), "w", encoding="utf-8") as f:
        json.dump(samples, f, ensure_ascii=False, indent=2)

    print("\n=== 实时复核结果（此结果才是下结论的依据） ===")
    print("实时匹配行：%d | 来源sheet：%s" % (summary["matched"], summary["sheets_hit"]))
    for n, _, _, _ in NODES:
        s = summary["node_side"][n]
        print("%-16s api=%-3d excel=%-3d both=%-3d %s"
              % (n, s["api"], s["excel"], s["both"], summary["node_buckets"][n]))
    print("备货：%s" % summary["stocking_checks"])
    print("备货成功vs交期：%s" % summary["stocked_vs_plan"])
    print("\n=== 差异样例（实时仍不一致的才是真问题） ===")
    shown = 0
    for k, v in samples.items():
        if k.endswith("excel有_api无"):
            continue
        for x in v[:6]:
            print(k, x)
            shown += 1
    if shown == 0:
        print("（无差异样例）")


if __name__ == "__main__":
    main()
