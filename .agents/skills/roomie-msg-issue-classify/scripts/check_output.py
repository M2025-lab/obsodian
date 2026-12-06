#!/usr/bin/env python3
"""结构自检：校验 issues JSON 能被解析、枚举合法、字段类型正确、消息编号不重不漏。

只管结构，不替代判定。退出码 0 = 全部通过，1 = 有问题。

用法：
  python3 check_output.py --output out.json
  python3 check_output.py --messages batch.txt --output out.json
"""

import argparse
import json
import re
import sys

QUESTION_TYPES = {
    "MATERIAL_RECTIFY",
    "MATERIAL_PROGRESS",
    "CLOUD_CANCEL",
    "INSTALL_COORD",
    "OTHER",
}
CATEGORIES = {"WOOD_CABINET", "OTHER"}
ISSUE_KEYS = {
    "detail",
    "homeownerName",
    "category",
    "questionType",
    "mergeIntoId",
    "involvedMsgIds",
    "firstAskMsgId",
    "resolved",
}
MSG_PATTERN = re.compile(r"^\s*msg(\d+)\b", re.MULTILINE)


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def check(output_path, messages_path=None):
    problems = []

    raw = open(output_path, encoding="utf-8").read().strip()
    if raw.startswith("```"):
        problems.append("输出带 Markdown 围栏：只输出 JSON 本体")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        problems.append(f"JSON 解析失败：{exc}")
        return problems

    if not isinstance(data, dict):
        problems.append("顶层必须是对象 {issues, noiseMsgIds}")
        return problems
    extra = set(data) - {"issues", "noiseMsgIds"}
    if extra:
        problems.append(f"顶层多余字段：{sorted(extra)}")
    issues = data.get("issues")
    noise = data.get("noiseMsgIds")
    if not isinstance(issues, list):
        problems.append("issues 必须是数组")
        return problems
    if not isinstance(noise, list):
        problems.append("noiseMsgIds 必须是数组")
        noise = []

    referenced = set()

    for idx, issue in enumerate(issues):
        where = f"issues[{idx}]"
        if not isinstance(issue, dict):
            problems.append(f"{where} 必须是对象")
            continue
        missing = ISSUE_KEYS - set(issue)
        if missing:
            problems.append(f"{where} 缺字段：{sorted(missing)}")
        extra_keys = set(issue) - ISSUE_KEYS
        if extra_keys:
            problems.append(f"{where} 多余字段：{sorted(extra_keys)}")

        if not isinstance(issue.get("detail"), str) or not issue.get("detail", "").strip():
            problems.append(f"{where}.detail 必须是非空字符串")
        if not isinstance(issue.get("homeownerName"), str):
            problems.append(f"{where}.homeownerName 必须是字符串（无业主张请填 ""）")
        if issue.get("category") not in CATEGORIES:
            problems.append(f"{where}.category 非法：{issue.get('category')!r}")
        if issue.get("questionType") not in QUESTION_TYPES:
            problems.append(f"{where}.questionType 非法：{issue.get('questionType')!r}")
        if not isinstance(issue.get("resolved"), bool):
            problems.append(f"{where}.resolved 必须是布尔值")

        merge_into = issue.get("mergeIntoId", "MISSING")
        if merge_into is None:
            pass
        elif not is_int(merge_into):
            problems.append(f"{where}.mergeIntoId 必须是整数或 null")

        ids = issue.get("involvedMsgIds")
        if not isinstance(ids, list):
            problems.append(f"{where}.involvedMsgIds 必须是数组")
            ids = []
        for one in ids:
            if not is_int(one):
                problems.append(f"{where}.involvedMsgIds 含非整数：{one!r}（不带 msg 前缀、不带引号）")

        first = issue.get("firstAskMsgId")
        if first is not None and not is_int(first):
            problems.append(f"{where}.firstAskMsgId 必须是整数或 null")
        if isinstance(ids, list) and is_int(first) and ids and first not in ids:
            problems.append(f"{where}.firstAskMsgId={first} 不在 involvedMsgIds 里")

        referenced.update(v for v in ids if is_int(v))
        if is_int(first):
            referenced.add(first)

    for one in noise:
        if not is_int(one):
            problems.append(f"noiseMsgIds 含非整数：{one!r}")
    noise_set = {v for v in noise if is_int(v)}

    both = sorted(referenced & noise_set)
    if both:
        problems.append(f"消息既在 issue 又在 noise：{both}")

    if messages_path:
        text = open(messages_path, encoding="utf-8").read()
        batch = {int(m) for m in MSG_PATTERN.findall(text)}
        if not batch:
            problems.append(f"{messages_path} 里没识别到行首 msgN，跳过覆盖校验")
        else:
            missing_msgs = sorted(batch - referenced - noise_set)
            unknown = sorted((referenced | noise_set) - batch)
            if missing_msgs:
                problems.append(
                    f"完备性：{len(missing_msgs)} 条消息无去处 {missing_msgs}（每条必须在 issue 或 noise 里）"
                )
            if unknown:
                problems.append(f"编号不属于本批：{unknown}")
            if len(missing_msgs) > 3:
                problems.append(f"留空 {len(missing_msgs)} 条 > 3，视为错误")

    return problems


def main():
    parser = argparse.ArgumentParser(description="issues JSON 结构自检")
    parser.add_argument("--output", required=True, help="待校验的 JSON 文件")
    parser.add_argument("--messages", help="本批原始消息流，用于覆盖校验")
    args = parser.parse_args()

    problems = check(args.output, args.messages)
    if problems:
        print("FAIL")
        for line in problems:
            print(" -", line)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
