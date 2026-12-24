# Roomie AI 推荐回复准确率评估流程（SOP）

## 目标

评估「AI 推荐回复」与「群消息中人工实际回复」的一致率：
- 是否是同一个东西、同一个时间、同一个事件
- 说法不同但表述内容一致，也算一致

## 目录结构

```
10.工作/自助查询数据/ai_reply_eval/
├── odin_client.py    通用奥丁客户端（本机 Edge 登录态 + SQL 分页拉全量）
├── prepare.py        拉三张表 + 生成 issue↔群消息候选对齐表
├── summarize.py      合并人工/模型判定 → report.md/csv/json
├── run.py            一键入口（prepare + 提示后续步骤）
└── run_<pt>/         单次运行产物
    ├── config.json
    ├── messages.json        全量群消息（已校验 = lineNumber）
    ├── issue_answer.json    候选 issue 与 AI 回复（LEFT JOIN）
    ├── candidates.json      每条有 AI 回复的 issue + 候选群消息
    ├── verdicts.json        逐条判定（人工/AI 填写）
    └── report.{md,csv,json} 最终评估报告
```

## 前置条件

- 本机 Edge 已登录 odin.ke.com 或 login.ke.com（脚本会自动读 Edge cookie，失效时用 CAS TGC 刷新）。
- 本机 Python 3 + pycryptodome（`from Crypto.Cipher import AES`）。
- 访问内网奥丁：`http://odin.adhoc.ke.com`。

## 第 1 步：数据准备

```bash
cd 10.工作/自助查询数据/ai_reply_eval
python3 prepare.py \
  --pt 20261222000000 \
  --groups 10955614809219144,10774717501081223 \
  --materials 029006010,029006013,029006005 \
  --issue-type 2 \
  --out-dir ./run_20261222
```

产出：
- `messages.json`：全量群消息（和 `lineNumber` 校验一致）
- `issue_answer.json`：115 条候选 issue，其中 12 条有 AI 回复
- `candidates.json`：12 条有 AI 回复的 issue，每条附带按「业主姓名 + 时间窗（默认 ±72h）」匹配到的候选群消息

> 为什么需要候选对齐：`issue` 表没有 `group_message_ids` 字段，只能用业主姓名 + 邻近时间窗在 1585 条群消息里找候选。

## 第 2 步：逐条判定

打开 `run_20261222/candidates.json`，对每条 issue 的 `ai_reply` 与 `candidate_messages[].text` 逐条对比：

判定口径：
- **一致**：同一个东西（物料/对象）、同一个时间、同一个事件；表述不同但内容等价也算一致
  - 例：群消息「今天工厂已经发货了，预计3天左右到工地」→ AI「预计在2026年12月25日完成送货」= 一致
  - 例：群消息「最快后天送货」→ AI「预计在2026年12月24日完成送货」= 一致
- **不一致**：时间不同、对象不同、答非所问、事实前提相反、只说「建议人工核实」而群内已有明确结论等

把判定写入 `run_20261222/verdicts.json`，格式：

```json
[
  {
    "issue_id": "410",
    "verdict": "不一致",
    "human_reply": "李静静家定制柜已安排 明天送货",
    "human_time": "2026-12-17 10:34:44",
    "reason": "AI称系统暂无预计时间建议人工核实，群内已明确明天送货"
  }
]
```

## 第 3 步：汇总报告

```bash
python3 summarize.py --run-dir ./run_20261222 --verdicts ./run_20261222/verdicts.json --out-dir ./run_20261222
```

产出 `report.md` / `report.csv` / `report.json`，包含一致率、逐条明细与理由。

## 第 4 步（可选）：一键入口

```bash
python3 run.py --pt 20261222000000 \
  --groups 10955614809219144,10774717501081223 \
  --materials 029006010,029006013,029006005 \
  --out-dir ./run_20261222
```

## 注意事项

1. 奥丁结果接口单次最多返回 200 条；`odin_client.py` 的 `run_all()` 已用 ROW_NUMBER 分页拉全量。
2. 奥丁导出的 Excel/CSV 会把含换行/制表符的消息拆行，**不要**用导出文件，必须用接口 JSON。
3. 判定时如果业主姓名在群消息中有多处匹配，按 issue_time 最近、语义最相关的那条确定；存疑的在 reason 中说明。
4. 换分组/物料/日期只需改 `--pt`、`--groups`、`--materials` 参数。

## 已验证的 2026-12-22 结果

- 群消息 1585 条，候选 issue 115 条，有 AI 回复 12 条
- **一致 2/12 = 16.7%**（448 时光、469 胡光辉）
- 详细报告见 `run_20261222/report.md`
