#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""比对 queryPushPools 四板块快照（plan_api.jsonl）与 Excel 台账对应列（v2 全源版）。

板块 → 源表（多候选，按优先级）：
  rework_arrival   ← 橱木设计师返补下单台账.xlsx[sanitized]：
                       反补到货时间（新）·H 预计到工地时间（新流程，优先）
                       衣柜返补 / 橱柜返补 ·预计送至工地时间（老流程）
  stock_unsent     ← 欧派接龙送货表.xlsx：
                       正单衣柜在库&出库* ·到货日期
                       橱衣柜反补在库未送* ·到货日期
                       橱柜到库* ·到货日期
  main_order_inbound ← 衣柜到货进度.xlsx「衣柜接龙正单」E 列（文件缺失 → BLOCKED）
  tomorrow_delivery   ← 排线表（无本地源 → 跳过）

日期口径：payload planDate 为 UTC（16:00Z = 北京次日 00:00），按 UTC+8 换算取日期。
"""
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta

import openpyxl

DATA_DIR = "/tmp/kdocs"
PLAN_API = "/tmp/kdocs/out/plan_api.jsonl"

def parse_excel_date(v):
    """Excel 日期单元格 → 'YYYY-MM-DD' 或 None（清洗 #N/A 等脏值）。"""
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, (int, float)):
        if 20000 < v < 60000:
            return (datetime(1899, 12, 30) + timedelta(days=int(v))).strftime("%Y-%m-%d")
        return None
    s = str(v).strip()
    if not s or s.lower() in ("#n/a", "#ref!", "#ref", "none", "无"):
        return None
    m = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})", s)
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (2015 <= y <= 2035) or not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return "%04d-%02d-%02d" % (y, mo, d)


def bj_date(utc_str):
    """planDate '2026-11-04T16:00:00.000+0000' → 北京日期 'YYYY-MM-DD'。"""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})", utc_str)
    if not m:
        return None
    dt = datetime(*[int(x) for x in m.groups()]) + timedelta(hours=8)
    return dt.strftime("%Y-%m-%d")


def norm_pid(s):
    """单元格值 → 数字串（去后缀）；优先 16-18 位。"""
    if not s:
        return ""
    s = str(s).strip()
    if s.lower() in ("#n/a", "#ref!", "none", ""):
        return ""
    if re.fullmatch(r"\d+\.0", s):
        s = s[:-2]
    m = re.search(r"\d{16,18}", s)
    return m.group(0) if m else ""
def scan_sheet(path, sheet_prefix, key_col, date_cols, header_row=1,
               extra_cols=(), sheet_blacklist=("_xlnm.", "microsoft.com", "WebWps")):
    """按 sheet 名前缀匹配扫描 → {pid: [ {sheet, 各日期列, 附加列} ]}。
    header_row=1 表示表头在第 1 行（衣柜/橱柜返补为第 2 行）。"""
    idx = defaultdict(list)
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        for sheetname in wb.sheetnames:
            if any(b in sheetname for b in sheet_blacklist):
                continue
            if not sheetname.startswith(sheet_prefix):
                continue
            ws = wb[sheetname]
            col_map = {}
            for ri, row in enumerate(ws.iter_rows(values_only=True), 1):
                if ri < header_row:
                    continue
                if ri == header_row:
                    for i, h in enumerate(row):
                        if h is not None:
                            col_map.setdefault(str(h).strip(), i)
                    continue
                ki = col_map.get(key_col)
                if ki is None or ki >= len(row):
                    continue
                pid = norm_pid(row[ki])
                if not pid:
                    continue
                d = {"sheet": sheetname}
                for dc in date_cols:
                    ci = col_map.get(dc)
                    d[dc] = (parse_excel_date(row[ci])
                             if ci is not None and ci < len(row) else None)
                for ec in extra_cols:
                    ci = col_map.get(ec)
                    d[ec] = (str(row[ci]).strip()
                             if ci is not None and ci < len(row) else "")
                idx[pid].append(d)
    finally:
        wb.close()
    return dict(idx)
def load_plan():
    sect_map = {"mainOrderInbound": "main_order_inbound", "stockUnsent": "stock_unsent",
                "reworkArrival": "rework_arrival", "tomorrowDelivery": "tomorrow_delivery"}
    rows = []
    with open(PLAN_API, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                r["s"] = sect_map.get(r["s"], r["s"])
                rows.append(r)
    return rows


def compare_section(rows, section, sources, label):
    """sources: [(label, idx, date_col)]，逐行判 一致/不一致/无匹配行，返回明细列表。"""
    cnt = defaultdict(int)
    details = []
    for r in rows:
        if r["s"] != section:
            continue
        plan_bj = bj_date(r["plan"])
        found = {}
        for src_label, idx, dcol in sources:
            for m in idx.get(r["pid"], []):
                if m.get(dcol):
                    found.setdefault(src_label, set()).add(m[dcol])
        if not found:
            cnt["无匹配行"] += 1
            details.append(("无匹配行", r, plan_bj, "", ""))
            continue
        all_dates = sorted({d for s in found.values() for d in s})
        hit = [lbl for lbl, ds in found.items() if plan_bj in ds]
        if hit:
            cnt["一致"] += 1
            details.append(("一致(%s)" % "+".join(hit), r, plan_bj,
                            plan_bj, ""))
        else:
            cnt["不一致"] += 1
            excel_show = " | ".join("%s:%s" % (lbl, "/".join(sorted(ds)))
                                    for lbl, ds in found.items())
            details.append(("不一致", r, plan_bj, all_dates[0], excel_show))
    print("== %s：共%d %s"
          % (label, sum(cnt.values()), " ".join("%s%d" % kv for kv in cnt.items())))
    return details


def main():
    rows = load_plan()
    print("快照行数:", len(rows))
    # planDate 时刻分布检查（确认 +8h 换算口径）
    hours = defaultdict(int)
    for r in rows:
        m = re.search(r"T(\d{2}):", r["plan"])
        hours[m.group(1)] += 1
    print("planDate UTC 时刻分布:", dict(hours))

    results = {}

    blocked = [r for r in rows if r["s"] == "main_order_inbound"]
    print("== 正单预计进仓：%d 行 —— 源表 衣柜到货进度.xlsx 未下载（分享链接已关闭），无法比对"
          % len(blocked))
    results["main_order_inbound"] = blocked

    td = [r for r in rows if r["s"] == "tomorrow_delivery"]
    print("== 明日送货：%d 行 —— 源表为排线表（人工 Excel，本地无源），跳过" % len(td))
    results["tomorrow_delivery"] = td

    # ---- 返补预计到工地 ----
    san = DATA_DIR + "/橱木设计师返补下单台账.xlsx.sanitized.xlsx"
    idx_new = scan_sheet(san, "反补到货时间（新）", "项目单号",
                         ["预计到工地时间"], header_row=1,
                         extra_cols=["品类", "供应商", "工厂交期", "状态"])
    idx_yifan = scan_sheet(san, "衣柜返补", "项目ID",
                           ["预计送至工地时间"], header_row=2,
                           extra_cols=["客户姓名", "反补产品"])
    idx_chufan = scan_sheet(san, "橱柜返补", "项目ID",
                            ["预计送至工地时间"], header_row=2,
                            extra_cols=["客户姓名", "反补产品"])
    print("反补索引 pid 数：新流程%d 衣柜返补%d 橱柜返补%d"
          % (len(idx_new), len(idx_yifan), len(idx_chufan)))
    results["rework_arrival"] = compare_section(
        rows, "rework_arrival",
        [("反补到货时间(新)", idx_new, "预计到工地时间"),
         ("衣柜返补", idx_yifan, "预计送至工地时间"),
         ("橱柜返补", idx_chufan, "预计送至工地时间")],
        "返补预计到工地")

    # ---- 在库未送 ----
    jl = DATA_DIR + "/欧派接龙送货表.xlsx"
    idx_zk = scan_sheet(jl, "正单衣柜在库&出库", "项目单号",
                        ["到货日期", "送货日期"], header_row=1,
                        extra_cols=["姓名", "地址", "品牌", "订单类型"])
    idx_fk = scan_sheet(jl, "橱衣柜反补在库未送", "项目单号",
                        ["到货日期", "送货日期"], header_row=1,
                        extra_cols=["姓名", "地址", "品牌", "订单类型"])
    idx_dk = scan_sheet(jl, "橱柜到库", "项目单号",
                        ["到货日期"], header_row=1,
                        extra_cols=["姓名", "品牌", "订单类型"])
    print("在库索引 pid 数：正单在库出库%d 反补在库未送%d 橱柜到库%d"
          % (len(idx_zk), len(idx_fk), len(idx_dk)))
    results["stock_unsent"] = compare_section(
        rows, "stock_unsent",
        [("正单在库出库", idx_zk, "到货日期"),
         ("反补在库未送", idx_fk, "到货日期"),
         ("橱柜到库", idx_dk, "到货日期")],
        "在库未送")

    # ---- 明细输出 ----
    with open("/tmp/kdocs/out/compare_report.txt", "w", encoding="utf-8") as f:
        for sec, items in results.items():
            f.write("\n### %s\n" % sec)
            if sec in ("main_order_inbound", "tomorrow_delivery"):
                for r in items:
                    f.write("BLOCKED\t%s\t%s\t%s\t%s\t%s\n"
                            % (r["r"], r["pid"], r["cust"], r["mat"], r["plan"]))
                continue
            for item in items:
                verdict, r, plan_bj, _, show = item
                f.write("%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n" % (
                    verdict, r["r"], r["pid"], r["cust"], r["mat"],
                    r["plan"], plan_bj, show))
    print("明细 -> /tmp/kdocs/out/compare_report.txt")


if __name__ == "__main__":
    main()
