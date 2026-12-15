---
name: roomie-issue-table
description: 问题落表 Skill——把会话里识别出的业务问题写进问题表，支持新建行、追问追加、事实修订、一条拆成两条、结项与撤销。定义表行字段、会话索引、写入语义与存储适配层。当需要把群消息分析结果落表、或在同一会话内更新已落表的问题时使用。
---

# 问题落表（Roomie Issue Table）

本 Skill 只管一件事：**问题怎么进表、怎么改表**。判问题、写回复不在这里（在 `roomie-agent`）。

**一条业务问题 = 表里一行。** 追问不改行数，只改行的内容；一个问题变成两个，才多出一行。

## 一、表行结构（唯一契约）

| 字段 | 类型 | 说明 |
|---|---|---|
| `issueId` | string | 行主键。首次落表时生成，格式 `{sessionId短码}-{序号}`，如 `a7f3-001`。**生成后永不变** |
| `sessionId` | string | 会话 ID（一用户一会话），表按它分区 |
| `seq` | int | 会话内自增序号，从 1 开始，不复用 |
| `homeownerName` | string | 业主姓名；原文没出现业主姓名时填空串，禁止编造 |
| `materialName` | string | 品类规范词，逐字符与编码表一致 |
| `materialCode` | string | 该规范词所在表行的编码，原样照抄 |
| `questionType` | string | `MATERIAL_RECTIFY` / `MATERIAL_PROGRESS` / `CLOUD_CANCEL` / `INSTALL_COORD` / `OTHER` |
| `detail` | string | 一句话：业主、地址、供应商、品类、任务类型、诉求、当前进展 |
| `status` | string | `OPEN` 进行中 / `RESOLVED` 已解决 / `MERGED` 已并入他行 / `VOID` 作废 |
| `msgIds` | int[] | 本问题覆盖的全部消息编号（含追问），只增不减 |
| `firstAskMsgId` | int | 首问消息编号，落表时确定后不再变 |
| `lastMsgId` | int | 当前最新消息编号，每次 UPDATE 刷新 |
| `replyVersion` | int | 该行回复版本，从 1 开始；每次基于新事实重发回复就 +1 |
| `resolved` | bool | 与 `status` 保持一致，`RESOLVED` 时为 true |
| `createdAt` / `updatedAt` | string | 落表/最后变更时间，ISO 8601 |

**行内容一律整体覆盖写，不做字段级补丁。** 改表时写出完整新行，避免半更新状态。

## 二、写入语义（五种操作，命中即停）

| 操作 | 什么时候用 | 对表的动作 |
|---|---|---|
| `CREATE` | 本轮消息里有**此前表里没有的**业务问题 | 新增一行，`seq` 取当前最大值 +1，`replyVersion=1` |
| `APPEND` | 追问/催办/补充答复，**问题本身没变**（同业主、同诉求品类、同问题类型） | 原行 `msgIds` 追加、`lastMsgId` 刷新、`detail` 补最新进展；**不新增行** |
| `AMEND` | 追问带来**事实变更**（改约日期、换供应商、诉求从查进度变成约档期） | 原行整体重写（`detail`/`questionType`/`materialName` 可改），`replyVersion` +1 |
| `SPLIT` | 原一行里其实装着**两个及以上问题**（跨业主、跨品类且各有诉求、跨问题类型） | 原行置 `VOID` 或 `MERGED`，按拆出的每个问题各 `CREATE` 一行，`msgIds` 按问题归属分到各行 |
| `RESOLVE` | 云助理明确答复已约好时间/处理完结 | 原行 `status=RESOLVED`、`resolved=true`、`replyVersion` +1 |

都不满足（纯寒暄、与任何行无关的通知）→ **NOOP**，不写表。

### 2.1 判定顺序

```
本轮消息
  ├─ 是业务问题吗？ ──否──> NOOP
  └─是
     ├─ 能对上表里某一行（同业主 + 同诉求品类 + 同问题类型）吗？
     │    ├─ 能，且只是追问/补充 ──> APPEND
     │    ├─ 能，但事实变了 ─────> AMEND
     │    └─ 能，但该行其实装着多个问题 ─> SPLIT
     └─ 不能，是新的 ─────────> CREATE
```

> 顺序不可颠倒：**先判是不是同一问题，再判要不要改事实**。一上来就 `AMEND` 会把两个问题揉进一行。

## 三、会话索引（回答"这条对应表里哪一行"）

每次写入后同步维护一份会话索引，随会话上下文一起可用：

```
{
  "sessionId": "conv-a7f3",
  "nextSeq": 3,
  "issues": [
    { "issueId": "a7f3-001", "seq": 1, "homeownerName": "张三", "materialName": "橱柜",
      "questionType": "MATERIAL_PROGRESS", "status": "OPEN", "msgIds": [18, 24, 25],
      "lastMsgId": 25, "replyVersion": 2 }
  ]
}
```

- 索引是**派生视图**，真值在表里；两者不一致时以表为准并重建索引。
- **每轮开始先重建一次**（`listBySession` 后按 `status=OPEN` 过滤），再处理本轮消息——上下文变长或断裂时靠它接线索，而不是靠"记得"。
- 重建出的 OPEN 快照 = 本轮"及时跟进"的清单：用户追问哪一行都能立刻接上；结项行（`RESOLVED`/`VOID`/`MERGED`）随即移出。
- 新会话首轮：索引为空，全部走 `CREATE`。
- 同一 `sessionId` 跨轮可用；会话终结则索引随之封存，不再更新。

## 四、存储适配（落点待定，语义先定死）

表落在哪（本地文件 / 飞书多维表格 / 业务接口）由部署方决定。**上表的字段与操作语义不变**，只替换适配层。

适配层必须提供四个动作，签名固定：

| 动作 | 入参 | 出参 |
|---|---|---|
| `listBySession` | sessionId | 该会话全部行（供判定同问题/拆分用） |
| `insert` | 完整行 | 落库后的行（含生成的 issueId） |
| `overwrite` | issueId + 完整行 | 覆盖后的行 |
| `findByMsg` | msgId | 包含该消息的行（reply 引用定位用） |

**默认适配：追加式 JSONL。** 每条记录带 `op`（CREATE/APPEND/AMEND/SPLIT/RESOLVE），按 `issueId` 取最后一次为准，天然留痕、可回溯。

落点接飞书或接口时，只改这一节，其余条款照旧。

## 五、硬约束

1. **一行一个问题**：一行里出现两个业主名、两个诉求品类、或两种问题类型，即为落表错误，必须 `SPLIT`。
2. **`msgIds` 只增不减**：`SPLIT` 除外（拆出的各行只保留属于自己那条的消息）。
3. **`firstAskMsgId` 不可变**：拆分后各行都保留原首问编号。
4. **`issueId` 不可变**：`AMEND` 也不换主键，避免回复里引用的编号失效。
5. **不编造**：字段值一律来自消息原文或工具返回；业主姓名不确定就填空串。
6. **先落表，后回复**：任何一条回复都要能在表里找到对应行；表里找不到就先 `CREATE` 再回复。
7. **同一轮多条消息合成一个问题只写一行**：两条消息说的是同一件事，`msgIds` 记两个编号，不写两行。
8. **模式不影响落表**：`foremanName:` 结构化提问（模式 B）与自由消息（模式 A）落表规则完全一致；模式只影响"预期拆几行"，不豁免任何字段与操作语义。

## 六、落表后自检

- 每个识别出的问题都有且只有一行吗（不漏、不重）？
- 本轮所有消息编号都出现在某行的 `msgIds` 里吗（或明确 NOOP）？
- 追问是否正确落到原行（`APPEND`/`AMEND`），而不是新开了一行？
- 被拆的行是否已 `VOID`/`MERGED`，没有被新旧两行同时占用？
- `materialName` 与 `materialCode` 是否同行同表、逐字符一致？
- `replyVersion` 是否在 `AMEND`/`RESOLVE` 时 +1？
