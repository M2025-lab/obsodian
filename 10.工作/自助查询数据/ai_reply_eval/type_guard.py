# -*- coding: utf-8 -*-
"""问题类型规则判定（只看项目经理发的原始消息）。

口径（用户明确）：
  - 云助理目前由人工回复，人工回复/处理结果不参与类型识别；
  - 只识别「项目经理这条消息想让云助理干什么」；
  - 不关心后续是否办成：例如想发退货但系统查证不能退，也识别为「退货」，
    不因后续结果改判为「进度确认」；
  - 因此：取消/改约/退货 这类「意图动作」优先于「结果状态」判断。

用法：
  python3 type_guard.py --input pm_classification_input.json --output checked.json
"""
import argparse
import json
from collections import Counter

# 按「项目经理意图动作强度」从强到弱排序，强动作优先命中
TYPE_RULES = [
    ('退货', ['退货', '退回', '退换', '走退货']),
    ('取消', ['取消', '不要了', '不做了', '不装了', '撤销']),
    ('改约', ['改约', '改期', '改到', '延迟', '推迟', '延后', '往后挪']),
    ('定责赔付', ['定责', '赔付', '赔偿', '投诉', '费用']),
    ('质量售后', ['报修', '维修', '售后', '坏了', '失灵', '破损', '开裂', '瑕疵', '色差', '质量', '问题多', '做错', '装错', '量错']),
    ('完工', ['完工', '提交完工', '竣工']),
    ('复尺下单', ['复尺', '下单', '测量', '重新下单', '催单', '催下单']),
    ('催办', ['催', '加急', '尽快', '抓紧', '着急', '等着竣工', '等竣工', '赶一下', '提前']),
    ('约安装', ['约', '预约', '安排安装', '安装时间', '约工', '进场', '上门安装']),
    ('进度确认', ['到货', '发货', '预计', '进度', '进仓', '排产', '送货', '什么时候', '哪天', '查一下']),
]
OLD_TYPE_NAME = {'0': '其他', '1': '主材问题整改', '2': '进度确认', '3': '云助理操作取消', '5': '约安装'}

def classify_pm_intent(pm_text):
    """按项目经理原话识别意图类型，返回 (类型, 命中词)。"""
    t = pm_text or ''
    for name, kws in TYPE_RULES:
        hit = [k for k in kws if k in t]
        if hit:
            return name, hit
    return '其他/待判断', []

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', required=True)
    ap.add_argument('--output', required=True)
    args = ap.parse_args()
    data = json.load(open(args.input, encoding='utf-8'))
    out = []
    for x in data:
        t, kw = classify_pm_intent(x['pm_text'])
        out.append({
            'issue_id': x['issue_id'], 'owner': x['owner'],
            'current_type': x['current_type'], 'current_type_name': x['current_type_name'],
            'current_material': x['current_material'],
            'rule_type': t, 'rule_keywords': kw, 'pm_text': x['pm_text'],
        })
    json.dump(out, open(args.output, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('total', len(out))
    print('规则判定分布', Counter(x['rule_type'] for x in out).most_common())
    print('无PM消息的条数', sum(1 for x in out if not x['pm_text']))
    diff = [x for x in out if x['pm_text'] and x['rule_type'] != x['current_type_name']]
    print('与现类型不一致', len(diff))

if __name__ == '__main__':
    main()