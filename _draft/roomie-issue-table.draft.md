---
name: roomie-issue-table
description: 问题表的纯机制说明——一行问题长什么样（字段与类型）、沿用哪种写入操作（新建/追加/修订/拆分/结项）、会话索引怎么维护、存储适配层怎么换。只回答"怎么写表"，不回答"这条消息算几个问题、问题是什么"（那属于 roomie-agent 的总结环节）。
---

# 问题表：写入机制

本文件是**纯机制**：怎么把已经总结好的问题写进表。

- **不判断「有几个问题」**——那是 `roomie-agent` §一 的事
- **不判断「问题是什么」**——同样在 `roomie-agent` §一
- **不决定怎么回**——在 `roomie-agent` §三

进来的东西永远是：**一个已总结好的问题 + 一个动作标签**（`CREATE`/`APPEND`/`AMEND`/`SPLIT`/`RESOLVE`）。本文件只负责把它正确落下去。

## 一、行结构

| 字段 | 类型 | 说明 |
|---|---|---|
| `issueId` | string | 主键，格式 `{sessionId短码}-{序号}`，如 `a7f3-001`。**生成后永不变**，`AMEND` 也不换 |
| `sessionId` | string | 会话 ID，表按它分区 |
| `seq` | int | 会话内自增，从 1 开始，不复用 |
| `homeownerName` | string | 业主姓名；无业主名填空串，禁止编造 |
| `materialName` | string | 品类规范词（由 `roomie-agent` 按编码表归一） |
| `materialCode` | string | 该规范词所在行的编码，原样照抄 |
| `questionType` | string | `MATERIAL_RECTIFY` / `MATERIAL_PROGRESS` / `CLOUD_CANCEL` / `INSTALL_COORD` / `OTHER` |
| `detail` | string | 总结出的那一句话（业主 + 地址 + 供应商 + 品类 + 单据类型 + 已发生事实 + 要推动什么） |
| `status` | string | `OPEN` / `RESOLVED` / `MERGED` / `VOID` |
| `msgIds` | int[] | 该问题覆盖的全部消息编号，**只增不减**（`SPLIT` 除外） |
| `firstAskMsgId` | int | 首问消息编号，**落表后不可变**，拆分后各行保留原值 |
| `lastMsgId` | int | 最新消息编号，每次更新刷新 |
| `replyVersion` | int | 回复版本，从 1 起；`AMEND` / `RESOLVE` 时 +1 |
| `resolved` | bool | 与 `status` 一致 |
| `createdAt` / `updatedAt` | string | ISO 8601 |

**整行覆盖写，不做字段级补丁。** 每次写出完整新行，避免半更新状态。

## 二、五种写入

| 操作 | 什么时候用（由 agent 判定） | 对表的动作 |
|---|---|---|
| `CREATE` | 一个全新问题 | 新增一行，`seq` = 当前最大 +1，`replyVersion=1` |
| `APPEND` | 同一问题的补充/催办，事实没变 | 原行 `msgIds` 追加、`lastMsgId` 刷新、`detail` 补最新进展，**不新增行**、版本不变 |
| `AMEND` | 同一问题事实变了（改约/换供应商/诉求方向变） | 原行整体重写，`replyVersion` +1，`updatedAt` 刷新 |
| `SPLIT` | 原一行里其实装了两件事 | 原行置 `VOID`，按拆出的每个问题各 `CREATE` 一行，`msgIds` 按归属分配 |
| `RESOLVE` | 明确处理完结 | `status=RESOLVED`、`resolved=true`、`replyVersion` +1 |

纯寒暄、无问题 → **NOOP**，不写表。

## 三、会话索引

每次写入后同步维护，随会话上下文可用：

```
{
  "sessionId": "conv-a7f3",
  "nextSeq": 3,
  "issues": [
    { "issueId": "a7f3-001", "seq": 1, "homeownerName": "王宸", "materialName": "橱柜",
      "questionType": "MATERIAL_PROGRESS", "status": "OPEN", "msgIds": [18, 24, 25],
      "lastMsgId": 25, "replyVersion": 2 }
  ]
}
```

- 索引是**派生视图**，真值在表里；不一致时以表为准并重建
- **每轮开始先重建一次**（`listBySession` 后按 `status=OPEN` 过滤），再处理本轮消息——这是"及时跟进"的底稿
- 新会话首轮索引为空，全部 `CREATE`

## 四、存储适配

落点待定（本地文件 / 飞书多维表格 / 业务接口），**语义不变，只换适配层**。适配器固定四个动作：

| 动作 | 入参 | 出参 |
|---|---|---|
| `listBySession` | sessionId | 该会话全部行 |
| `insert` | 完整行 | 落库后的行 |
| `overwrite` | issueId + 完整行 | 覆盖后的行 |
| `findByMsg` | msgId | 含该消息的行（回复定位用） |

**默认实现：追加式 JSONL。** 每条记录带 `op`，按 `issueId` 取最后一次为准，天然留痕可回溯。

## 五、硬约束

1. **一行一个问题**：一行里出现两个业主名 / 两个诉求品类 / 两种问题类型 = 落表错误，必须 `SPLIT`
2. **`msgIds` 只增不减**（`SPLIT` 除外）
3. **`firstAskMsgId` 不可变**
4. **`issueId` 不可变**
5. **不编造**：字段值一律来自消息原文或工具返回
6. **先落表后回复**：任何回复都要能在表里找到对应行；找不到就先 `CREATE`
7. **同一轮多条消息合成一个问题只写一行**（`msgIds` 记多个编号）
8. **模式不影响落表**：`foremanName` 结构化提问与自由消息，落表规则完全一致

## 六、落表后自检

- 每个问题都有且只有一行（不漏、不重）？
- 本轮所有消息编号都进了某行 `msgIds`（或明确 NOOP）？
- 追问落到原行（`APPEND`/`AMEND`），没新开行？
- 被拆的行已 `VOID`，新旧两行没有同时占用？
- `materialName` 与 `materialCode` 同行同表？
- `replyVersion` 在 `AMEND`/`RESOLVE` 时 +1 了？

---

## 附：去哪找另外两块

- **这条消息算几个问题、问题是什么** → `roomie-agent.md` §一 总结问题
- **品类怎么归到 materialName / materialCode** → `roomie-agent.md` 附录 B 品类编码表（全量 94 行）
- **回复怎么写** → `roomie-agent.md` §三
