# -*- coding: utf-8 -*-
"""一键运行：prepare -> (人工/模型判定) -> summarize。

用法：
    python3 eval_run.py --pt 20261222000000 \
        --groups 10955614809219144,10774717501081223 \
        --materials 029006010,029006013,029006005 \
        --out-dir ./run_20261222

说明：本脚本只负责数据准备与报告汇总；判定（verdicts.json）需要由人/AI 逐条阅读
candidates.json 中的 AI 推荐回复与候选群消息后填写，或使用 --auto 进行规则判定。
"""
import argparse
import json
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--pt', required=True)
    ap.add_argument('--groups', required=True)
    ap.add_argument('--materials', required=True)
    ap.add_argument('--issue-type', default='2')
    ap.add_argument('--out-dir', required=True)
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    cmd = [sys.executable, os.path.join(BASE, 'prepare.py'),
           '--pt', args.pt, '--groups', args.groups, '--materials', args.materials,
           '--issue-type', args.issue_type, '--out-dir', args.out_dir]
    print('>>> 1) 数据准备')
    subprocess.run(cmd, check=True)
    print('>>> 2) 等待判定：请阅读', os.path.join(args.out_dir, 'candidates.json'))
    print('        并填写', os.path.join(args.out_dir, 'verdicts.json') + '（格式见 README.md）')
    print('        完成后执行：python3 summarize.py --run-dir', args.out_dir,
          '--verdicts', os.path.join(args.out_dir, 'verdicts.json'))


if __name__ == '__main__':
    main()
