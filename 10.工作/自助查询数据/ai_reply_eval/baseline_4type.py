#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对照实验：用「改之前的线上4类 + 原提示词」跑同一批 360 条 PM 原话。

原线上 4 类（save-problem 原始枚举）：
  MATERIAL_PROGRESS 进度确认 / MATERIAL_RECTIFY 主材问题整改 /
  CLOUD_CANCEL 云助理操作取消 / INSTALL_COORD 约安装

原提示词口径（roomie-issue-analyze §5，未拆新类、未先抽动作、未看意图与结果区分）：
  - 报修/破损/返厂/做错/复尺/换板/更换/维修 → MATERIAL_RECTIFY
  - 送货/到货/入库/查进度/问时间/信息同步 → MATERIAL_PROGRESS
  - 取消/减项 → CLOUD_CANCEL
  - 约时间/约师傅/改档期 → INSTALL_COORD
"""
import argparse
import json
import os
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from llm_classify import load_token, chat, parse_json

OLD_SYSTEM_PROMPT = '''你是被窝家装「主材调度群」的问题分类 Agent。根据消息内容判断问题类型，只输出 JSON，不要解释。

问题类型（四选一，不允许 OTHER）：
- MATERIAL_PROGRESS（进度确认）：送货/到货/入库/查进度/问时间/信息同步。
- MATERIAL_RECTIFY（主材问题整改）：报修/破损/返厂/做错/复尺/换板/更换/维修。
- CLOUD_CANCEL（云助理操作取消）：取消/减项。
- INSTALL_COORD（约安装）：约时间/约师傅/改档期。

判定规则：
1. 报修/破损/返厂/做错/复尺/换板/更换/维修 → MATERIAL_RECTIFY；唯一例外：当下主诉是追反补/补货的送货/到货物流或上门时间 → MATERIAL_PROGRESS。
2. 送货/到货/入库/查进度/问时间/信息同步 → MATERIAL_PROGRESS。
3. 取消/减项 → CLOUD_CANCEL。
4. 什么时候安装 → MATERIAL_PROGRESS；能不能提前、约个师傅 → INSTALL_COORD。
5. 类型模糊但明确是业务诉求 → 按最接近类型落库，默认 MATERIAL_PROGRESS，质量事故/返工主诉优先 MATERIAL_RECTIFY；不要因拿不准就 NOOP。
6. 只回 JSON：{"type": "...", "reason": "...", "confidence": 0.0~1.0}
'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', default='/tmp/odin/pm_classification_input.json')
    ap.add_argument('--output', default='/tmp/odin/llm_classification_4type_baseline.json')
    ap.add_argument('--sleep', type=float, default=0.3)
    args = ap.parse_args()
    data = json.load(open(args.input, encoding='utf-8'))
    done = set()
    out = []
    if os.path.exists(args.output):
        out = json.load(open(args.output, encoding='utf-8'))
        done = {str(x['issue_id']) for x in out}
    token = load_token()
    n = 0
    for x in data:
        iid = str(x['issue_id'])
        if iid in done:
            continue
        pm = (x.get('pm_text') or '').strip()
        if not pm:
            continue
        user = ('项目经理原话：' + pm + '\n\n请按规则判断类型，输出 JSON：{"type":"...","reason":"...","confidence":0.0-1.0}')
        try:
            raw = chat([{'role': 'system', 'content': OLD_SYSTEM_PROMPT},
                        {'role': 'user', 'content': user}], token=token)
            p = parse_json(raw) or {}
            out.append({'issue_id': iid, 'llm_type': p.get('type'),
                        'confidence': p.get('confidence', 0), 'reason': p.get('reason', ''),
                        'pm_text': pm, 'current_type': x.get('current_type_name')})
        except Exception as e:
            out.append({'issue_id': iid, 'llm_type': None, 'confidence': 0,
                        'reason': 'ERR ' + str(e)[:120], 'pm_text': pm,
                        'current_type': x.get('current_type_name')})
        n += 1
        if n % 20 == 0:
            print('  ...', n, flush=True)
            json.dump(out, open(args.output, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
        time.sleep(args.sleep)
    json.dump(out, open(args.output, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('done', len(out), 'saved', args.output)

if __name__ == '__main__':
    main()