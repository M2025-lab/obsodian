#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 kdocs 导出的 xlsx 提取「每个货单的状态 + 对应时间」事件流。

设计：
1. 列名归一词典：把四张表不一致的表头，映射到统一的 键列/时间事件/状态快照/上下文 四类
2. 单遍流式扫描（read_only）：前 10 行内自动定位表头行（识别得分最高者）
3. 日期清洗：datetime 对象 / Excel 序列号 / 文本日期（2026/01/13、2026-01-13）
   / 脏值（#N/A、1970-01-01、2099-01-01、1000-01-01 占位符）过滤
4. 输出（/tmp/kdocs/out/）：
   - records-<文件名>.jsonl  每行一条货单记录（键 + 状态快照 + 事件时间轴）
   - orders.csv              合并后的扁平汇总（每货单一行，含按时间排序的事件链）
   - stats.json              分文件分表统计（逐文件落盘，可断点续跑）

用法：
  python3 extract_events.py [文件名...]    # 默认跑全部四个文件
  python3 extract_events.py --merge        # 合并 records-*.jsonl -> orders.csv + 全局统计
"""

import csv
import json
import os
import re
import sys
import time
import zipfile
from datetime import datetime, timedelta

import openpyxl

DATA_DIR = "/tmp/kdocs"
OUT_DIR = "/tmp/kdocs/out"

ALL_FILES = [
    "衣柜到货进度.xlsx",
    "欧派接龙送货表.xlsx",
    "橱木设计师返补下单台账.xlsx",
    "橱木下单新台账.xlsx",
]

# ---- 列名归一词典（顺序匹配，先命中先得） ----
# kind: key=单号键列 / event=时间事件 / status=状态快照 / ctx=上下文
RULES = [
    ("key", "project_id", r"^项目单号$|^项目订单id$|^项目ID$|^项目id$|^项目订单号$"),
    ("key", "sub_order", r"^履约子订单号$|^主材订单号$"),
    ("key", "parent_order", r"^履约父订单号$"),
    ("key", "trade_parent", r"^交易父订单号$"),
    ("key", "trade_child", r"^交易子订单号$"),
    ("key", "supplier_order",
     r"^主单号$|^库房单号$|^全屋定制单号$|^三方主单号$|^工厂补货单号$|^反补单号$|"
     r"^销售单号$|^工厂合同自编$|^产品订单号$|^欧派回退单号$|^合同号$|^厂家单号$|^装企通订单号$"),
    ("key", "generic_order", r"^订单号$"),
    # ---- 时间事件：先「预计/期望」，再「实际」 ----
    ("event", "expected_production", r"预计生产完成(日期|时间)|加急后时间"),
    ("event", "expected_ship", r"预计出货时间|工厂交期|欧派预计交期|出货交期|欧派提货日期"),
    ("event", "expected_delivery", r"期望送达时间|期望送货"),
    ("event", "expected_booking", r"首次操作预约送货时间|预约送货时间"),
    ("event", "expected_to_site", r"预计送至工地时间|预计到工地时间|预计送达时间|预计到货"),
    ("event", "expected_acceptance", r"预计验收时间"),
    ("event", "expected_placed", r"预计下单时间"),
    ("event", "order_placed",
     r"设计师下单时间|木作下单时间|下单时间|创建时间|创建订单时间|实际下单时间|登记日期|提报日期|扣款时间"),
    ("event", "stocking", r"^备货中$|^备货时间$"),
    ("event", "stocked", r"^备货成功$"),
    ("event", "dispatch", r"^配送中$"),
    ("event", "delivered", r"^送达$"),
    ("event", "signed", r"^签收$"),
    ("event", "delivery_date", r"送货日期|^送货日$"),
    ("event", "arrival", r"^到货日期$|北京仓入仓时间|^入仓时间$"),
    ("event", "outbound", r"^出库日期$"),
    ("event", "to_site", r"送至工地时间|^送至工地$"),
    ("event", "install", r"安装进场|^安装时间$"),
    ("event", "acceptance", r"实际验收时间|申请验收通过时间|^验收时间$|中期验收时间"),
    ("event", "fanbu_to_site", r"返补到工地时间"),
    ("event", "passed", r"传单时间|传单日|派单时间"),
    ("event", "rejected", r"拒单时间"),
    ("event", "task_finished", r"^实际结束时间$"),
    # ---- 状态快照（无时间，当前状态文本） ----
    ("status", "order_status", r"^订单状态$|oms订单状态"),
    ("status", "order_status_l1", r"订单原始一级状态名称"),
    ("status", "order_type", r"^订单类型$"),
    ("status", "task_status", r"^任务状态名称$"),
    ("status", "task_process", r"^任务进程状态名称$"),
    ("status", "timely", r"^任务及时状态$"),
    ("status", "luban", r"^鲁班状态$"),
    ("status", "wardrobe", r"^衣柜正单状态$"),
    ("status", "status", r"^状态$"),
    ("status", "returned_flag", r"^欧派订单退回$"),
    ("status", "delay_flag", r"^欧派延期订单状态$"),
    ("status", "passed_flag", r"^是否传单$"),
    # ---- 上下文 ----
    ("ctx", "customer", r"^客户姓名$|^业主姓名$|^姓名$|^客户$|^客户姓名信息$|^收货人$"),
    ("ctx", "category", r"^品类$|^主材分析品类名称$|^衣柜/橱柜$|^空间产品名$"),
    ("ctx", "brand", r"^品牌$|^衣柜品牌$"),
    ("ctx", "address", r"^地址$|^收货详细地址$|^楼盘名称$|^楼盘$"),
]

_YEAR_MIN, _YEAR_MAX = 2015, 2035
_SERIAL_EPOCH = datetime(1899, 12, 30)
_BAD = {"", "#n/a", "#ref!", "#ref", "none", "无", "未下单", "0", "否", "未知"}

# ---- 工具函数 ----
def match_header(h):
    h = h.strip()
    for kind, canonical, pat in RULES:
        if re.search(pat, h):
            return kind, canonical
    return None


def sanitize_xlsx(src, dst):
    """kdocs 导出带非标准 XML 属性（dataValidation id=）时，净化一份再解析。"""
    zin = zipfile.ZipFile(src)
    zout = zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED)
    for item in zin.infolist():
        data = zin.read(item.filename)
        if item.filename.startswith("xl/") and item.filename.endswith(".xml"):
            data = re.sub(rb' id="[^"]*"', b"", data)
        zout.writestr(item, data)
    zout.close()
    zin.close()
    return dst


def open_wb(path):
    try:
        return openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as e:
        san = path + ".sanitized.xlsx"
        if not os.path.exists(san):
            print("    解析失败（%s），净化重试…" % e, file=sys.stderr, flush=True)
            sanitize_xlsx(path, san)
        return openpyxl.load_workbook(san, read_only=True, data_only=True)


def clean(v):
    """单元格值 -> 干净字符串。"""
    if v is None:
        return ""
    if isinstance(v, float):
        if v.is_integer():
            if v >= 1e15:  # 长 ID 被存成数值（有精度损失风险，仅兜底）
                return "{:.0f}".format(v)
            return str(int(v))
        return str(v)
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    return str(v).strip()


def norm_project_id(s):
    """项目单号：去后缀（如 xxx定制柜），取 16-18 位数字串。"""
    if not s or s.lower() in _BAD:
        return ""
    m = re.search(r"\d{16,18}", s)
    return m.group(0) if m else ""


def norm_order_no(s):
    """履约子单等：优先取 19 位数字串，否则原样。"""
    if not s or s.lower() in _BAD:
        return ""
    m = re.search(r"\d{19}", s)
    return m.group(0) if m else s


def parse_date(v):
    """日期解析 -> (iso, 剩余文本)；解析不了返回 None。
    过滤占位符年份（1970/2099/1000 等）。"""
    if v is None:
        return None
    if isinstance(v, datetime):
        if not (_YEAR_MIN <= v.year <= _YEAR_MAX):
            return None
        return v.strftime("%Y-%m-%d %H:%M:%S"), ""
    if isinstance(v, (int, float)):
        if 20000 < v < 60000:  # Excel 序列号
            d = _SERIAL_EPOCH + timedelta(days=int(v))
            return d.strftime("%Y-%m-%d"), ""
        return None
    s = str(v).strip()
    if not s or s.lower() in _BAD:
        return None
    m = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})", s)
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (_YEAR_MIN <= y <= _YEAR_MAX) or not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    t = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
    hh = int(t.group(1)) if t else 0
    mm = int(t.group(2)) if t else 0
    ss = int(t.group(3)) if t and t.group(3) else 0
    leftover = s[m.end():].strip(" ，,、；;｜|").strip()
    return datetime(y, mo, d, hh, mm, ss).strftime("%Y-%m-%d %H:%M:%S"), leftover

# ---- 单表处理 ----
def process_sheet(fname, ws, sheetname, rec_out):
    """单遍流式：前 10 行缓存定表头，之后逐行提取，返回统计 dict。"""
    st = {"rows_total": 0, "rows_emitted": 0, "events": 0, "unparseable": 0,
          "event_types": {}, "status_types": {}, "header_row": None}
    col_map = []   # [(col_idx, kind, canonical, header)]
    header_idx = None
    buf = []

    def decide_header(buf_rows):
        best_idx, best_score = -1, 0
        for i, row in buf_rows:
            score = sum(1 for c in row if c is not None and match_header(str(c)))
            if score > best_score:
                best_score, best_idx = score, i
        return best_idx, best_score

    def process_row(i, row):
        keys, events, statuses, ctx = {}, [], {}, {}
        for idx, kind, canonical, hdr in col_map:
            if idx >= len(row):
                continue
            v = row[idx]
            if kind == "event":
                pr = parse_date(v)
                if not pr:
                    if v is not None and str(v).strip():
                        st["unparseable"] += 1
                    continue
                iso, leftover = pr
                detail = hdr + ("｜" + leftover if leftover else "")
                events.append({"type": canonical, "time": iso, "detail": detail})
                continue
            s = clean(v)
            if not s or s.lower() in _BAD:
                continue
            if kind == "key":
                if canonical == "project_id":
                    pid = norm_project_id(s)
                    if pid:
                        keys.setdefault("project_id", pid)
                elif canonical == "sub_order":
                    no = norm_order_no(s)
                    if no:
                        keys.setdefault("sub_order", no)
                elif canonical == "supplier_order":
                    keys.setdefault("supplier_orders", {}).setdefault(hdr, s)
                elif canonical in ("parent_order", "trade_parent", "trade_child",
                                   "generic_order"):
                    keys.setdefault(canonical, norm_order_no(s) or s)
            elif kind == "status":
                statuses.setdefault(hdr, s)
            elif kind == "ctx":
                ctx.setdefault(canonical, s)

        # 事件按 (类型,时间) 去重、按时间排序
        seen, evs = set(), []
        for e in events:
            k = (e["type"], e["time"])
            if k in seen:
                continue
            seen.add(k)
            evs.append(e)
        evs.sort(key=lambda e: (e["time"], e["type"]))

        # 主货单号：履约子单 > 通用订单号 > 供应商主单
        order_no, order_no_type = "", ""
        if keys.get("sub_order"):
            order_no, order_no_type = keys["sub_order"], "sub"
        elif keys.get("generic_order"):
            order_no, order_no_type = keys["generic_order"], "generic"
        elif keys.get("supplier_orders"):
            order_no = next(iter(keys["supplier_orders"]))
            order_no_type = "supplier"

        has_key = bool(keys.get("project_id") or order_no)
        if not (has_key or evs or statuses):
            return

        st["rows_emitted"] += 1
        st["events"] += len(evs)
        for e in evs:
            st["event_types"][e["type"]] = st["event_types"].get(e["type"], 0) + 1
        for h in statuses:
            st["status_types"][h] = st["status_types"].get(h, 0) + 1

        rec = {
            "file": fname, "sheet": sheetname, "row": i + 1,
            "project_id": keys.get("project_id", ""),
            "order_no": order_no, "order_no_type": order_no_type,
            "sub_order": keys.get("sub_order", ""),
            "parent_order": keys.get("parent_order", ""),
            "trade_parent": keys.get("trade_parent", ""),
            "trade_child": keys.get("trade_child", ""),
            "supplier_orders": keys.get("supplier_orders", {}),
            "customer": ctx.get("customer", ""),
            "category": ctx.get("category", ""),
            "brand": ctx.get("brand", ""),
            "address": ctx.get("address", ""),
            "status": statuses,
            "events": evs,
        }
        rec_out.write(json.dumps(rec, ensure_ascii=False) + "\n")

    for i, row in enumerate(ws.iter_rows(values_only=True)):
        if header_idx is None and i < 10:
            buf.append((i, row))
            continue
        if header_idx is None and i >= 10:
            header_idx, score = decide_header(buf)
            if score < 1:
                st["header_row"] = None
                return st
            st["header_row"] = header_idx + 1
            col_map[:] = [(idx, m[0], m[1], str(c).strip())
                          for idx, c in enumerate(buf[header_idx][1])
                          if c is not None and (m := match_header(str(c)))]
            for j, r in buf:
                if j > header_idx:
                    process_row(j, r)
        if header_idx is not None and i > header_idx:
            st["rows_total"] += 1
            process_row(i, row)
    # 表不足 10 行：收尾定表头
    if header_idx is None:
        header_idx, score = decide_header(buf)
        if score < 1:
            st["header_row"] = None
            return st
        st["header_row"] = header_idx + 1
        col_map[:] = [(idx, m[0], m[1], str(c).strip())
                      for idx, c in enumerate(buf[header_idx][1])
                      if c is not None and (m := match_header(str(c)))]
        for j, r in buf:
            if j > header_idx:
                st["rows_total"] += 1
                process_row(j, r)
    return st

# ---- 主流程 ----
def extract(files):
    os.makedirs(OUT_DIR, exist_ok=True)
    stats_path = os.path.join(OUT_DIR, "stats.json")
    stats = {}
    if os.path.exists(stats_path):
        with open(stats_path, encoding="utf-8") as f:
            stats = json.load(f)
    for fi, fname in enumerate(files, 1):
        path = os.path.join(DATA_DIR, fname)
        print("== [%d/%d] %s" % (fi, len(files), fname), flush=True)
        stem = fname[:-5]  # 去 .xlsx
        rec_path = os.path.join(OUT_DIR, "records-%s.jsonl" % stem)
        wb = open_wb(path)
        file_stats = {}
        try:
            with open(rec_path, "w", encoding="utf-8") as rec_out:
                for sheetname in wb.sheetnames:
                    t0 = time.time()
                    try:
                        ws = wb[sheetname]
                        sh = process_sheet(fname, ws, sheetname, rec_out)
                        file_stats[sheetname] = sh
                        print("   [%s] %s: rows=%d emitted=%d events=%d (%.1fs)"
                              % ("H" if ws.sheet_state == "hidden" else "V",
                                 sheetname, sh["rows_total"], sh["rows_emitted"],
                                 sh["events"], time.time() - t0), flush=True)
                    except Exception as e:
                        print("   [!!] %s 处理失败: %s" % (sheetname, e), file=sys.stderr, flush=True)
        finally:
            wb.close()
        stats[fname] = {"sheets": file_stats}
        with open(stats_path, "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
    print("DONE extract", flush=True)


def merge():
    """合并所有 records-*.jsonl -> orders.csv + 全局统计。"""
    os.makedirs(OUT_DIR, exist_ok=True)
    out_path = os.path.join(OUT_DIR, "orders.csv")
    fieldnames = ["file", "sheet", "row", "project_id", "order_no", "order_no_type",
                  "sub_order", "parent_order", "trade_parent", "trade_child",
                  "supplier_orders", "customer", "category", "brand", "address",
                  "status", "event_chain", "n_events", "first_time", "last_time"]
    proj_ids, sub_orders = set(), set()
    total_rec, total_ev = 0, 0
    with open(out_path, "w", encoding="utf-8", newline="") as fout:
        w = csv.DictWriter(fout, fieldnames=fieldnames)
        w.writeheader()
        for fn in sorted(os.listdir(OUT_DIR)):
            if not fn.startswith("records-") or not fn.endswith(".jsonl"):
                continue
            with open(os.path.join(OUT_DIR, fn), encoding="utf-8") as fin:
                for line in fin:
                    rec = json.loads(line)
                    if rec.get("project_id"):
                        proj_ids.add(rec["project_id"])
                    if rec.get("sub_order"):
                        sub_orders.add(rec["sub_order"])
                    total_rec += 1
                    total_ev += len(rec["events"])
                    chain = " | ".join(
                        "%s@%s" % (e["type"], e["time"]) +
                        (("(%s)" % e["detail"].split("｜")[0]) if e["detail"] else "")
                        for e in rec["events"])
                    times = [e["time"] for e in rec["events"]]
                    w.writerow({
                        "file": rec["file"], "sheet": rec["sheet"], "row": rec["row"],
                        "project_id": rec["project_id"], "order_no": rec["order_no"],
                        "order_no_type": rec["order_no_type"], "sub_order": rec["sub_order"],
                        "parent_order": rec["parent_order"],
                        "trade_parent": rec["trade_parent"], "trade_child": rec["trade_child"],
                        "supplier_orders": json.dumps(rec["supplier_orders"], ensure_ascii=False),
                        "customer": rec["customer"], "category": rec["category"],
                        "brand": rec["brand"], "address": rec["address"],
                        "status": json.dumps(rec["status"], ensure_ascii=False),
                        "event_chain": chain, "n_events": len(rec["events"]),
                        "first_time": times[0] if times else "",
                        "last_time": times[-1] if times else "",
                    })
    print("records=%d events=%d unique_project_ids=%d unique_sub_orders=%d"
          % (total_rec, total_ev, len(proj_ids), len(sub_orders)))
    print("orders.csv -> %s" % out_path)


# 首轮因 kdocs 非标准 XML（dataValidation id=）解析失败的 sheet，用净化副本补跑
FIX_LIST = [
    ("橱木设计师返补下单台账.xlsx", ["工作表11", "工作表17", "衣柜返补", "橱柜返补"]),
    ("橱木下单新台账.xlsx", ["京东-定制盘单表1111", "橱衣柜下单异常填报12.23日更新）"]),
]


def fix():
    stats_path = os.path.join(OUT_DIR, "stats.json")
    with open(stats_path, encoding="utf-8") as f:
        stats = json.load(f)
    for fname, sheets in FIX_LIST:
        path = os.path.join(DATA_DIR, fname)
        san = path + ".sanitized.xlsx"
        if not os.path.exists(san):
            print("净化 %s ..." % fname, flush=True)
            sanitize_xlsx(path, san)
        print("== fix %s" % fname, flush=True)
        wb = openpyxl.load_workbook(san, read_only=True, data_only=True)
        stem = fname[:-5]
        rec_path = os.path.join(OUT_DIR, "records-%s.jsonl" % stem)
        # 主跑时部分 sheet 是「行已写出、尾部 dataValidation 才报错」，records 里已有 → 跳过避免重复追加
        seen_sheets = set()
        try:
            with open(rec_path, encoding="utf-8") as f0:
                for line in f0:
                    try:
                        seen_sheets.add(json.loads(line)["sheet"])
                    except Exception:
                        pass
        except FileNotFoundError:
            pass
        try:
            with open(rec_path, "a", encoding="utf-8") as rec_out:
                for sheetname in sheets:
                    if sheetname in seen_sheets:
                        print("   [fix] %s: 已有提取记录，跳过" % sheetname, flush=True)
                        continue
                    if sheetname not in wb.sheetnames:
                        print("   [!!] %s 不存在" % sheetname, file=sys.stderr, flush=True)
                        continue
                    ws = wb[sheetname]
                    t0 = time.time()
                    sh = process_sheet(fname, ws, sheetname, rec_out)
                    stats[fname]["sheets"][sheetname] = sh
                    print("   [fix] %s: rows=%d emitted=%d events=%d (%.1fs)"
                          % (sheetname, sh["rows_total"], sh["rows_emitted"],
                             sh["events"], time.time() - t0), flush=True)
        finally:
            wb.close()
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print("DONE fix", flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--merge":
        merge()
    elif len(sys.argv) > 1 and sys.argv[1] == "--fix":
        fix()
    else:
        files = sys.argv[1:] or ALL_FILES
        extract(files)
