# eden-agenda-回复对账查询前移服务-技术方案

> 飞书文档：（占位，同步飞书时填）
> 日期：2026-12-28
> 关联：[[00.需求/roomie/对账功能/群消息回复对账.md]]（SQL 源头与口径说明）、[[15.工作/技术方案/eden-agenda-日报项目经理私聊推送-技术方案]]（roomie 子包与端点先例）

## 1、背景

- 现状：云助理采纳率对账（§三明细 + §四指标）目前跑在**数仓 adhoc 平台**（Hive 系，三张 `ods_plat_agenda_roomie_*_da` 分区表），口径沉淀在 [[00.需求/roomie/对账功能/群消息回复对账.md]]。每次出数要手动改 `pt` 分区值、群 ID、品类过滤、时间窗，再人工导出对 Excel。
- 痛点：①adhoc 平台不支持 `WITH RECURSIVE`、建不了函数，复杂配对只能一层层 CTE 硬写；②分区/口径每次手改容易漂（文档里 `pt` 就有 `20261221000000`/`20261224000000` 两个版本）；③非工程同学（产品/项目经理）没法自助查。
- 目标：把这套对账**前移到 eden-agenda 服务**，做成在线查询接口——口径一次固化，参数化日期/群/品类，明细与指标随时可查。
- 数据源切换：数仓 `_da` 分区表 → agenda 业务库同名三表（`roomie_msg_issue` / `roomie_msg_answer` / `roomie_group_message`，测试库已确认同构）。


## 2、需求理解

| # | 需求点 | 口径 |
|-|-|-|
| 1 | 对账语义 | 「同一问题：云助理实际回复（机器人+人工）vs AI 推荐回复（reply_detail 存档）」，即 §三/§四口径，**不是** §一/§二的 reply_detail↔机器人消息口径 |
| 2 | 明细 | 一行一问题：问题信息 + AI 推荐回复 + 锚定的云助理实际回复 + 回复时间（`self_flag=1` 时取提问消息自身的回答段） |
| 3 | 指标 | 问题数 / 有机器人回复的问题数 / 采纳问题数 / 采纳率%（采纳 = 云助理实际回复 vs AI 推荐回复的逐字相似度 ≥ 0.5） |
| 4 | 默认过滤 | `type=2`（主材进度确认）+ 三类主材 `material_code IN ('029006010','029006013','029006005')`，与 SQL 原口径一致；群/品类/类型/起始时间做成参数，**有默认值** |
| 5 | 参数化 | 日期范围（替代 `pt` 分区）、群 ID 列表（默认两群）、品类列表、问题类型——不传走默认，对齐现查现得 |
| 6 | 触发方式 | 手动 GET 端点（联调自助）+ 每日定时（调度平台 `@LianjiaSchedule`），定时跑全量、结果存 Redis（24h 过期）、指标推企微、明细由前端页面从 Redis 读取渲染（见 §8） |
| 7 | 数据量级 | 实测两群 10 天 ≈ 3281 条群消息 / 129 条 answer / 23 条 issue——**内存计算完全可行**，无需担心规模 |


## 3、现状

### 3.1 三张表 DAO 已就位（缺的只是查询方法）

| 表 | DAO / Mapper | 现有能力 | 缺口 |
|-|-|-|-|
| `roomie_msg_issue` | `RoomieMsgIssueDao`（Example 式） | 按群/分页/按 messageId 查 | 无「多群 + type + 品类 + 时间」组合查询——Example 类有全部 criteria（`andGroupIdIn`/`andTypeEqualTo`/`andMaterialCodeIn`/`andIssueTimeGreaterThanOrEqualTo`），加一个方法即可 |
| `roomie_msg_answer` | `RoomieMsgAnswerDao` | `listByIssueIds` 批量查 | 无缺口，直接用 |
| `roomie_group_message` | `RoomieGroupMessageDao` + `RoomieAdminMapper`（手写 SQL） | `selectLatestByGroupId`；管理页 `selectMessages`（游标分页） | 缺「按群列表 + 时间窗 + sender_type IN (1,100) 一次性捞全量」的查询 |

### 3.2 相似度计算先例

- `AiYunzhuliCompare.java`（vault 工具，[[00.需求/roomie/群消息汇总/ai-vs-yunzhuli-compare]]）已有 **2-gram 重叠打分**先例，但 §三/§四用的是**字符级 Levenshtein 相似度**（`1 - lev/max(len)`），工程内没有现成实现 → 需新增一个工具类（Hive `levenshtein()` 等价）。
- MySQL 侧：`levenshtein()` 非内置（MySQL 8 无原生函数），**不能下推到 SQL**——这是本方案「相似度必须 Java 算」的根本原因之一。

### 3.3 既有端点风格（照抄形态）

- 管理端：`RoomieAdminController` `/api/v1/admin/roomie/*`（GET + `ResultDTO`，`RoomieAdminService` 接口 + impl）。
- 对账属运营自助 → 挂 admin 路由族（内部鉴权与现网关口径一致），不进 open 族（open 是给上游系统调的）。


## 4、方案设计

### 4.1 总览（SQL 六层 CTE → Java 六步流水线，逐层对应）

```text
GET /api/v1/admin/roomie/reply-compare
  → RoomieReconcileService#compareReplies(param)
      ① issue      捞问题行（mapper：多群+type+品类+时间窗，替代 CTE-issue + dedup）
      ② dedup      Java 分组去重：homeowner_name+material_code → 取 issue_time 最新（并列取 id 大）
      ③ q         提问锚定：同群+同发送人+±10min → 时间差最小、文本最似（内存计算）
      ④ cand+best 回复锚定：提问后 24h、sender_type IN (1,100)、TEXT → score 强锚/中锚 → 取最高分最早
      ⑤ base+scored  拼装：self_flag 判定 + 云助理实际回复（yz_reply/yz_time）
      ⑥ sim+汇总   逐字 Levenshtein 相似度（Java 实现）→ 明细行 + 采纳率指标
```

**核心决策：SQL 不搬、只捞数据。** Hive 特有语法（`levenshtein()`、`regexp_replace(s,'\\s','')`、`split(s,'-{6}')`、窗口函数 ROW_NUMBER OVER）在 MySQL/MyBatis 里要么没有要么方言不同——锚定配对逻辑（§三的核心价值）整体下沉 Java 内存计算；mapper 只做三件事：按条件捞 issue、按 issueIds 捞 answer、按群+时间窗捞群消息。


### 4.2 数据捞取（mapper 层，三条 SQL）

全部走 `RoomieAdminMapper` 追加（手写 SQL 风格已存在，动态 `<if>`/`<foreach>` 照抄 `selectMessages`），或新建 `RoomieReconcileMapper`——**建议追加到 `RoomieAdminMapper`**（同域、省一个文件；方法名前缀 `reconcile` 区分）。

```sql
-- ① 问题行（CTE-issue 的 WHERE，去重在 Java 做）
-- listReconcileIssues(q): groupIds, type, materialCodes, issueTimeFrom
SELECT id, group_id, group_name, sender_id, sender_name, homeowner_name,
       material_code, `type`, detail, issue_time
FROM roomie_msg_issue
WHERE group_id IN (...) AND `type` = #{q.type}
  AND material_code IN (...) AND issue_time >= #{q.issueTimeFrom}
ORDER BY issue_time DESC, id DESC

-- ② 回复存档（answer 表，现成 DAO 就够，不走新 SQL）
roomieMsgAnswerDao.listByIssueIds(ids)

-- ③ 群消息（CTE-q 的 join 条件 + CTE-cand 的回复候选，一次捞全量、Java 里各取所需）
-- listReconcileMessages(q): groupIds, msgTimeFrom(= issueTimeFrom - 24h), msgTimeTo(= now)
SELECT id, group_id, sender_id, sender_name, sender_type, msg_time,
       media_type, text_content
FROM roomie_group_message
WHERE group_id IN (...)
  AND msg_time >= #{q.msgTimeFrom} AND msg_time <= #{q.msgTimeTo}
  AND media_type = 'TEXT'
  AND text_content IS NOT NULL AND text_content != ''
ORDER BY msg_time ASC, id ASC
```

要点：
- **群消息不按 sender 过滤**——`q` 锚定要「同发送人」（sender 任意），`cand` 要「sender_type IN (1,100)」，一次捞回来 Java 里分流，避免两次扫表。
- 时间下界取 `issueTimeFrom - 24h`（回复锚定窗口是「提问后 24h」，提问最早已到 `issueTimeFrom`，回复最晚可能到 `issueTimeFrom+24h`，上界取 `now`）。
- `sender_type` 落库是 tinyint→Byte，`(1,100)` 两个值 Java 侧过滤即可，SQL 不加条件（省一个分支）。


### 4.3 Java 锚定配对流水线（`RoomieReconcileService`）

新子包 `service/roomie/reconcile/`，一个服务类拆六个私有方法，逐层对应 CTE：

**② dedup（对应 CTE-dedup）**
`Map<homeownerName|materialCode, Issue>`——分组键 `homeowner_name + '|' + material_code`，组内取 `issue_time` 最新（并列取 `id` 大）。LinkedHashMap 保序。

**③ q 提问锚定（对应 CTE-q）**

```text
对每个去重后 issue i：
  候选 = 群消息中 group_id=i.group_id && sender_id=i.sender_id
        && |msg_time - issue_time| <= 10min && text 非空
  打分 = ① abs(msg_time - issue_time) 升序；② 相似度降序
        （相似度 = levenshteinSim(去空白(text), 去空白(detail))）
  取 top1（并列自然被时间差先决）
```

注意：Hive 版 join 等值条件是 `g.sender_id = it.sender_id`（**提问人本人发的消息**），不是云助理——别看串。找不到候选 → `q_msg_id = null`（后续层全空，问题行照进明细，标记「未锚定到提问」）。

**④ cand+best 回复锚定（对应 CTE-cand/best）**

```text
对每个锚到 q 的 issue：
  候选 = 群消息中 group_id=q.group_id && sender_type ∈ {1,100}
        && q_time < msg_time <= q_time + 24h && media_type=TEXT && text 非空
  score：强锚=2（有「------」引用段 且 (引用段与提问原文相似度>=0.4 或 引用段含业主名)）
         中锚=1（全文含业主名）；否则 0
  取 top1（score 降序、msg_time 升序）
```

**⑤ base+scored（对应 CTE-base/scored）**

`self_flag` 判定（提问消息本身即云助理回复的影子链误识别边界）：
- `q_sender_type ∈ {1,100}` 且 q_text 有 `------` 分段、回答段去标点后长度 ≥ 4、且不在过程话术黑名单（收到/稍等/好的/好嘞/收到稍等/再联系/多谢）。
- `yz_reply = self_flag ? 回答段 : (r_ans ?? r_text)`，`yz_time` 同理。

**⑥ sim+汇总（对应 CTE-sim/§四 SELECT）**

- `similarity = levenshteinSim(去空白(yz_reply), 去空白(ai_reply))`，空串/空指针按 0。
- 指标：`问题数`（=去重后 issue 行数）、`有机器人回复的问题数`（self_flag=0 且 r_msg_id≠null）、`采纳问题数`（前者且 similarity≥0.5）、`采纳率% = 采纳/有回复 * 100`（分母 0 → null 不除）。

**Levenshtein 工具**：新增 `TextSimilarityUtil`（静态两个方法）：

```java
/** 去空白：对齐 Hive regexp_replace(s, '\\s', '') —— 中文字符串按 char 计，正则 \s 同义 */
public static String stripWhitespace(String s)
/** 1 - lev(a,b)/max(len(a),len(b))，空参按 0.0 */
public static double levenshteinSim(String a, String b)
```

两指针 DP 实现（O(n·m)，实测文本几百字内毫秒级），单字符 `------` 分段用 `indexOf("------")` 手工切两段（等价 Hive `split(s,'-{6}')`，注意 Java split 正则转义坑——`String.split("------")` 会按正则解释 `-{6}` 语义不同，**用 indexOf 切**）。


### 4.4 Hive→Java 口径映射（关键坑对照表）

| # | Hive 写法 | Java/MySQL 等价 | 坑 |
|-|-|-|-|
| 1 | `pt='${bizDatePt}'` 分区过滤 | **无**（业务库非分区表，用 `issue_time >=` 时间参数替代） | 分区漂移问题自然消失；日期参数化 `issueTimeFrom`（默认 `2026-12-17`） |
| 2 | `levenshtein(a,b)` 平台内置 | **无**，Java DP 实现 | MySQL 8 无此函数，别想下推 SQL |
| 3 | `regexp_replace(s,'\\s','')` | `s.replaceAll("\\s","")` | Java 正则同义，直接换 |
| 4 | `split(s,'-{6}')[0/1]` | `indexOf("------")` 手工切 | `String.split("------")` 的参数是**正则**，`-{6}` 字面量和语义不一致；手工 indexOf 切 [引用段, 回答段] |
| 5 | `ROW_NUMBER() OVER (PARTITION BY ... ORDER BY ...)` | 内存 `Comparator` + 取 top1 | MySQL 5.7 无窗口函数；分组键 `homeowner_name+material_code` |
| 6 | `unix_timestamp()/from_unixtime()` 窗口算术 | `Date.getTime()` 毫秒差 | 窗口 ±10min → ±600_000L；24h → 86_400_000L |
| 7 | `greatest(length(a),length(b))` | `Math.max(a.length(),b.length())` | Hive length 对 string 按字符计，Java String.length() 同（BMP 内一致，emoji 边缘差异可忽略） |
| 8 | `instr(s, name) > 0` | `s.contains(name)` | 业主名空串需先判 `!isEmpty()` 再 contains，否则恒真 |
| 9 | ODS 表 `source` 列 schema 漂移 | 业务库有 `source` 列 | **业务库版可加可不加**：对账口径原本就未过滤 source，保持不过滤（全量看）；要排除影子链自产行再加 `source != 1`（默认不加，参数留口） |
| 10 | similarity 语义 | `0.0~1.0` double | 阈值 0.5、强锚 0.4 均为**含等于**（>=） |

> §4.4 是实施时的逐行 checklist，编码严格照映射表搬，不再回看 Hive SQL。


### 4.5 参数设计（`RoomieReconcileQueryParam`，GET query 绑定）

| 参数 | 类型 | 默认值 | 说明 |
|-|-|-|-|
| `groupIds` | `List<String>` | `['10955614809219144','10774717501081223']` | 逗号分隔传参；两群是现口径 |
| `type` | `Integer` | `2` | 问题类型（对齐 `MsgIssueTypeEnum`） |
| `materialCodes` | `List<String>` | `['029006010','029006013','029006005']` | 逗号分隔；三类主材现口径 |
| `issueTimeFrom` | `Date`(yyyy-MM-dd) | `2026-12-17` | 替代原 `issue_time >= '2026-12-17'`；也替代 `pt` |
| `detail` | `boolean` | `true` | false 只返回指标（§四），true 返回明细+指标（§三+§四一次出） |

默认值**不进 Apollo**（对账口径可能随评测代际变，写死在参数类常量里 + 每次可覆盖；比配置中心少一层「谁改了默认值」的漂移）。


### 4.6 输出 VO

`RoomieReplyCompareVO`（一次返回，明细+指标同体）：

```text
RoomieReplyCompareVO
├─ stats: ReplyCompareStatsVO          -- §四四个指标
│    issueCount / repliedIssueCount / adoptedIssueCount / adoptRatePercent
└─ rows: List<ReplyCompareRowVO>        -- §三明细（detail=false 时为空）
     issueId, issueTime, groupId, groupName, senderName, homeownerName,
     materialCode, detail(问题原文), aiReply(AI推荐回复),
     yzReply(云助理实际回复), yzReplyTime, yzReplySenderName,
     selfFlag, anchorScore, similarity, adopted(boolean)
```

字段命名对齐 SQL 明细列（问题ID/问题生成时间/群名称/提问人/问题/AI推荐回复/云助理回复/回复时间），中文列名转驼峰；`similarity`/`anchorScore` 是 SQL 没有的调试字段，联调期看配对质量用，保留不删。


## 5、工程改动清单

全部在 **eden-agenda**，共 6 处（新增 5 文件 + 追加 1 文件）：

| # | 层 | 文件 | 动作 |
|-|-|-|-|
| 1 | dao | `dao/RoomieAdminMapper.java` + `mapper/RoomieAdminMapper.xml` | **追加** `listReconcileIssues` / `listReconcileMessages` 两条查询 |
| 2 | dto | `dto/roomie/RoomieReconcileQueryParam.java` | 新增（GET 绑定 + 默认值常量） |
| 3 | dto | `dto/roomie/RoomieReplyCompareVO.java`（内嵌 Stats/Row） | 新增 |
| 4 | util | `service/roomie/reconcile/TextSimilarityUtil.java` | 新增（stripWhitespace + levenshteinSim） |
| 5 | service | `service/roomie/reconcile/RoomieReconcileService.java` + `impl/RoomieReconcileServiceImpl.java` | 新增（六步流水线） |
| 6 | web | `web/RoomieAdminController.java` | **追加** `GET /reply-compare` 端点（调 RoomieReconcileService） |

不动的：三张表 DAO 接口（Issue 走 mapper 追加、Answer 用现成 `listByIssueIds`、GroupMessage 走 mapper 追加）、`RoomieAdminService` 接口（对账是独立服务类，不往 admin 接口里塞——admin 是管理页 CRUD 域，对账是分析域，分开）；表结构零变更；生产链路零改动（纯只读查询）。

> 实现时第 1/5/6 行有微调：mapper 最终为 `selectReconcileIssues` / `selectReconcileQCandidates` / `selectReconcileReplyCandidates` 三条（issue 表 LEFT JOIN answer 直接带出 aiReply + projectOrderId，SQL 承担通用关系运算），与 §4.2 一致；定时任务与前端明细页（Redis 缓存）等后续追加见 §8。


## 6、测试与验收

### 6.1 单测（`RoomieReconcileServiceTest`）

流水线纯内存逻辑（②~⑥ 不碰库，① 的 mapper 结果 mock 进来），重点用例：

| # | 用例 | 断言 |
|-|-|-|
| 1 | dedup 并列取 id 大者 | 同 homeowner+material 两条 issue_time 相同 → 取 id 大 |
| 2 | q 锚定时间差优先 | ±10min 内两条候选，时间差小的赢，哪怕文本更似 |
| 3 | q 锚定越界 | 10min01s 的更似消息不进候选 |
| 4 | 强锚 vs 中锚 | score=2（引用段相似 0.4+）压过 score=1（仅含业主名） |
| 5 | self_flag 过程话术 | 回答段=「收到」→ self_flag=0，正常走 r_ans 链路 |
| 6 | split 六杠 | `引用------回答` indexOf 切分：多杠/无杠/杠在段中 |
| 7 | levenshtein 边界 | 空串 vs 空串 / 空串 vs 非空 / 相同串=1.0 |
| 8 | 采纳率分母 0 | 有回复=0 → adoptRate=null 不抛除零 |

### 6.2 联调验收（对数，最重要一步）

**基准**：2026-12-25 实测导出（issue 23 / answer 129 / group_message 3281，口径两群 type=2 三品类 2026-12-17 起）。

1. 测试库跑接口（默认参数）→ 明细 23 行与 §三导出**逐行对**（问题ID/云助理回复/回复时间三列全等）。
2. 指标四元组与 §四手跑结果对齐（允许 ±0 行差异——同一份库内数据应该完全一致；对不上=口径搬错，回查 4.4 映射表）。
3. detail=false 只出指标、rows 空。
4. 改参数（单群/换品类/换日期）跑通，行数随过滤变化。

### 6.3 性能预期

3281 条消息 × 23 问题全内存配对 < 100ms；mapper 三条 SQL 均走 `idx_groupid_time`/主键——单次请求秒级返回，无需缓存。


## 7、风险与边界

| # | 风险 | 评估与对策 |
|-|-|-|
| 1 | **口径漂移**：adhoc 版后续改了 SQL，服务版没跟上 | 口径以本方案 §4.3/§4.4 为准；对账文档 [[00.需求/roomie/对账功能/群消息回复对账.md]] 是 SQL 侧唯一源，改动需同步两处（在文档头部加「服务版口径分支」说明） |
| 2 | **业务库 vs 数仓数据不一致**：`_da` 表 T+1 同步，业务库实时 | 对账窗口取「历史日期」天然一致；当天数据业务库有、数仓无——验收基准取 12-25 前的存量即可 |
| 3 | `source` 列过滤：业务库有、ODS 没有（schema 漂移实锤） | 不过滤（与原 SQL 口径一致）；后续要排除影子链自产 issue 加参数 `excludeShadow=true`（本期不做） |
| 4 | 性能兜底：数据量暴涨（群越接越多） | 量级监控：单次群消息捞取 > 5 万条打 warn 日志；真到量级再谈分群并行/SQL 下推——现在不做（YAGNI） |
| 5 | admin 路由权限 | 挂 `/api/v1/admin/roomie/*` 与管理页同族，网关鉴权口径复用，无新增暴露面 |


## 8、每日定时分析（全量对账 + Redis 缓存 + 前端明细页）

> 需求多次调整后的最终形态：每日定时跑**全量**对账（不限定日期，不限结束），结果 JSON 存 Redis
> （24h 过期），指标推企微；明细页是**前端静态页面**（随 web 包发布，`static/admin/reconcile.html`），
> 打开时调接口从 Redis 读最近一次结果渲染，服务端**不再生成/上传任何静态文件**。
> 曾评估的静态文件发布方案（对象存储 S3 / 服务器本地磁盘）均因多实例部署（负载均衡无法保证命中
> 执行实例的文件、模板 classpath 加载不可靠）逐一回滚，最终定 Redis + 前端页面。

### 8.1 触发方式
- 链家调度平台 `@LianjiaSchedule` + `@Assignment(key="roomie_reconcile_daily")`（对齐 starlord `RecheckLedgerDailyReportSchedule` 风格），cron 在平台配置（推荐每天 02:00），代码不硬编码
- 手动补跑：`POST /api/v1/admin/roomie/reply-compare/daily-run`

### 8.2 防重
- 调度平台保证每天只执行一次（平台任务固定单实例）；手动 daily-run 重复触发无害——Redis 同 key 覆盖，last-write-wins

### 8.3 结果输出
1. 日志：INFO 输出四元组指标（问题数/有回复数/采纳数/采纳率%）
2. **Redis 缓存**：结果 JSON 写 `roomie:reconcile:latest`，TTL 24h（前端明细页数据源）
3. 推企微：指标 + `[📄 查看明细](http://i.agenda.ke.com/admin/reconcile.html)`（`roomie.reconcile.daily-push-robot-key` 留空则不推送、`roomie.reconcile.page-base-url` 留空则不带链接）；Redis 写失败只打 error 日志、推送照常

### 8.4 工程改动清单
| # | 层 | 文件 | 动作 |
|-|-|-|-|
| 1 | web | `schedule/RoomieReconcileSchedule.java` | 新增：调度平台入口，转调 `runDaily()` |
| 2 | service | `roomie/reconcile/RoomieReconcileServiceImpl.java` | 新增：`runDaily()`（全量+写 Redis+企微推送）、`getLatestResult()`（读 Redis 反序列化） |
| 3 | web | `web/RoomieAdminController.java` | 新增：`/reply-compare/daily-run`（手动补跑）、`/reconcile-latest`（明细页数据接口） |
| 4 | web | `resources/static/admin/reconcile.html` | 新增：明细页（fetch `/api/v1/admin/roomie/reconcile-latest` 渲染，纯前端无模板注入） |
| + | Apollo | `roomie.reconcile.daily-push-robot-key`（默认空不推送）、`roomie.reconcile.page-base-url`（明细页域名，默认空） |

