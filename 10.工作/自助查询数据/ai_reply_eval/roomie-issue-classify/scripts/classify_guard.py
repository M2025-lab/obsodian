#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""问题类型判定守卫：规则预判 + 动作抽取 + 模型输出校验 + 低置信度人工队列（纯标准库，无需联网）。

用法（四种模式）：
  precheck：python3 classify_guard.py --mode precheck --text "..."
  extract ：python3 classify_guard.py --mode extract  --text "..."   # 抽主诉动作词 + 证据
  validate：python3 classify_guard.py --mode validate --json '{...}' --text "..."
  queue   ：python3 classify_guard.py --mode queue --json '{...}' --text "..." [--queue-file queue.jsonl]
            # 低置信度/冲突 → 写进人工复核队列（JSONL），返回 need_human

类型枚举（八类，与 save-problem 对齐）：
  MATERIAL_PROGRESS 进度确认 / MATERIAL_RECTIFY 主材问题整改 / CLOUD_CANCEL 云助理操作取消 / INSTALL_COORD 约安装
  URGE_EXPEDITE 催办加急 / RESCHEDULE 改约改期 / QUALITY_AFTERSALE 质量售后 / LIABILITY 定责赔付
"""
import argparse
import json
import os
import time

TYPE_MAP = {
    'MATERIAL_PROGRESS': '进度确认',
    'MATERIAL_RECTIFY': '主材问题整改',
    'CLOUD_CANCEL': '云助理操作取消',
    'INSTALL_COORD': '约安装',
    'URGE_EXPEDITE': '催办加急',
    'RESCHEDULE': '改约改期',
    'QUALITY_AFTERSALE': '质量售后',
    'LIABILITY': '定责赔付',
}

# 强动作规则：出现这些词 → 高置信度候选（可覆盖模型）
STRONG = [
    ('CLOUD_CANCEL', ['取消', '不要了', '不做了', '不装了', '撤销', '减项', '退货', '退回', '退换']),
    ('LIABILITY', ['定责', '赔付', '赔偿', '投诉', '费用']),
    ('QUALITY_AFTERSALE', ['报修', '维修', '破损', '坏了', '失灵', '开裂', '瑕疵', '色差', '返修', '返厂', '售后', '质量问题', '碰坏', '磕坏']),
    ('RESCHEDULE', ['改约', '改期', '改到', '延迟', '推迟', '延后']),
]
# 弱动作规则：只做候选提示，不强制覆盖模型
WEAK = [
    ('URGE_EXPEDITE', ['催', '加急', '尽快', '抓紧', '着急', '等着竣工', '提前']),
    ('INSTALL_COORD', ['约', '预约', '约时间', '约师傅', '约工', '改档期', '安排安装', '上门安装', '安装时间']),
    ('MATERIAL_RECTIFY', ['做错', '装错', '量错', '复尺', '换板', '更换', '问题多']),
    ('MATERIAL_PROGRESS', ['到货', '发货', '预计', '进度', '进仓', '排产', '送货', '什么时候', '哪天', '查一下']),
]

CONF_THRESHOLD = 0.7


def precheck(text):
    t = text or ''
    hits = []
    strong = False
    all_kw = []
    for qtype, kws in STRONG:
        k = [x for x in kws if x in t]
        if k:
            hits.append(qtype)
            strong = True
            all_kw.extend(k)
    for qtype, kws in WEAK:
        k = [x for x in kws if x in t]
        if k:
            if qtype not in hits:
                hits.append(qtype)
            all_kw.extend(k)
    return {'hint_types': hits, 'strong': strong, 'keywords': sorted(set(all_kw))}


def extract(text):
    '''抽取原文里的动作词 + 证据片段（模型输出需以此为锚，evidence 必须出现在原文）。'''
    t = text or ''
    found = []
    for qtype, kws in STRONG + WEAK:
        for k in kws:
            if k in t:
                found.append({'action_word': k, 'type_hint': qtype})
    # 去重（同词只出现一次）
    seen = set()
    uniq = []
    for f in found:
        if f['action_word'] in seen:
            continue
        seen.add(f['action_word'])
        uniq.append(f)
    # 证据片段：取动作词前后各 6 个字符
    for f in uniq:
        i = t.find(f['action_word'])
        f['evidence'] = t[max(0, i - 6):i + len(f['action_word']) + 6]
    return {'action_words': uniq, 'hint_types': sorted(set(f['type_hint'] for f in uniq))}


def validate(classification, text):
    issues = []
    c = classification or {}
    qtype = c.get('type') or c.get('questionType')
    conf = c.get('confidence')
    reason = c.get('reason')
    action_word = c.get('action_word')
    action_evidence = c.get('action_evidence')
    if qtype not in TYPE_MAP:
        issues.append('type 不在枚举内: %r' % (qtype,))
    if not reason:
        issues.append('缺少 reason')
    if conf is None:
        issues.append('缺少 confidence')
    # 主诉动作证据必须能在原文找到（防模型编造）
    if action_evidence and action_evidence not in (text or ''):
        issues.append('action_evidence 不在原文中（疑似编造）: %r' % action_evidence)
    pre = precheck(text)
    conflict = False
    if pre['strong'] and qtype and qtype not in pre['hint_types']:
        conflict = True
        issues.append('规则强动作 %s 与模型类型 %s 冲突（原文: %s）' % ('/'.join(pre['hint_types']), qtype, '、'.join(pre['keywords'])))
    low_conf = False
    if conf is not None:
        try:
            if float(conf) < CONF_THRESHOLD:
                low_conf = True
                issues.append('置信度偏低: %s' % conf)
        except Exception:
            issues.append('confidence 非数字')
    ok = not issues
    return {'ok': ok, 'conflict': conflict, 'low_confidence': low_conf, 'issues': issues,
            'need_human': conflict or low_conf,
            'normalized': {'questionType': qtype, 'questionTypeName': TYPE_MAP.get(qtype, ''),
                           'confidence': conf, 'reason': reason or '',
                           'action_word': action_word or '', 'action_evidence': action_evidence or ''}}


def write_queue(queue_file, record):
    '''把低置信度/冲突记录追加进人工复核队列（JSONL）。'''
    record = dict(record)
    record.setdefault('created_at', time.strftime('%Y-%m-%d %H:%M:%S'))
    record.setdefault('status', 'pending')
    os.makedirs(os.path.dirname(os.path.abspath(queue_file)), exist_ok=True)
    with open(queue_file, 'a', encoding='utf-8') as f:
        f.write(json.dumps(record, ensure_ascii=False) + '\n')
    return record


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mode', choices=['precheck', 'extract', 'validate', 'queue'], default='precheck')
    ap.add_argument('--text', required=True)
    ap.add_argument('--json', dest='json_str', default='')
    ap.add_argument('--issue-id', default='')
    ap.add_argument('--queue-file', default='human_review_queue.jsonl')
    args = ap.parse_args()
    if args.mode == 'precheck':
        out = precheck(args.text)
    elif args.mode == 'extract':
        out = extract(args.text)
    else:
        try:
            cls = json.loads(args.json_str) if args.json_str else {}
        except Exception as e:
            print(json.dumps({'ok': False, 'conflict': False, 'issues': ['json 解析失败: %s' % e]}, ensure_ascii=False))
            return
        out = validate(cls, args.text)
        if args.mode == 'queue' and out.get('need_human'):
            rec = {'issue_id': args.issue_id, 'text': args.text, 'result': out}
            write_queue(args.queue_file, rec)
            out['queued'] = True
            out['queue_file'] = args.queue_file
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()