#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""五表口径比对：Excel 提取结果 vs starlord 接口进度数据（2026-10 之后项目）。

口径（2026-12-23 五次修订定稿）：
- 项目单号内嵌日期 >= 2026-10（正则 8261[012]）；
- Excel 只取五个表：衣柜接龙正单 / 衣柜在库&出库信息 / 反补到货时间（新） / 衣柜返补 / 橱柜返补；
- 不关注「接口有、Excel 无」的单边漏记，只比两边都有值的时间差；
- 接口 orderNo 有 19 位履约子单号与供应商单号（BWZS-… 等）双形态，两种都能匹配；
- factTime 优先：每个任务节点先看 factTime，有值以事实为准；没值才回退 expectedTime；
- 最新节点：备货→进仓→送货 顺序推进，只比最新一个已发生节点（已送货单不比备货/进仓/计划列）。

输出（/tmp/kdocs/out/api/）：
  compare.json          汇总统计
  compare-samples.json  差异样例
"""

import collections
import json
import os
import re
from datetime import datetime

OUT = "/tmp/kdocs/out"
API = os.path.join(OUT, "api")
d19 = re.compile(r"^\d{19}$")
PROJ_202610 = re.compile(r"^8261[012]\d{13}$")
ALLOWED_SHEETS = ("衣柜接龙正单", "衣柜在库&出库信息", "反补到货时间（新）",
                  "衣柜返补", "橱柜返补")
# 五个比对节点 ↔ 两侧字段（2026-12-23 五次修订：factTime 优先 + 最新节点闸门）
# 每个任务先看 factTime：有值以事实为准，没值才回退 expectedTime。
# 工厂交期  = task8.fact→expected   ↔ expected_production / expected_ship（供应商计划，恒比）
# 进仓入库  = task14.fact           ↔ arrival
# 预计入库  = task14.fact→expected  ↔ expected_delivery / expected_to_site
# 送货      = task5.fact            ↔ delivery_date / to_site（不含送达/签收——那是签收口径）
# 预计到工地 = task5.fact→expected  ↔ expected_to_site / expected_booking / expected_delivery
# 最新节点激活（compare_rows 内）：
#   已送货(t5 fact 有) → 只比 送货；齐了(t14 fact 有) → 只比 进仓入库；
#   两者都无（备货中/已排线）→ 比 预计入库 + 预计到工地。
NODES = [
    ("工厂交期", 8, "fact-first", ["expected_production", "expected_ship"]),
    ("进仓入库", 14, "fact", ["arrival"]),
    ("预计入库", 14, "fact-first", ["expected_delivery", "expected_to_site"]),
    ("送货", 5, "fact", ["delivery_date", "to_site"]),
    ("预计到工地", 5, "fact-first", ["expected_to_site", "expected_booking", "expected_delivery"]),
]
STOCK_EVENTS = {"stocking", "stocked"}

def load_excel():
    """读 records-*.jsonl，只留五表记录；建 sub_order / project_id 两级索引。"""
    sub2recs = collections.defaultdict(list)
    proj2recs = collections.defaultdict(list)
    for fn in sorted(os.listdir(OUT)):
        if not fn.startswith("records-") or not fn.endswith(".jsonl"):
            continue
        with open(os.path.join(OUT, fn), encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if not any(s in r["sheet"] for s in ALLOWED_SHEETS):
                    continue
                pid = r.get("project_id")
                rec = {
                    "sheet": r["sheet"],
                    "supplier_orders": {k: v for k, v in (r.get("supplier_orders") or {}).items()},
                    "status": r.get("status") or {},
                    "events": [(e["type"], e["time"][:10]) for e in r["events"]],
                }
                if r.get("sub_order"):
                    sub2recs[r["sub_order"]].append(rec)
                if pid and not r.get("sub_order"):
                    proj2recs[pid].append(rec)
    return sub2recs, proj2recs
def load_api(path=os.path.join(API, "progress-rows.jsonl")):
    """读接口落盘数据。不过滤 orderNo 形态：19 位子单与供应商单号（BWZS-…）都保留。"""
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            rows.append({
                "project": str(r["projectOrderId"]), "orderNo": r["orderNo"],
                "progress": r["progress"], "material": r.get("materialName") or "",
                "supplierOrderNo": r.get("supplierOrderNo") or "",
                "plans": [(p["taskType"], (p.get("expectedTime") or "")[:10],
                           (p.get("factTime") or "")[:10]) for p in r["plans"]],
            })
    return rows
def candidates_for(row, sub2recs, proj2recs):
    """同一货单的 Excel 记录 = 同号履约子单行 + 同项目同供应商主单号行。

    项目级匹配两个键都试：接口 supplierOrderNo ∈ 供应商主单号列，或
    接口 orderNo 本身就是供应商单号形态（BWZS-… 返补单，直接对上「反补单号/三方主单号」列）。
    """
    recs = list(sub2recs.get(row["orderNo"], []))
    for r in proj2recs.get(row["project"], []):
        vals = set(r["supplier_orders"].values())
        if (row["supplierOrderNo"] and row["supplierOrderNo"] in vals) or row["orderNo"] in vals:
            recs.append(r)
    return recs


def days(a, b):
    try:
        return (datetime.strptime(b, "%Y-%m-%d") - datetime.strptime(a, "%Y-%m-%d")).days
    except ValueError:
        return None
def compare_rows(rows, sub2recs, proj2recs):
    """对一组接口行跑五节点比对。rows 已过滤为 2026-10 后项目。

    返回 (summary, samples)。recheck_live.py 复用本函数对实时数据再跑一遍。
    """
    node_buckets = {n: collections.Counter() for n, _, _, _ in NODES}
    node_side = {n: {"api": 0, "excel": 0, "both": 0} for n, _, _, _ in NODES}
    stocking_checks = collections.Counter()
    stocked_vs_plan = collections.Counter()
    sheets_hit = collections.Counter()
    samples = collections.defaultdict(list)
    matched = 0

    def add_sample(key, row, info, limit=8):
        if len(samples[key]) < limit:
            samples[key].append({"project": row["project"], "orderNo": row["orderNo"],
                                 "progress": row["progress"], **info})

    for row in rows:
        recs = candidates_for(row, sub2recs, proj2recs)
        if not recs:
            continue
        matched += 1
        for rec in recs:
            sheets_hit[rec["sheet"]] += 1
        evs = collections.defaultdict(set)
        for rec in recs:
            for t, d in rec["events"]:
                evs[t].add(d)
        plan_map = {}  # taskType -> {"expected": ..., "fact": ...}
        for t, e, f in row["plans"]:
            m = plan_map.setdefault(t, {"expected": "", "fact": ""})
            if e:
                m["expected"] = e
            if f:
                m["fact"] = f

        # 最新节点闸门（2026-12-23 五次修订）：备货→进仓→送货 顺序推进，
        # 只比最新一个已发生节点；已送货单不比备货/进仓/计划列（历史节点+陈旧计划）。
        t5f = plan_map.get(5, {}).get("fact", "")
        t14f = plan_map.get(14, {}).get("fact", "")
        if t5f:
            active = {"送货"}
        elif t14f:
            active = {"进仓入库"}
        else:
            active = {"预计入库", "预计到工地"}

        for name, tt, kind, evtypes in NODES:
            if name != "工厂交期" and name not in active:
                continue
            pm = plan_map.get(tt, {"expected": "", "fact": ""})
            if kind == "fact":
                api_d, api_src = pm["fact"], "fact"
            else:  # fact-first：先看 factTime，没值才回退 expectedTime
                api_d = pm["fact"] or pm["expected"]
                api_src = "fact" if pm["fact"] else "expected"
            ev_dates = set()
            for et in evtypes:
                ev_dates |= evs.get(et, set())
            if api_d:
                node_side[name]["api"] += 1
            if ev_dates:
                node_side[name]["excel"] += 1
            if api_d and ev_dates:
                node_side[name]["both"] += 1
                diffs = [x for x in (days(api_d, d) for d in ev_dates) if x is not None]
                if not diffs:
                    continue
                best = min(diffs, key=abs)
                bucket = ("完全一致" if best == 0 else "差1天" if abs(best) == 1
                          else "差2天" if abs(best) == 2 else "差3-7天" if abs(best) <= 7
                          else "差>7天")
                node_buckets[name][bucket] += 1
                if best != 0:
                    add_sample(name + ".差异", row,
                               {"api_time": api_d, "api_src": api_src,
                                "excel_dates": sorted(ev_dates),
                                "best": best, "sheets": [x["sheet"] for x in recs]})
            # 单边：只采样「Excel 有、接口无」；「接口有、Excel 无」不关注
            elif ev_dates:
                add_sample(name + ".excel有_api无", row,
                           {"excel_dates": sorted(ev_dates),
                            "sheets": [x["sheet"] for x in recs]})

        if row["progress"] == "备货中":
            if evs.get("stocked"):
                stocking_checks["接口备货中_Excel已备货成功"] += 1
                add_sample("接口备货中_Excel已备货成功", row,
                           {"stocked": sorted(evs["stocked"])})
            elif evs.keys() & {"stocking"}:
                stocking_checks["接口备货中_Excel备货中(一致)"] += 1
            else:
                stocking_checks["接口备货中_Excel无备货事件"] += 1
        # 备货成功vs交期：只对「尚无任何事实」的在途单（备货中/已排线）算；
        # 已送货/已进仓单的备货时间是历史节点，按最新节点口径不再比对。
        if not t5f and not t14f:
            t8m = plan_map.get(8, {"expected": "", "fact": ""})
            t8 = t8m["fact"] or t8m["expected"]  # 同样 factTime 优先
            if t8 and evs.get("stocked"):
                diffs = [x for x in (days(t8, d) for d in evs["stocked"]) if x is not None]
                if diffs:
                    best = min(diffs, key=abs)
                    bucket = ("完全一致" if best == 0 else "差1天" if abs(best) == 1
                              else "差2-3天" if abs(best) <= 3 else "差4-7天" if abs(best) <= 7
                              else "差>7天")
                    stocked_vs_plan[bucket] += 1
                    if abs(best) > 3:
                        add_sample("备货成功vs工厂交期差异", row,
                                   {"t8": t8, "stocked": sorted(evs["stocked"]), "best": best})

    summary = {
        "rows_in": len(rows),
        "matched": matched,
        "matched_19digit": sum(1 for r in rows if d19.match(r["orderNo"])
                               and candidates_for(r, sub2recs, proj2recs)),
        "sheets_hit": dict(sheets_hit),
        "node_side": node_side,
        "node_buckets": {k: dict(v) for k, v in node_buckets.items()},
        "stocking_checks": dict(stocking_checks),
        "stocked_vs_plan": dict(stocked_vs_plan),
    }
    return summary, samples


def main():
    sub2recs, proj2recs = load_excel()
    api_all = load_api()
    api_rows = [r for r in api_all if PROJ_202610.match(r["project"])]
    print("接口全量行 %d，2026-10 后项目 %d（Excel 仅五表）" % (len(api_all), len(api_rows)), flush=True)
    summary, samples = compare_rows(api_rows, sub2recs, proj2recs)
    with open(os.path.join(API, "compare.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    with open(os.path.join(API, "compare-samples.json"), "w", encoding="utf-8") as f:
        json.dump(samples, f, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
