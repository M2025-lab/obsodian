# -*- coding: utf-8 -*-
"""汇总阶段：把人工/模型判定结果（verdicts.json）合并成评估报告。

verdicts.json 格式：列表，每项至少包含：
    issue_id, verdict ("一致"|"不一致"), reason, human_reply, human_time

用法：
    python3 summarize.py --run-dir ./run_20261222 --verdicts ./run_20261222/verdicts.json \
        --out-dir ./run_20261222

产出：
    report.md / report.csv / report.json
"""
import argparse
import csv
import json
import os

COLS = ['issue_id', 'owner', 'material', 'issue_time', 'question_detail',
        'ai_reply', 'human_reply', 'human_time', 'verdict', 'reason']


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--run-dir', required=True)
    ap.add_argument('--verdicts', required=True)
    ap.add_argument('--out-dir', default=None)
    args = ap.parse_args()
    out_dir = args.out_dir or args.run_dir
    os.makedirs(out_dir, exist_ok=True)

    cand = json.load(open(os.path.join(args.run_dir, 'candidates.json')))
    verdicts = {str(v['issue_id']): v for v in json.load(open(args.verdicts))}
    cfg = {}
    cfg_path = os.path.join(args.run_dir, 'config.json')
    if os.path.exists(cfg_path):
        cfg = json.load(open(cfg_path))

    missing = [c['issue_id'] for c in cand if str(c['issue_id']) not in verdicts]
    if missing:
        print('WARNING 以下 issue 尚未判定:', missing)

    rows = []
    for c in cand:
        v = verdicts.get(str(c['issue_id']), {})
        rows.append({
            'issue_id': c['issue_id'],
            'owner': c['owner'],
            'material': c['material'],
            'issue_time': c['issue_time'],
            'question_detail': c['question_detail'],
            'ai_reply': c['ai_reply'],
            'human_reply': v.get('human_reply', ''),
            'human_time': v.get('human_time', ''),
            'verdict': v.get('verdict', '待判定'),
            'reason': v.get('reason', ''),
        })

    total = len(rows)
    ok = sum(1 for r in rows if r['verdict'] == '一致')
    pending = sum(1 for r in rows if r['verdict'] == '待判定')
    decided = total - pending
    rate = round(ok * 100.0 / decided, 1) if decided else 0.0

    with open(os.path.join(out_dir, 'report.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        w.writerows(rows)

    NL = chr(10)
    md = [
        '# AI 推荐回复准确率评估%s' % ('（pt=' + cfg.get('pt', '') + '）' if cfg else ''),
        '',
        '- 分区：%s' % cfg.get('pt', ''),
        '- 群：%s' % cfg.get('groups', ''),
        '- 物料：%s' % cfg.get('materials', ''),
        '- 判定口径：AI 推荐回复与群消息实际回复是否为「同一个东西、同一个时间、同一个事件」；说法不同但表述内容一致也算一致',
        '- 结果：**一致 %d/%d = %.1f%%**（待判定 %d 条）' % (ok, decided, rate, pending),
        '',
        '| issue_id | 业主 | 物料 | 时间 | 问题 | AI 推荐回复 | 群消息实际回复 | 判定 | 理由 |',
        '| --- | --- | --- | --- | --- | --- | --- | --- | --- |',
    ]
    for r in rows:
        cells = [str(r[k] or '').replace('|', chr(92) + '|').replace(NL, '<br>')
                 for k in ['issue_id', 'owner', 'material', 'issue_time', 'question_detail',
                           'ai_reply', 'human_reply', 'verdict', 'reason']]
        md.append('| ' + ' | '.join(cells) + ' |')
    open(os.path.join(out_dir, 'report.md'), 'w', encoding='utf-8').write(NL.join(md) + NL)

    json.dump({'pt': cfg.get('pt'), 'total': total, 'decided': decided, 'consistent': ok,
               'pending': pending, 'rate': rate,
               'rows': rows}, open(os.path.join(out_dir, 'report.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=2)
    print('一致 %d/%d = %.1f%%（待判定 %d）' % (ok, decided, rate, pending))
    print('报告已写出:', out_dir)


if __name__ == '__main__':
    main()
