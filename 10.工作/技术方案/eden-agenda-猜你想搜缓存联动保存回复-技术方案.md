# eden-agenda-猜你想搜缓存联动保存回复-技术方案

> 飞书文档：TODO（同步后回填链接）

## 1、背景

> ⚠️ TODO（待补）：需求文档 / keones 链接

- 范围：仅 eden-agenda 本工程（service + dao 模块）；Agent 侧、前端页面无协议改动

群聊「猜你想搜」已上线：群消息进来后异步调小师父识别业主/品类/单号，结果缓存进 Redis（key `agenda:roomie:guess-search:<groupId>`，7 天），管理台查询接口只读缓存。会话分析回复链（save-problem / save-reply 落库 skill）也已上线：模型把「问题 + 此刻会怎么回」存档到 issue / answer 表，不推群。本期把两条链路接起来：**回复存档成功时，把该问题与回复按项目单号写进猜你想搜缓存**，管理台打开群即可看到「这单问了什么、回了什么」。

## 2、需求理解

| # | 需求点 | 说明 |
|-|-|-|
| 1 | 缓存内容加两列 | `RoomieGuessSearchVO.Order` 增加「问题」「回复」两个字段，随缓存 JSON 一起存储、随查询接口一起返回 |
| 2 | 按项目单号匹配 | 按 projectOrderId 精确匹配缓存中的 order，命中才写入 |
| 3 | 触发时机 | 在 save-reply 落库成功的同一调用里更新，不新增消息 / 定时任务链路 |

边界：回复没有 projectOrderId、或 issue 没有 groupId → 不更新；该群没有缓存、或单号不在缓存里 → 不存问题和回复，等下次群消息触发预计算；群消息触发重算会整体覆盖缓存、冲掉已写的问题/回复（**已定：接受，不做保留合并**），标记在下一次 save-reply 时重建。

## 3、现状

### 3.1 两条链路

```
【链路 A：猜你想搜预计算（写缓存）】
group_chat 群消息 ──kafka──▶ RoomieMessageListener
  → RoomieEventDispatcher(:76, TYPE_GROUP_CHAT)
  → RoomieGroupChatHandler.handle(:156) 消息落库成功后调
  → RoomieGuessSearchTrigger.onChatMessage(:53) 只认人发文本消息(:81-89)
  → GuessSearchService.onMessage(:130) 按群防抖调度
  → run(:244) 提交小师父 + 轮询结果
  → onFinish(:296) 解析 orders → GuessSearchCacheStore.save(:69) 整体覆盖写 Redis
```

```
【链路 B：会话分析回复链（存档，不推群）】
小师父 Agent 平台 ──HTTP──▶ POST /api/v1/open/roomie/msg-summary/save-problem (:43)
  → MsgAnalyzeReplySaveService.saveProblem(:57) issue 表 INSERT source=1，返回 issueId
  → 模型生成回复后 POST /save-reply (:57)
  → saveReply(:92) 校验 issue → answer 表按 issueId upsert（RoomieMsgAnswerDaoImpl.saveByIssueId:28）
```

### 3.2 缓存结构（现状）

| 项 | 口径 | 位置 |
|-|-|-|
| key | `agenda:roomie:guess-search:<群ID>` | `GuessSearchCacheStore.java:31,84` |
| value | `RoomieGuessSearchVO` 的 JSON，整体覆盖写 | `GuessSearchCacheStore.java:75-76` |
| TTL | `agenda.guess-search.cache-ttl-hours`，默认 168h（7 天），每次写入重算 | `GuessSearchSettings.java:56` |
| 降级 | Redis 读写失败走进程内 LinkedHashMap（重启即丢、多实例不共享） | `GuessSearchCacheStore.java:43-49` |

`Order` 当前 4 个字段：projectOrderId / homeownerName / msgTime / categories（`RoomieGuessSearchVO.java:37-48`）。

### 3.3 支撑设计的关键事实

| 事实 | 位置 |
|-|-|
| saveReply 已 `getById` issue：`detail`（问题全文，WithBLOBs 查询含该列）与 `groupId` 现成 | `MsgAnalyzeReplySaveService.java:97`、`RoomieMsgIssueDaoImpl.java:100` |
| save-reply 入参 projectOrderId 可空 | `MsgAnalyzeReplySaveReplyParam.java:27` |

## 4、详细设计

### 4.1 VO 加两列

`RoomieGuessSearchVO.Order` 新增字段（`RoomieGuessSearchVO.java:37`）：

| 字段 | 类型 | 含义 | 写入方 |
|-|-|-|-|
| question | String | 该单最近一次保存回复对应的问题全文（issue.detail） | save-reply 联动 |
| reply | String | 该单最近一次保存的回复全文（save-reply 的 reply） | save-reply 联动 |

序列化兼容：fastjson 自动带出；线上旧缓存 JSON 无这两字段 → 反序列化为 null，前端按空处理，无需刷缓存。

### 4.2 缓存更新方法：GuessSearchService 新增 addQuestionReply

`GuessSearchService.java` 新增 public 方法（调用方在 roomie.analyzereply 包，跨包调用）：

```java
public void addQuestionReply(String groupId, String projectOrderId, String question, String reply)
```

| 步 | 逻辑 |
|-|-|
| 1 | groupId / projectOrderId 任一为空 → return |
| 2 | `vo = cacheStore.get(groupId)`；为 null（无缓存）→ return，不新建 |
| 3 | 按 projectOrderId（trim 后精确匹配）找到 order → set question / reply → `cacheStore.save(groupId, vo)` 整体覆盖、TTL 重算 |
| 4 | 未命中该单号 → return |

读-改-写复用现有 get / save（`GuessSearchCacheStore.java:56,69`），Redis 失败自动降级进程内缓存，CacheStore 无需新增代码。

### 4.3 save-reply 联动（MsgAnalyzeReplySaveService.saveReply）

注入 `GuessSearchService`（同模块，GuessSearchService 不依赖本类，无循环依赖）。在 `roomieMsgAnswerDao.saveByIssueId(answer)` 成功后（`MsgAnalyzeReplySaveService.java:111` 之后）：

| 字段 | 来源 |
|-|-|
| groupId | `issue.getGroupId()`（saveProblem 落库快照，saveReply 已查 issue） |
| projectOrderId | `param.getProjectOrderId()`（可空） |
| question | `issue.getDetail()` |
| reply | `param.getReply()` |

groupId 与 projectOrderId 都非空 → try-catch 调 `addQuestionReply(...)`；异常只 `log.warn`，不影响落库主流程。

事务边界：缓存更新放最后一个 DB 写（saveByIssueId）之后、方法尾部。其后仅剩缓存调用，事务回滚造成脏缓存的概率极低，不上 afterCommit，保持简单。

### 4.4 重算口径与兜底

- **不做保留合并（已定）**：onFinish 重算（`GuessSearchService.java:296-311`）整体覆盖缓存，question/reply 不保留；标记在下一次 save-reply 时重建。重算后短时间看不到标记属预期
- 同一单号多次 save-reply：后写覆盖先写（question/reply 始终是该单最新一次存档）
- 问题 / 回复全文原样落，不截断；同一单号多 issue 场景只保留最近一次
- 回复无单号、群无缓存、单号不在缓存中：一律跳过——**不新建缓存、不补插 order、问题和回复不存**（已定）

## 5、接口改动

| # | 入口 | 位置 | 改动点 | 估时 |
|-|-|-|-|-|
| 1 | HTTP `POST /api/v1/open/roomie/msg-summary/save-reply` | `MsgAnalyzeReplySaveController.java:57` → `MsgAnalyzeReplySaveService.java:92` | 落库成功后联动 addQuestionReply（4.3） | |
| 2 | HTTP `GET /api/v1/admin/roomie/guess-search` | `RoomieAdminController.java:151` | 无代码改动；返回 orders 新增 question/reply 字段，前端配合展示 | |

## 6、上游依赖

无新增 jar / 接口依赖，无卡上线项。

> ⚠️ TODO（待与 Agent 侧确认，不卡上线）：模型调 save-reply 时 projectOrderId 的填充率——不填则匹配不上，联动落空。

## 7、表结构改动

无

## 8、风险评估

- 读-改-写非原子：同单号多次 save-reply 并发时，存在最后写覆盖丢更新的可能。频率低（每问题一次），失败不影响主流程、下次 save-reply 自愈；如线上观察到丢失再上 Redis Lua 原子更新（本期不做）
- value 增长：每单多两段全文文本，KB 级，7 天过期自动释放，无风险

## 9、Check List

> 评审前自查，评审时复核。

- [ ] Apollo 配置：无新增 / 变更（复用现有 `agenda.guess-search.*`，save-reply 链路不加新开关）
- [ ] SQL 变更：无表结构 / SQL 变更
- [ ] 上线顺序：本工程一次发版，无前置依赖
- [ ] 回滚：代码回滚即可；新字段对旧缓存值兼容（null 展示为空），无数据回滚动作

## 10、评审会议纪要

### 参会人员

QA:
开发:

### Todo List

> 记录评审改进意见。
