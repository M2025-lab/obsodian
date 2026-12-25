#!/usr/bin/env python3
"""同一问题：AI推荐回复(answer) vs 云助理群内回复(groupmsg) 对比 v2
锚定: issue -> 同群+同sender+±10min取文本最似提问消息; 回复=提问后24h内引用/业主名匹配
输出: 对比文档 markdown
"""
import csv, re, sys
from datetime import datetime, timedelta

def load(f):
    with open(f) as fh:
        return list(csv.DictReader(fh, delimiter='\t'))

def ts(s):
    s = s.strip()
    if not s or s.startswith('7') or len(s) < 10:
        return None
    try: return datetime.strptime(s[:19], '%Y-%m-%d %H:%M:%S')
    except ValueError: return None

def grams(s, n=2):
    s = re.sub(r'\s+', '', s)
    return {s[i:i+n] for i in range(max(0, len(s)-n+1))}

def sim(a, b):
    ga, gb = grams(a), grams(b)
    if not ga or not gb: return 0.0
    return len(ga & gb) / len(ga | gb)

def split_quote(text):
    """拆分「引用------回答」格式"""
    if '------' in text:
        q, a = text.split('------', 1)
        return q.strip(), a.strip()
    return text, ''

PROCESS_WORDS = {'收到', '稍等', '好的', '收到稍等', '玫瑰', '抱拳', '好嘞', '收到多谢', '再联系', '好的安排了', '收到稍等这个需要同步设计师减'}

def norm(s):
    return re.sub(r'[，,。.\s@:：、]', '', s or '')

def strip_at(s):
    """剥离 @xxx 提及前缀/片段"""
    return re.sub(r'@\S+', '', s or '')

def is_process(m):
    t = m['text_content'].strip()
    if m['media_type'] == 'IMAGE': return True
    if not t: return True
    tn = norm(strip_at(t))
    if tn in {norm(w) for w in PROCESS_WORDS}: return True
    if any(tn.endswith(w) for w in ['收到', '稍等', '好的', '好嘞', '再联系', '多谢', '安排了']): return True
    if set(tn) <= {'[', ']', '玫', '瑰', '抱', '拳', '合', '十', '强', 'O', 'K', 'o', 'k'}: return True
    return False

def lcs_len(a, b):
    """字符级最长公共子串长度（去空白标点、@提及后）"""
    a, b = norm(strip_at(a)), norm(strip_at(b))
    if not a or not b: return 0
    la, lb = len(a), len(b)
    dp = [0] * (lb + 1)
    best = 0
    for i in range(1, la + 1):
        prev = 0
        for j in range(1, lb + 1):
            cur = dp[j]
            if a[i-1] == b[j-1]:
                dp[j] = prev + 1
                best = max(best, dp[j])
            else:
                dp[j] = 0
            prev = cur
    return best

def reply_score(m, issue_text, owner, q_text=''):
    """打分：本消息是不是该 issue 的回复。引用部分优先与提问消息原文比"""
    text = m['text_content']
    if is_process(m): return -1, False
    quote, ans = split_quote(text)
    target = q_text or issue_text
    score = 0.0
    qsim = sim(issue_text, quote) if quote else 0.0
    strong = False
    if quote:
        if sim(target, quote) >= 0.4 or lcs_len(target, quote) >= 4 or (owner and owner in quote) or qsim >= 0.25:
            score += 100 + qsim*50; strong = True  # 引用命中=强锚
        elif sim(target, quote) >= 0.15 or qsim >= 0.1:
            score += 20 + qsim*50
    # 回答部分或全文含业主名（引用格式下若引用与本问题无关则弱化）
    hay = (ans or text)
    if owner and owner.strip():
        owner_names = [owner.strip(), owner.strip().replace('家','')]
        bonus = 40 if (not quote or qsim >= 0.12) else 15
        for on in owner_names:
            if on and on in hay and len(on) >= 2:
                score += bonus
    # 与 issue 文本直接相似
    score += sim(issue_text, hay) * 60
    return score, strong

issue = load('issue.tsv')
answer = load('answer.tsv')
gm = [r for r in load('groupmsg.tsv') if ts(r['msg_time'])]
ans_by_issue = {r['issue_id']: r for r in answer}
by_group = {}
for r in gm:
    by_group.setdefault(r['group_id'], []).append(r)

results = []
for it in issue:
    iid = it['id']; gid = it['group_id']; itime = ts(it['issue_time'])
    sender = it['sender_id']; detail = it['detail']; owner = it['homeowner_name']
    a = ans_by_issue.get(iid)
    msgs = by_group.get(gid, [])
    # 提问锚定：±90s 内同 sender 取文本最似；否则 ±10min 同 sender 文本最似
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
    # 回复匹配：提问后 24h，打分取 top
    repl = []
    if q:
        qtime = ts(q['msg_time'])
        for m in msgs:
            mt = ts(m['msg_time'])
            if qtime < mt <= qtime + timedelta(hours=24):
                if m['sender_type'] not in ('1', '100'): continue
                sc, strong = reply_score(m, detail, owner, q['text_content'] if q else '')
                if sc > 0:
                    repl.append((sc, m))
    repl.sort(key=lambda x: (-x[0], ts(x[1]['msg_time'])))
    # 特殊：提问消息本身是「引用------回答」格式且回答部分非过程话术 → 本条即云助理回复消息被识别为问题
    self_ans = ''
    self_note = False
    has_strong = any(s >= 40 for s, _ in repl)
    if q and q['sender_type'] in ('1', '100'):
        qt, qa = split_quote(q['text_content'])
        if qa and norm(qa) not in {norm(w) for w in PROCESS_WORDS} and len(norm(qa)) >= 4:
            self_ans = qa
        elif (sim(detail, q['text_content']) >= 0.15 or lcs_len(detail, q['text_content']) >= 6) and not has_strong:
            self_note = True  # 无引用格式但文本高度吻合且无后续回复 → 云助理主动同步消息被识别为问题
    results.append(dict(it=it, ans=a, q=q, repl=repl, self_ans=self_ans, self_note=self_note))

if __name__ == '__main__':
    # ===== 输出 markdown =====
    out = []
    out.append('# 同一问题：云助理群内回复 vs AI 推荐回复对比')
    out.append('')
    out.append(f'- 数据源：群问题 {len(issue)} 条 / AI推荐回复 answer 表 / 原始群消息 {len(gm)} 条')
    out.append(f'- 锚定：提问=同群同发送人±10min文本最似；回复=提问后24h内，引用匹配（「引用------回答」格式）优先、业主名匹配次之')
    out.append(f'- 云助理口径：群里实际回复 = type=100「云助理」账号 + type=1 人工（黄佳丽/周小燕等）；AI推荐 = roomie_msg_answer 存档')
    out.append(f'- 生成时间：2026-12-25')
    out.append('')
    def fmsg(x):
        """(score, msg) -> 展示文本"""
        m = x[1]
        qt, ans = split_quote(m['text_content'])
        return f"{ans or m['text_content'][:40]}({m['msg_time'][5:16]})"

    n_ok = sum(1 for r in results if (r['self_ans'] or r['self_note'] or any(s >= 40 for s, _ in r['repl'])))
    out.append(f'**覆盖：23 条问题中，{sum(1 for r in results if r["q"])} 条锚到提问消息，{n_ok} 条配到群内回复，{sum(1 for r in results if r["ans"])} 条有 AI 推荐。**')
    out.append('')
    for r in results:
        it, a, q, repl, self_ans, self_note = r['it'], r['ans'], r['q'], r['repl'], r['self_ans'], r['self_note']
        iid = it['id']
        out.append(f"## {iid}｜{it['issue_time'][5:16]}｜{it['sender_name'].split('(')[0]}｜{it['homeowner_name'] or '无业主名'}")
        out.append('')
        out.append(f"- **问题**：{it['detail']}")
        out.append(f"- **AI推荐**：{a['reply_detail'] if a else '（无推荐存档）'}")
        if q:
            out.append(f"- **提问消息**：`{q['msg_time'][5:19]}` {q['sender_name']}: {q['text_content'][:100]}")
        else:
            out.append(f"- **提问消息**：⚠️ 群消息导出中未找到（issue_time={it['issue_time']}）")
        if self_ans:
            src = '云助理机器人' if q['sender_type']=='100' else f"人工-{q['sender_name']}"
            out.append(f"- **云助理回复**（{src}，即提问消息本身 `{q['msg_time'][5:19]}`）：{self_ans[:120]}")
            if repl:
                extra = '；'.join(fmsg(x) for x in repl[:3])
                out.append(f"  - 后续相关消息：{extra[:250]}")
        elif self_note:
            out.append(f"- **云助理回复**：⚠️ 本条为云助理主动同步/回复消息被 AI 识别为问题，回复内容即提问消息本身；无独立后续回复")
        elif repl:
            strong = [x for x in repl if x[0] >= 40]
            if strong:
                m = strong[0][1]
                qt, ans = split_quote(m['text_content'])
                src = '云助理机器人' if m['sender_type']=='100' else f"人工-{m['sender_name']}"
                out.append(f"- **云助理回复**（{src} `{m['msg_time'][5:19]}`）：{ans if ans else m['text_content'][:120]}")
                rest = [x for x in repl if x is not strong[0]][:3]
                if rest:
                    extra = '；'.join(fmsg(x) for x in rest)
                    out.append(f"  - 其他相关回复：{extra[:250]}")
            else:
                extra = '；'.join(fmsg(x) for x in repl[:3])
                out.append(f"- **云助理回复**：24h内未见实质回复（仅弱相关消息：{extra[:200]}）")
        else:
            out.append(f"- **云助理回复**：24h内群内未见实质回复")
        out.append('')

    print('\n'.join(out))
