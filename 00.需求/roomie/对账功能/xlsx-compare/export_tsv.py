#!/usr/bin/env python3
"""把 compare_v2 的结果导出为结构化 TSV（供评测打分用）"""
import csv, sys
sys.path.insert(0, '.')
from compare_v2 import (load, ts, sim, lcs_len, split_quote, norm, strip_at,
                        is_process, reply_score, PROCESS_WORDS)
from datetime import timedelta

issue = load('issue.tsv')
answer = load('answer.tsv')
gm = [r for r in load('groupmsg.tsv') if ts(r['msg_time'])]
ans_by_issue = {r['issue_id']: r for r in answer}
by_group = {}
for r in gm:
    by_group.setdefault(r['group_id'], []).append(r)

rows = []
for it in issue:
    iid = it['id']; gid = it['group_id']; itime = ts(it['issue_time'])
    sender = it['sender_id']; detail = it['detail']; owner = it['homeowner_name']
    a = ans_by_issue.get(iid)
    msgs = by_group.get(gid, [])
    def near(win):
        return [m for m in msgs if m['sender_id']==sender and abs((ts(m['msg_time'])-itime).total_seconds())<=win]
    cand = near(90) or near(600)
    q = None
    if cand:
        q = max(cand, key=lambda m: sim(detail, m['text_content']) if m['text_content'].strip() else -1)
    if q is None:
        pool = [m for m in msgs if abs((ts(m['msg_time'])-itime).total_seconds())<=7200 and m['text_content'].strip()]
        if pool:
            best = max(pool, key=lambda m: sim(detail, m['text_content']))
            if sim(detail, best['text_content']) > 0.05:
                q = best
    repl = []
    if q:
        qtime = ts(q['msg_time'])
        for m in msgs:
            mt = ts(m['msg_time'])
            if qtime < mt <= qtime + timedelta(hours=24):
                if m['sender_type'] not in ('1', '100'): continue
                sc, strong = reply_score(m, detail, owner, q['text_content'])
                if sc > 0:
                    repl.append((sc, m))
    repl.sort(key=lambda x: (-x[0], ts(x[1]['msg_time'])))
    self_ans = ''
    self_note = False
    has_strong = any(s >= 40 for s, _ in repl)
    if q and q['sender_type'] in ('1', '100'):
        qt, qa = split_quote(q['text_content'])
        if qa and norm(qa) not in {norm(w) for w in PROCESS_WORDS} and len(norm(qa)) >= 4:
            self_ans = qa
        elif (sim(detail, q['text_content']) >= 0.15 or lcs_len(detail, q['text_content']) >= 6) and not has_strong:
            self_note = True
    # 确定回复与状态
    if self_ans:
        reply_text = self_ans
        reply_src = ('机器人-云助理' if q['sender_type']=='100' else '人工-' + q['sender_name'])
        reply_time = q['msg_time']
        status = '提问消息即回复'
    elif self_note:
        reply_text = ''
        reply_src = q['sender_name'] if q else ''
        reply_time = q['msg_time'] if q else ''
        status = '云助理消息被识别为问题'
    else:
        strong = [x for x in repl if x[0] >= 40]
        if strong:
            m = strong[0][1]
            qt, ans = split_quote(m['text_content'])
            reply_text = ans or m['text_content']
            reply_src = ('机器人-云助理' if m['sender_type']=='100' else '人工-' + m['sender_name'])
            reply_time = m['msg_time']
            status = '已配'
        elif q is None:
            reply_text = reply_src = reply_time = ''
            status = '提问消息缺失'
        else:
            reply_text = reply_src = reply_time = ''
            status = '24h内无实质回复'
    rows.append(dict(
        issue_id=iid,
        issue_time=it['issue_time'],
        owner=owner,
        question=detail.replace('\t',' ').replace('\n',' '),
        ai_reply=(a['reply_detail'].replace('\t',' ').replace('\n',' ') if a else ''),
        yunzhuli_reply=reply_text.replace('\t',' ').replace('\n',' '),
        reply_source=reply_src,
        reply_time=reply_time,
        status=status,
        q_msg=(q['text_content'][:80].replace('\t',' ').replace('\n',' ') if q else ''),
    ))

cols = ['issue_id','issue_time','owner','question','ai_reply','yunzhuli_reply','reply_source','reply_time','status','q_msg']
w = csv.DictWriter(sys.stdout, fieldnames=cols, delimiter='\t', lineterminator='\n')
w.writeheader()
for r in rows:
    w.writerow(r)
