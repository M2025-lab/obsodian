#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""项目级模糊比对：衣柜在库&出库信息（无主单号列，唯一能比的方式）。

该表 53 行（2026-10 后项目）没有任何主单号字段，与接口无精确关联键，
只能按项目取该项目全部货单的最近事实日期来比：
  到货日期 vs 该项目全部 task14.fact（min-abs 最近）
  送货日期 vs 该项目全部 task5.fact（min-abs 最近）

同样受实时复核闸门约束：只对实时数据（progress-live.json）比，
缺的项目自动补拉（覆盖了 matched 项目之外的 在库&出库 项目）。
"""

import collections
import json
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from compare import OUT, API, PROJ_202610  # noqa: E402
from recheck_live import LIVE_PATH, fetch_live  # noqa: E402

SHEET_KW = "衣柜在库&出库信息"


def load_zaiku_rows():
    """在库&出库信息表 2026-10 后项目的行 → (project, 到货日期, 送货日期)。"""
    rows = []
    for fn in sorted(os.listdir(OUT)):
        if not fn.startswith("records-") or not fn.endswith(".jsonl"):
            continue
        with open(os.path.join(OUT, fn), encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                pid = r.get("project_id") or ""
                if SHEET_KW not in r["sheet"] or not PROJ_202610.match(pid):
                    continue
                evs = {e["type"]: e["time"][:10] for e in r["events"]}
                rows.append((pid, evs.get("arrival", ""), evs.get("delivery_date", "")))
    return rows
# TODO: load_zaiku_rows
def ensure_live(needed):
    """progress-live.json 缺的项目实时补拉，合并落盘，返回完整 live 行列表。"""
    live = json.load(open(LIVE_PATH, encoding="utf-8")) if os.path.exists(LIVE_PATH) else []
    have = {str(r.get("projectOrderId")) for r in live}
    missing = sorted(p for p in needed if p not in have)
    if missing:
        print("实时补拉 %d 个在库&出库项目…" % len(missing), flush=True)
        live += fetch_live(missing)
        with open(LIVE_PATH, "w", encoding="utf-8") as f:
            json.dump(live, f, ensure_ascii=False)
    return live


def p2facts(live):
    p2t14, p2t5 = collections.defaultdict(set), collections.defaultdict(set)
    for r in live:
        p = str(r.get("projectOrderId"))
        for pl in r["plans"]:
            fact = (pl.get("factTime") or "")[:10]
            if not fact:
                continue
            if pl["taskType"] == 14:
                p2t14[p].add(fact)
            if pl["taskType"] == 5:
                p2t5[p].add(fact)
    return p2t14, p2t5


def best_diff(d, ds):
    if not d or not ds:
        return None
    try:
        return min(abs((datetime.strptime(x, "%Y-%m-%d")
                        - datetime.strptime(d, "%Y-%m-%d")).days) for x in ds)
    except ValueError:
        return None


def bucket(d):
    return "一致" if d == 0 else ("差1-7天" if d <= 7 else "差>7天")
def main():
    rows = load_zaiku_rows()
    live = ensure_live({p for p, _, _ in rows})
    p2t14, p2t5 = p2facts(live)

    arr, dlv, miss = collections.Counter(), collections.Counter(), 0
    for p, arrival, delivery in rows:
        t14s, t5s = p2t14.get(p, set()), p2t5.get(p, set())
        if not t14s and not t5s:
            miss += 1
            continue
        if arrival:
            if not t14s:
                arr["接口无t14"] += 1
            else:
                d = best_diff(arrival, t14s)
                arr["接口无t14" if d is None else bucket(d)] += 1
        if delivery:
            if not t5s:
                dlv["接口无t5"] += 1
            else:
                d = best_diff(delivery, t5s)
                dlv["接口无t5" if d is None else bucket(d)] += 1

    summary = {
        "zaiku_rows": len(rows),
        "到货日期_vs_t14fact": dict(arr),
        "送货日期_vs_t5fact": dict(dlv),
        "项目在接口无任何t14t5事实": miss,
    }
    with open(os.path.join(API, "fuzzy-summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
