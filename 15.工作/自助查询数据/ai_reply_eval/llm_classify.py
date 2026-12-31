#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM 分类器：对项目经理发的原始消息做问题类型判定（workbuddy 流式接口）。

输入：pm_classification_input.json（build_classification_input.py 产出）
输出：llm_classification_8type.json（逐条 issue 的 action_word / action_evidence / type / confidence / reason）

口径：只看项目经理原话（pm_text），识别「他想让云助理干什么」；
      不看人工回复/处理结果；意图≠结果（想退货但查证不能退，仍是退货）。
类型枚举（八类，与 save-problem 对齐）：
      进度确认 MATERIAL_PROGRESS / 主材问题整改 MATERIAL_RECTIFY /
      云助理操作取消 CLOUD_CANCEL / 约安装 INSTALL_COORD /
      催办加急 URGE_EXPEDITE / 改约改期 RESCHEDULE /
      质量售后 QUALITY_AFTERSALE / 定责赔付 LIABILITY
"""
import argparse
import json
import os
import sys
import time
import urllib.request

CRED_PATH = os.path.expanduser('~/.dsh/.credentials.yaml')
ENDPOINT = 'https://copilot.tencent.com/v2/chat/completions'
MODEL = 'deepseek-v4.1-flash'
UA = 'CLI/unknown CodeBuddy/2.137.1'

TYPE_DEFS = [
    ('MATERIAL_PROGRESS', '进度确认',
     '查进度/问到货时间/问什么时候送/问什么时候安装/信息同步（如客户说可以送货了）；正常供应订单的履约跟进'),
    ('MATERIAL_RECTIFY', '主材问题整改',
     '做错/装错/量错/复尺/换板/更换/问题多；未到售后但属整改的主材问题'),
    ('CLOUD_CANCEL', '云助理操作取消',
     '取消/不要了/不做了/不装了/撤销/减项/退货/退回/退换；明确要求取消预约、订单或退货'),
    ('INSTALL_COORD', '约安装',
     '约时间/约师傅/改档期/协调安装时间/安排安装/上门安装；非质量事故链的正常供应订单约安装'),
    ('URGE_EXPEDITE', '催办加急',
     '催一下/加急/尽快/抓紧/着急/等着竣工/提前；明确要求推动加速'),
    ('RESCHEDULE', '改约改期',
     '改约/改期/改到/延迟/推迟/延后；调整已约或已排的时间'),
    ('QUALITY_AFTERSALE', '质量售后',
     '报修/维修/破损/坏了/失灵/开裂/瑕疵/色差/返修/返厂/质量问题/售后；质量事故'),
    ('LIABILITY', '定责赔付',
     '定责/赔付/赔偿/投诉/费用协商；责任认定与费用赔付'),
]

VALID_TYPES = set(t for t, _, _ in TYPE_DEFS)

SYSTEM_PROMPT = '''你是被窝家装「主材调度群」的问题分类器。只能根据项目经理发的消息原文，判断「项目经理想让云助理干什么」，先抽主诉动作、再落类型。
只输出 JSON，不要解释。

## 输出格式（必须严格）
{"action_word": "原文动作词", "action_evidence": "原文中包含该动作词的连续片段", "type": "八类之一", "reason": "简短理由", "confidence": 0.0~1.0}
- action_word 与 action_evidence 必须能在项目经理原话里逐字找到，禁止改写、拼接或编造；action_evidence 取包含动作词的一小段原文（约 6~40 字）。
- type 必须是下列八类枚举之一，不得自造，不得输出 OTHER 或空值。
- confidence 为 0~1 的小数。

## 八类枚举（八选一）
- MATERIAL_PROGRESS（进度确认）：查进度、问到货/送货/安装时间、问什么时候能到、信息同步（如「定制柜可以送货了」）。
- MATERIAL_RECTIFY（主材问题整改）：做错、装错、量错、复尺、换板、更换、问题多；未到售后但属整改。
- CLOUD_CANCEL（云助理操作取消）：要求取消、不要了、不做了、不装了、撤销、减项、退货、退回、退换。
- INSTALL_COORD（约安装）：约时间、约师傅、约工、改档期、安排安装、上门安装（非质量事故链）。
- URGE_EXPEDITE（催办加急）：催一下、加急、尽快、抓紧、着急、等着竣工、提前。
- RESCHEDULE（改约改期）：改约、改期、改到、延迟、推迟、延后。
- QUALITY_AFTERSALE（质量售后）：报修、维修、破损、坏了、失灵、开裂、瑕疵、色差、返修、返厂、质量问题、售后。
- LIABILITY（定责赔付）：定责、赔付、赔偿、投诉、费用协商。

## 判定决策树（按动作强度从强到弱，取第一个命中的）
1. **质量事故（最高优先）**：报修 / 维修 / 破损 / 坏了 / 失灵 / 开裂 / 瑕疵 / 色差 / 返修 / 返厂 / 质量问题 / 售后 → QUALITY_AFTERSALE；做错 / 装错 / 量错 / 复尺 / 换板 / 更换 / 问题多 → MATERIAL_RECTIFY。
   **即使同时出现「催/加急/尽快/什么时候」，也必须先判质量事故，不许被催办或进度抢走。**
2. **定责赔付**：定责 / 赔付 / 赔偿 / 投诉 / 费用 → LIABILITY（即使后面跟着「协调/催/什么时候」也优先定责）
3. **取消**：取消 / 不要了 / 不做了 / 不装了 / 撤销 / 减项 / 退货 / 退回 / 退换 → CLOUD_CANCEL（退货是取消类的一种诉求）
   **注意：项目经理说「帮我问下厂家，XX 给取消了不给送？」这种是转述业主/厂家说取消、要云助理去问 —— 属问进度，判 MATERIAL_PROGRESS，不是要求取消。只有项目经理自己要求取消才判 CLOUD_CANCEL。**
4. **改约改期**：改约 / 改期 / 改到 / 延迟 / 推迟 / 延后 → RESCHEDULE
5. **催办加急**：催 / 加急 / 尽快 / 抓紧 / 着急 / 等着竣工 / 提前 → URGE_EXPEDITE
   **注意：「催一下下单/催下单」判催办加急；不要因为同句有「复尺」就判整改——复尺只是顺带提的动作。**
6. **约安装**：约 / 预约 / 约时间 / 约师傅 / 约工 / 改档期 / 安排安装 / 上门安装 → INSTALL_COORD
7. **进度确认**：到货 / 发货 / 预计 / 进度 / 进仓 / 排产 / 送货 / 什么时候 / 哪天 / 查一下 / 信息同步 → MATERIAL_PROGRESS
8. 均未命中 → 取最接近的一类并给 confidence <= 0.5，不要留空。

## 核心口径与判例
1. 只看项目经理原话，不看人工回复、系统查证结果、最终是否办成。意图 ≠ 结果。
   「可以取消订单吧」→ CLOUD_CANCEL，即使人工回复「订单已完成无法取消，需走退货」仍判 CLOUD_CANCEL。
2. 决策树按优先级而非出现顺序，质量事故绝对优先于催办与进度：
   「报修几天了…帮忙催一下」→ QUALITY_AFTERSALE 或 MATERIAL_RECTIFY（不许判 URGE_EXPEDITE/MATERIAL_PROGRESS）；
   「帮忙协调一下，已经定责完了」→ LIABILITY；
   「浴室柜拆包是坏的，麻烦反馈厂家」→ QUALITY_AFTERSALE（不是普通整改）。
3. 例外：原文有质量词但主诉其实是追补货/反补的到货物流、问什么时候能到 → MATERIAL_PROGRESS。
4. 「问什么时候安装/到货」→ MATERIAL_PROGRESS；「约明天安装/约师傅/安排安装」→ INSTALL_COORD；「改约/改到X号」→ RESCHEDULE。
5. 一条消息含多个动作，按他真正要推动的动作取一个类型，不要拆成多个；多条消息合并时以主诉动作定一类。
6. 只有「好的/收到/谢谢」等无实质诉求时，按最接近类型给低置信度（<= 0.5）。
'''


def load_token():
    import yaml
    whole = yaml.safe_load(open(CRED_PATH).read())
    refs = whole.get('refs', {})
    if 'WORKBUDDY_LOGIN_SESSIONS' in refs:
        sess = json.loads(refs['WORKBUDDY_LOGIN_SESSIONS'])
        auth = sess['sessions'][0]['auth']
        return auth['accessToken']
    if 'WORKBUDDY_LOGIN_SESSION' in refs:
        sess = json.loads(refs['WORKBUDDY_LOGIN_SESSION'])
        return sess['auth']['accessToken']
    raise RuntimeError('no workbuddy token in ~/.dsh/.credentials.yaml')


def chat(messages, model=MODEL, token=None, timeout=90):
    tok = token or load_token()
    body = {'model': model, 'messages': messages, 'stream': True,
            'temperature': 0.1, 'max_tokens': 512}
    req = urllib.request.Request(ENDPOINT, data=json.dumps(body).encode(),
        headers={'Authorization': 'Bearer ' + tok, 'Content-Type': 'application/json',
                 'User-Agent': UA, 'x-product': 'SaaS'})
    chunks = []
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for line in r:
            line = line.decode('utf8', 'ignore').strip()
            if line.startswith('data: '):
                payload = line[6:]
                if payload == '[DONE]':
                    break
                try:
                    d = json.loads(payload)
                except Exception:
                    continue
                choices = d.get('choices') or []
                if choices:
                    delta = choices[0].get('delta') or {}
                    c = delta.get('content')
                    if c:
                        chunks.append(c)
    return ''.join(chunks)


def parse_json(text):
    text = (text or '').strip()
    i, j = text.find('{'), text.rfind('}')
    if i >= 0 and j > i:
        try:
            return json.loads(text[i:j+1])
        except Exception:
            pass
    return None


def normalize_record(parsed, raw, issue_id, pm_text):
    """统一成评测字段；type 非法或不可解析时标 None，方便断点续跑重试。"""
    if parsed is None:
        return {'issue_id': issue_id, 'action_word': '', 'action_evidence': '',
                'llm_type': None, 'confidence': 0, 'reason': 'LLM 输出不可解析',
                'pm_text': pm_text, 'raw': (raw or '')[:300]}
    qtype = parsed.get('type') or parsed.get('questionType')
    if qtype not in VALID_TYPES:
        return {'issue_id': issue_id, 'action_word': str(parsed.get('action_word') or ''),
                'action_evidence': str(parsed.get('action_evidence') or ''),
                'llm_type': None, 'confidence': 0,
                'reason': 'LLM 输出类型非法: %r' % (qtype,),
                'pm_text': pm_text, 'raw': (raw or '')[:300]}
    try:
        conf = float(parsed.get('confidence'))
    except Exception:
        conf = 0.0
    return {
        'issue_id': issue_id,
        'action_word': str(parsed.get('action_word') or ''),
        'action_evidence': str(parsed.get('action_evidence') or ''),
        'llm_type': qtype,
        'confidence': conf,
        'reason': str(parsed.get('reason') or ''),
        'pm_text': pm_text,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', required=True)
    ap.add_argument('--output', required=True)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--sleep', type=float, default=0.6)
    ap.add_argument('--no-resume', action='store_true')
    args = ap.parse_args()

    data = json.load(open(args.input, encoding='utf-8'))
    data = [x for x in data if (x.get('pm_text') or '').strip()]
    token = load_token()
    out = []
    done_ids = set()
    if not args.no_resume and os.path.exists(args.output):
        try:
            prev = json.load(open(args.output, encoding='utf-8'))
            for rec in prev:
                if rec.get('llm_type') in VALID_TYPES and rec.get('issue_id') is not None:
                    done_ids.add(str(rec['issue_id']))
            out = list(prev)
            print('resume: skip', len(done_ids), 'already done', flush=True)
        except Exception as e:
            print('resume load failed:', e, flush=True)

    n_done = 0
    n_new = 0
    for x in data:
        issue_id = x['issue_id']
        pm_text = x.get('pm_text') or ''
        if str(issue_id) in done_ids:
            continue
        user = (
            "项目经理原话：\n" + pm_text + "\n\n"
            '请只依据上述项目经理原话，先抽 action_word / action_evidence，再按八类决策树落 type，'
            '输出 JSON：{"action_word":"...","action_evidence":"...","type":"...","reason":"...","confidence":0.0~1.0}'
        )
        try:
            raw = chat([{'role': 'system', 'content': SYSTEM_PROMPT},
                        {'role': 'user', 'content': user}], token=token)
            parsed = parse_json(raw)
            rec = normalize_record(parsed, raw, issue_id, pm_text)
        except Exception as e:
            rec = {'issue_id': issue_id, 'action_word': '', 'action_evidence': '',
                   'llm_type': None, 'confidence': 0,
                   'reason': '调用失败: ' + str(e)[:200], 'pm_text': pm_text}
        out.append(rec)
        n_done += 1
        n_new += 1
        if n_new % 20 == 0:
            print('  ...', n_done, '/', len(data), flush=True)
            json.dump(out, open(args.output, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
        if args.limit and n_new >= args.limit:
            break
        time.sleep(args.sleep)
    # 保持与输入顺序一致
    by_id = {str(r['issue_id']): r for r in out}
    ordered = [by_id[str(x['issue_id'])] for x in data if str(x['issue_id']) in by_id]
    json.dump(ordered, open(args.output, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('done', len(ordered), 'saved', args.output, flush=True)


if __name__ == '__main__':
    main()
