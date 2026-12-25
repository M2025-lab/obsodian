#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只重跑 26 条 baseline_right_new_wrong 样本（新决策树：质量事故 > 定责 > 取消 > 改约 > 催办 > 约安装 > 进度）。"""
import argparse
import json
import os
import sys
import time
sys.path.insert(0, '/Users/mirror/wiki/10.工作/自助查询数据/ai_reply_eval')
from llm_classify import load_token, chat, parse_json, SYSTEM_PROMPT


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', default='/tmp/odin/rerun26_input.json')
    ap.add_argument('--output', default='/tmp/odin/rerun26_llm.json')
    ap.add_argument('--sleep', type=float, default=0.3)
    args = ap.parse_args()
    data = json.load(open(args.input, encoding='utf-8'))
    token = load_token()
    out = []
    for x in data:
        iid = str(x['issue_id'])
        pm = (x.get('pm_text') or '').strip()
        user = ('项目经理原话：' + pm + '\n\n请按规则判断类型，输出 JSON：'
                '{"action_word":"...","action_evidence":"...","type":"...","reason":"...","confidence":0.0-1.0}')
        try:
            raw = chat([{'role': 'system', 'content': SYSTEM_PROMPT},
                        {'role': 'user', 'content': user}], token=token)
            p = parse_json(raw) or {}
            out.append({'issue_id': iid, 'llm_type': p.get('type'),
                        'confidence': p.get('confidence', 0), 'reason': p.get('reason', ''),
                        'action_word': p.get('action_word', ''), 'pm_text': pm,
                        'current_type': x.get('current_type_name')})
        except Exception as e:
            out.append({'issue_id': iid, 'llm_type': None, 'confidence': 0,
                        'reason': 'ERR ' + str(e)[:150], 'pm_text': pm,
                        'current_type': x.get('current_type_name')})
        print(iid, out[-1]['llm_type'], out[-1]['confidence'], flush=True)
        time.sleep(args.sleep)
    json.dump(out, open(args.output, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('done', len(out), '->', args.output)

if __name__ == '__main__':
    main()