#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合并规则分类 + 模型分类，产出最终类型与冲突标记。

输入：
  pm_checked.json         type_guard.py 的规则判定（rule_type）
  llm_classification.json llm_classify.py 的模型判定（llm_type）
输出：final_classification.json（逐条 issue：rule_type、llm_type、final_type、conflict、source）

合并规则：
  - 规则命中强动作（退货/取消/改约/定责赔付/质量售后/完工/复尺下单）→ 以规则为准，模型一致则 confidence 加分，不一致标 conflict
  - 规则未命中（其他/待判断）→ 以模型为准
  - 模型置信度低（<0.7）或规则与模型不一致 → conflict=True，建议人工复核
  - 无项目经理消息 → source='manual'，保持原类型
"""
import argparse
import json
from collections import Counter

# 强动作类型：规则可以优先于模型
STRONG_RULES = {'退货', '取消', '改约', '定责赔付', '质量售后', '完工', '复尺下单'}
# 规则类型 → 官方 questionType
RULE_TO_QTYPE = {
    '进度确认': 'MATERIAL_PROGRESS',
    '催办': 'MATERIAL_PROGRESS',
    '约安装': 'INSTALL_COORD',
    '取消': 'CLOUD_CANCEL',
    '改约': 'MATERIAL_PROGRESS',
    '退货': 'CLOUD_CANCEL',
    '定责赔付': 'MATERIAL_RECTIFY',
    '质量售后': 'MATERIAL_RECTIFY',
    '完工': 'MATERIAL_PROGRESS',
    '复尺下单': 'MATERIAL_RECTIFY',
    '其他/待判断': None,
}


def norm_rule_type(rule_type):
    """规则类型映射到官方四类。"""
    return RULE_TO_QTYPE.get(rule_type)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--rules', required=True)
    ap.add_argument('--llm', required=True)
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    rules = {str(x['issue_id']): x for x in json.load(open(args.rules, encoding='utf-8'))}
    llms = {str(x['issue_id']): x for x in json.load(open(args.llm, encoding='utf-8'))}
    out = []
    for iid, r in rules.items():
        l = llms.get(iid, {})
        rule_type = r.get('rule_type')
        llm_type = l.get('llm_type')
        conf = l.get('confidence') or 0
        rule_qtype = norm_rule_type(rule_type)
        pm = (r.get('pm_text') or '').strip()

        source = None
        conflict = False
        final = None
        final_rule_type = rule_type

        if not pm:
            source = 'manual'
            final = None
            final_rule_type = None
        elif rule_type in STRONG_RULES and rule_qtype:
            final = rule_qtype
            source = 'rule'
            if llm_type and llm_type != rule_qtype:
                conflict = True
        elif llm_type:
            final = llm_type
            source = 'llm'
            if conf and conf < 0.7:
                conflict = True
        else:
            source = 'unresolved'
            final = None

        out.append({
            'issue_id': iid,
            'owner': r.get('owner'),
            'current_type': r.get('current_type'),
            'current_type_name': r.get('current_type_name'),
            'current_material': r.get('current_material'),
            'rule_type': rule_type,
            'rule_keywords': r.get('rule_keywords'),
            'llm_type': llm_type,
            'llm_confidence': conf,
            'llm_reason': l.get('reason'),
            'pm_text': pm,
            'final_type': final,
            'source': source,
            'conflict': conflict,
        })
    json.dump(out, open(args.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('final_type:', Counter(x['final_type'] for x in out).most_common())
    print('source:', Counter(x['source'] for x in out).most_common())
    print('conflict:', sum(1 for x in out if x['conflict']), '/', len(out))


if __name__ == '__main__':
    main()
