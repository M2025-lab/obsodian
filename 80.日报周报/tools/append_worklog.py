#!/usr/bin/env python3
"""工作日志写入 / 检索工具（AI agent 与人工共用）。

append（默认）——把一条或多条工作项追加到 80.日报周报/工作日志.md 的指定日期小节：
    python3 append_worklog.py --text "做了什么 → 结果/产出"
    python3 append_worklog.py --date 2026-12-18 --text "条目一" --text "条目二"
    python3 append_worklog.py --stdin < items.txt        # 每行一条

range——按日期范围（含端点）升序输出条目，作为周报 / 述职素材：
    python3 append_worklog.py range --from 2026-12-14 --to 2026-12-20

约定：一天一个小节 `## YYYY-MM-DD（周X）`，按日期倒序（最新在最上面）；
每件事一条 bullet `- 做了什么 → 结果/产出`；同小节内完全重复的条目不重复写入。
"""
import argparse
import datetime
import fcntl
import os
import re
import sys

DEFAULT_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "工作日志.md"
)
WEEKDAYS = "一二三四五六日"
DATE_HEADING_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2})（周.）\s*$")
HEADING_RE = re.compile(r"(?m)^## .*$")


def _today():
    return datetime.date.today().isoformat()


def _heading(date_str):
    d = datetime.date.fromisoformat(date_str)
    return "## %s（周%s）" % (date_str, WEEKDAYS[d.weekday()])


def _clean_item(item):
    item = item.strip()
    if item.startswith("- "):
        item = item[2:].strip()
    return item


def _section_at(text, date_str):
    """返回 (heading_start, body_start, section_end) 或 None。"""
    heads = list(HEADING_RE.finditer(text))
    for i, m in enumerate(heads):
        dm = DATE_HEADING_RE.match(m.group(0))
        if dm and dm.group(1) == date_str:
            body_start = m.end() + 1 if m.end() < len(text) and text[m.end()] == "\n" else m.end()
            end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
            return m.start(), body_start, end
    return None


def _append_to_section(body, items):
    existing = set()
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("- "):
            existing.add(s[2:].strip())
    new_items = []
    for it in items:
        it = _clean_item(it)
        if not it:
            continue
        if it in existing or it in new_items:
            continue
        new_items.append(it)
    if not new_items:
        return body, []
    tail = body.rstrip("\n")
    block = "\n".join("- " + it for it in new_items)
    if tail.strip():
        new_body = tail + "\n" + block + "\n\n"
    else:
        new_body = "\n" + block + "\n\n"
    return new_body, new_items


def _insert_new_section(text, date_str, items):
    heading = _heading(date_str)
    heads = list(HEADING_RE.finditer(text))
    date_heads = []
    for m in heads:
        dm = DATE_HEADING_RE.match(m.group(0))
        if dm:
            date_heads.append((dm.group(1), m))
    insert_at = None
    for ds, m in date_heads:
        if ds < date_str:
            insert_at = m.start()
            break
    if insert_at is None:
        if date_heads:
            last = date_heads[-1][1]
            nxt = next((h for h in heads if h.start() > last.start()), None)
            insert_at = nxt.start() if nxt else len(text)
        else:
            rule = next((m for m in heads if m.group(0).startswith("## 记录规则")), None)
            insert_at = rule.start() if rule else len(text)
    before = text[:insert_at].rstrip("\n")
    after = text[insert_at:].lstrip("\n")
    block = heading + "\n\n" + "\n".join("- " + _clean_item(it) for it in items) + "\n"
    if after:
        return before + "\n\n" + block + "\n" + after
    return before + "\n\n" + block + "\n"


def _read_locked(path):
    try:
        f = open(path, "r+", encoding="utf-8")
    except FileNotFoundError:
        f = open(path, "w+", encoding="utf-8")
    fcntl.flock(f.fileno(), fcntl.LOCK_EX)
    text = f.read()
    return f, text


def _write_locked(f, text):
    f.seek(0)
    f.write(text)
    f.truncate()
    f.flush()
    os.fsync(f.fileno())
    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    f.close()


def cmd_append(args):
    date_str = args.date or _today()
    items = []
    if args.text:
        items.extend(args.text)
    if args.stdin:
        items.extend(_clean_item(l) for l in sys.stdin.read().splitlines())
    items = [it for it in (_clean_item(i) for i in items) if it]
    if not items:
        sys.stderr.write("没有要写入的条目（用 --text 或 --stdin 传入）\n")
        return 2
    f, text = _read_locked(args.file)
    try:
        sec = _section_at(text, date_str)
        if sec is None:
            new_text = _insert_new_section(text, date_str, items)
            written = items
        else:
            start, body_start, end = sec
            body, written = _append_to_section(text[body_start:end], items)
            new_text = text[:body_start] + body + text[end:]
        if new_text != text:
            _write_locked(f, new_text)
        else:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            f.close()
    except Exception:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        f.close()
        raise
    if written:
        for it in written:
            print("记录到 %s：%s" % (date_str, it))
    else:
        print("无新增（条目已存在）")
    return 0


def cmd_range(args):
    start = args.start or args.start_date
    end = args.end or args.end_date
    if not start or not end:
        sys.stderr.write("range 需要 --from 与 --to（YYYY-MM-DD）\n")
        return 2
    with open(args.file, "r", encoding="utf-8") as fh:
        text = fh.read()
    heads = list(HEADING_RE.finditer(text))
    out = []
    for i, m in enumerate(heads):
        dm = DATE_HEADING_RE.match(m.group(0))
        if not dm:
            continue
        ds = dm.group(1)
        if ds < start or ds > end:
            continue
        end_pos = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        body = text[m.end():end_pos].strip("\n")
        out.append((ds, m.group(0), body))
    out.sort(key=lambda x: x[0])
    for ds, heading, body in out:
        print(heading)
        print(body)
        print()
    if not out:
        sys.stderr.write("该日期范围内没有工作日志条目\n")
    return 0


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "range":
        p = argparse.ArgumentParser(prog="append_worklog.py range")
        p.add_argument("--from", dest="start", required=True)
        p.add_argument("--to", dest="end", required=True)
        p.add_argument("--file", default=DEFAULT_FILE)
        args = p.parse_args(sys.argv[2:])
        return cmd_range(args)
    p = argparse.ArgumentParser(prog="append_worklog.py")
    p.add_argument("--date", help="YYYY-MM-DD，默认今天")
    p.add_argument("--text", action="append", help="一条 bullet，可重复")
    p.add_argument("--stdin", action="store_true", help="从 stdin 逐行读条目")
    p.add_argument("--file", default=DEFAULT_FILE)
    args = p.parse_args(sys.argv[1:])
    return cmd_append(args)


if __name__ == "__main__":
    sys.exit(main())
