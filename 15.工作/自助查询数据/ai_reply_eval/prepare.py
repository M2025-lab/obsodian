# -*- coding: utf-8 -*-
"""准备阶段：从奥丁拉取指定分区的三张表 + 有 AI 回复的 issue 及候选群消息。

用法：
    python3 prepare.py --pt 20261222000000 --groups 10955614809219144,10774717501081223 \
        --materials 029006010,029006013,029006005 --issue-type 2 --out-dir ./run_20261222

产出（在 out-dir 下）：
    messages.json      全量群消息（已校验与 lineNumber 一致）
    issue_answer.json  全部候选 issue 与 AI 回复（LEFT JOIN，含 detail/homeowner_name/issue_time）
    candidates.json    每条有 AI 回复的 issue 的候选群消息（按业主姓名 + 邻近时间窗匹配）
    config.json        本次运行参数
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from odin_client import OdinClient

TABLE_ISSUE = 'ods.ods_plat_agenda_roomie_msg_issue_da'
TABLE_ANSWER = 'ods.ods_plat_agenda_roomie_msg_answer_da'
TABLE_MESSAGE = 'ods.ods_plat_agenda_roomie_group_message_da'


def parse_time(s):
    if not s or s == 'null':
        return None
    from datetime import datetime
    m = re.match(r'(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})', str(s))
    return datetime.strptime(m.group(1), '%Y-%m-%d %H:%M:%S') if m else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--pt', required=True, help='数据分区，如 20261222000000')
    ap.add_argument('--groups', required=True, help='逗号分隔的 group_id')
    ap.add_argument('--materials', required=True, help='逗号分隔的 material_code')
    ap.add_argument('--issue-type', default='2', help='issue type，默认 2')
    ap.add_argument('--window-hours', type=float, default=72, help='按业主匹配群消息的时间窗（小时，双向）')
    ap.add_argument('--out-dir', required=True)
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    groups = [x.strip() for x in args.groups.split(',') if x.strip()]
    materials = [x.strip() for x in args.materials.split(',') if x.strip()]
    g_in = ','.join("'" + g + "'" for g in groups)
    m_in = ','.join("'" + m + "'" for m in materials)
    pt = args.pt.strip()

    odin = OdinClient()
    json.dump(vars(args), open(os.path.join(args.out_dir, 'config.json'), 'w'), ensure_ascii=False, indent=2)

    # 1) 全量群消息（三列 + msg_time 便于核对），按 group_id, msg_time 排序
    msg_sql = (
        f"SELECT group_id, sender_id, text_content, msg_time FROM {TABLE_MESSAGE} "
        f"WHERE pt = '{pt}' AND group_id IN ({g_in}) AND sender_type IN (1, 100) "
        f"ORDER BY group_id, msg_time"
    )
    msgs = odin.run_all(msg_sql, order_by='group_id, msg_time')
    assert len(msgs['rows']) == msgs['lineNumber'], (len(msgs['rows']), msgs['lineNumber'])
    json.dump(msgs, open(os.path.join(args.out_dir, 'messages.json'), 'w'), ensure_ascii=False, indent=2)
    print(f'[1/3] 群消息 {len(msgs["rows"])} 条 ({len(msgs["pages"])} 页)', flush=True)

    # 2) 候选 issue LEFT JOIN AI 回复
    ia_sql = (
        "SELECT i.id, i.group_id, i.type, i.material_code, i.material_name, i.homeowner_name, "
        "i.detail, i.issue_time, a.reply_detail, a.gmt_create AS answer_time, i.status "
        f"FROM {TABLE_ISSUE} i "
        f"LEFT JOIN {TABLE_ANSWER} a ON a.issue_id = i.id AND a.pt = '{pt}' "
        f"WHERE i.pt = '{pt}' AND i.group_id IN ({g_in}) "
        f"AND i.type = '{args.issue_type}' AND i.material_code IN ({m_in}) "
        f"ORDER BY i.id"
    )
    ia = odin.run(ia_sql)
    # 超过 200 条时自动分页
    if int(ia.get('lineNumber') or 0) > len(ia.get('results', [])):
        ia = odin.run_all(ia_sql, order_by='i.id')
        ia_rows = ia['rows']
    else:
        ia_rows = ia.get('results', [])
    json.dump({'headers': ia.get('headers'), 'rows': ia_rows, 'lineNumber': ia.get('lineNumber')},
              open(os.path.join(args.out_dir, 'issue_answer.json'), 'w'), ensure_ascii=False, indent=2)
    answered = [r for r in ia_rows if r[8] not in ('null', '', None)]
    print(f'[2/3] 候选 issue {len(ia_rows)} 条，其中有 AI 推荐回复 {len(answered)} 条', flush=True)

    # 3) 为每条有 AI 回复的 issue 找候选群消息（业主姓名命中 + 邻近时间窗）
    candidates = []
    for r in answered:
        iid, gid, typ, mat, matname, owner, detail, itime, reply, atime, status = r[:11]
        t = parse_time(itime)
        hits = []
        for m in msgs['rows']:
            mgid, sid, txt, mt = m[:4]
            mt_obj = parse_time(mt)
            if t and mt_obj and abs((mt_obj - t).total_seconds()) > args.window_hours * 3600:
                continue
            if owner and owner in (txt or ''):
                hits.append({'msg_time': mt, 'sender_id': sid, 'group_id': mgid, 'text': txt,
                             'offset_hours': round((mt_obj - t).total_seconds() / 3600, 2) if (t and mt_obj) else None})
        hits.sort(key=lambda x: x['msg_time'])
        candidates.append({
            'issue_id': iid, 'group_id': gid, 'material': matname, 'owner': owner,
            'issue_time': itime, 'question_detail': detail, 'ai_reply': reply,
            'answer_time': atime, 'status': status, 'candidate_messages': hits,
        })
    json.dump(candidates, open(os.path.join(args.out_dir, 'candidates.json'), 'w'), ensure_ascii=False, indent=2)
    print(f'[3/3] 候选对齐表已写出：{os.path.join(args.out_dir, "candidates.json")}', flush=True)
    for c in candidates:
        print(f"  issue {c['issue_id']} {c['owner']} -> {len(c['candidate_messages'])} 条候选群消息", flush=True)


if __name__ == '__main__':
    main()
