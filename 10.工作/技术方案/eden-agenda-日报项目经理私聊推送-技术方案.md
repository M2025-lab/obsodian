# eden-agenda-日报项目经理私聊推送-技术方案

> 飞书文档：（占位，同步飞书时填）
> 日期：2026-12-14
> 关联：[[20.知识沉淀/📚 agenda接入Leonis私聊推送手册]]（open/push 接入链路）、[[10.工作/技术方案/eden-agenda-Excel推送链路迁移-技术方案]]（plan 路径同源）

## 1、背景

- 现状：plan 路径已有「大区 → 群图片推送」（`DailyPushPlanPushServiceImpl#pushDailyReportImageOnce`：analyze → 逐大区渲图 → roomie 推群）。
- 新需求：把**同一份 analyze 结果按项目单号分类**，经 Leonis 私聊推送给**对应的项目经理**，告诉 TA「哪个单是什么状态」——项目经理每天盯的正是四板块内容（明日送货 / 在库未送 / 返补预计到工地 / 正单预计入库）。
- 工程范围：**仅 eden-agenda**。小师父侧零代码（复用已配置任务 `task-e5e8e9afb1c2470f`，模板为 `${content}` 透传）；`analyze` 本体零改动，新增一条与群推送平行的个人推送路径。

## 2、需求理解

| # | 需求点 | 口径 |
|-|-|-|
| 1 | 数据源 | 复用 `DailyPushPlanAnalyzeService#analyze()` 输出（四板块行、已过跟单范围过滤、人员已补齐），**analyze 不改一行** |
| 2 | 分类键 | 按 `row.projectId`（项目单号）分组 |
| 3 | 收件人 | 项目的**项目经理 = 行内 foremanId**（鲁班口径；analyze 第五步 enrich 已按项目批查订单 API 补齐，本路径直接取行内值、不再二次调接口） |
| 4 | 消息粒度 | **一个项目经理一条消息**，名下多个项目按项目分段（已确认） |
| 5 | 正文形态 | 模板 `task-e5e8e9afb1c2470f` 为 `${content}` 透传 → `context={"content": 全文}`，标题行也由 agenda 拼进 content（已确认） |
| 6 | 单行内容 | 板块 + 状态 + 品类 + 日期（+ 供应商/业主），一行一个货单（已确认） |
| 7 | 触发方式 | 手动端点 `POST /push-personal`（联调期）；定时接入后续再议 |
| 8 | 失败语义 | analyze 失败直接抛（没数据不推空壳）；**PM 解析失败 / 推送失败 log 跳过不阻断**，逐人结果返回明细（对齐推群路径语义） |

## 3、现状

### 3.1 数据形态（复用，不新建）

- `analyze()` 返回 `Map<regionCode, DailyPushReportVO>`；每 VO 持四板块 `List<DailyPushRowVO>`。
- `DailyPushRowVO` 已带分类与展示所需全部字段：`projectId` / `sectionCode`（板块）/ `typeDesc`（正单=订单状态）/ `progressSuffix`（正单进度后缀）/ `supplierName` / `materialName` / `customerName` / `planDate` 等。

### 3.2 既有先例（新路径照抄形态，不发明）

| 能力 | 现成代码 | 复用方式 |
|-|-|-|
| 大区 → 群推送编排 | `DailyPushPlanPushServiceImpl#pushDailyReportImageOnce` | 新服务同款「analyze → 分桶 → 逐目标推」编排 |
| 项目经理身份 | 行内 `DailyPushRowVO.foremanId`（analyze 第五步 enrich 已批查订单 API 补齐） | 直接取行内值 = 项目经理 ucid，**无新增接口调用** |
| Leonis 私聊推送 | `ConstructionAgentManager#pushLeonisPersonal(context, ucid)` | 直接调用；仅需补 spaceId 写死（现传 null） |

### 3.3 现状缺口（本方案要补的三处）

1. `pushLeonisPersonal` 的 `spaceId` 现传 `null`——需写死 `sp_a75647a165a88b9f`（taskCode/sourceKey/sourceType/targetType 已写死，不动）。
2. plan 路径无「按项目 → 项目经理」的个人推送服务。
3. Controller 无个人推送触发端点。

## 4、方案设计

### 4.1 总览（新路径，与群推送平行）

```text
POST /api/v1/open/plan-push/push-personal
  → DailyPushPlanPersonalPushService#pushProjectManagerOnce()
      ① analyze()（复用，零改动）
      ② 四板块行打平 → 按 projectId 分组（LinkedHashMap 保序）
      ③ 项目行内取 foremanId（enrich 已补齐）→ 项目经理 ucid
      ④ 按 foremanId 合并：一个 PM 名下多个项目 → 一条消息按项目分段
      ⑤ 逐 PM 拼 content 全文 → pushLeonisPersonal(context, ucid)，fire-and-forget
      ⑥ 返回逐 PM 结果明细（ucid + content 回显 + jobId）
```

### 4.2 分组与解析细节

- 打平：`regionReports.values()` 里四板块行全部收集（项目行已在 analyze 内过跟单范围过滤，无需再判）。
- 分组：`LinkedHashMap<String projectId, List<DailyPushRowVO>>`，保序便于核对。
- PM 解析：**直接取行内 `row.foremanId`**（analyze 第五步 enrich 已批查订单 API 补齐，取项目行首个非空值——同项目同工长，天然一致），**不新增任何接口调用**。
  - 行内无 `foremanId` 的项目（enrich 未命中）：**跳过并计数**（该 PM 收不到，日志留单号清单，联调核对用）。
- 合并：`LinkedHashMap<String foremanId, List<Map.Entry<projectId, rows>>>` 保序。

### 4.3 正文格式（content 全文，agenda 拼）

```text
📋【主材进度日报·项目推送】2026-12-14
▍项目 123456（张三）
· 明日送货｜金牌 橱柜｜张三｜12-15
· 在库未送｜欧派 衣柜｜李四｜12-10
▍项目 456789（王五）
· 正单预计入库｜备货中｜志邦 定制柜｜王五｜12-20
```

- 行格式：`· {板块}｜{状态}｜{供应商}{品类}｜{业主}｜{planDate}`
- 板块映射：`sectionCode` → 明日送货 / 在库未送 / 正单预计入库 / 返补预计到工地（复用 `DailyPushRegionBuckets` 的四个 SECTION 常量判归属，中文名放新服务内映射）。
- 状态列：正单板块取 `progressSuffix`（备货中等，空则退 `typeDesc`）；其余板块 `typeDesc` 语义不同（在库未送=订单类型、返补=品类），**联调看真实数据后再定是否输出**——先用正单口径，避免重复列。
- 日期：`yyyy-MM-dd`（`planDate`，板块核心日期，与群日报同义）。
- 空值显示 `-`（对齐 `DailyPushTextRenderer.safe`）。

### 4.4 改动清单（全部纯新增 + 一行改）

| # | 文件 | 改动 |
|-|-|-|
| 1 | `ConstructionAgentManager` | `pushLeonisPersonal` 内 `spaceId` 由 `null` 改为常量 `"sp_a75647a165a88b9f"`；taskCode/sourceKey/sourceType/targetType 已写死不动 |
| 2 | 新增 `DailyPushPlanPersonalPushService` 接口 + `impl/DailyPushPlanPersonalPushServiceImpl` | `pushProjectManagerOnce()`：§4.1 六步编排；注入 `DailyPushPlanAnalyzeService` + `ConstructionAgentManager` |
| 3 | 新增 `dto/dailypush/DailyPushPersonalPushResult` VO | `managerUcid` / `content`（回显核对）/ `jobId` |
| 4 | `DailyPushPlanController` | 新增 `POST /push-personal` 端点，返回 `ResultDTO<List<DailyPushPersonalPushResult>>` |
| 5 | `analyze` 及既有推群路径 | **零改动** |

### 4.5 关键决策与依据

- **项目经理 = foremanId**：鲁班 VO `ProjectListLubanVO`「项目经理姓名/ucId」字段即 `foremanName`/`foremanId`；`DeliveryProcessChangeHandler` 同口径（foreman=项目经理、butlerManager=工程经理）。plan 路径行内 `foremanId` 已由 analyze 第五步 enrich 补齐，直接取用，无需新增 feign 也无需二次批查。
- **复用 analyze**：项目行已过跟单范围过滤、人员已补齐，与群日报口径一致；个人推送与群推送天然同源。
- **`${content}` 透传**：模板已确认只含 `${content}`，标题行也由 agenda 拼进 content，换文案不动小师父配置。

## 5、风险与边界

| # | 风险/边界 | 应对 |
|-|-|-|
| 1 | 团装项目项目经理 = `bulkForeman`，本期取 `foremanId`，团装单可能为空 → 被跳过 | 日志留单号计数；联调看占比，多再补 bulk_foreman 分支 |
| 2 | 单个 PM 名下货单多时 content 长 | 本期不截断；联调看实际长度，长了再加截断+「详见群日报」兜底 |
| 3 | 未绑定 Leonis 私聊的 PM：小师父侧静默 SKIP（手册 §6.1），jobId 正常返回 | 不算 agenda 推送失败；核对时轮询 `queryPushJob` 看 details |
| 4 | 手动端点重复调用 = 重复推 | 联调期可接受；上定时任务时再补幂等闸（对齐推群路径纪律） |
| 5 | foremanId 依赖 enrich 批查结果：enrich 失败/未命中时行内为空 → 对应项目整体跳过（计数） | 与「没名单不推」同一保守语义，宁可漏发不可乱发；enrich 失败有日志可查 |

## 6、联调验证

| # | 检查项 | 通过标准 |
|-|-|-|
| 1 | 端点调用 | `POST /push-personal` 返回逐 PM 明细（ucid + content 回显 + jobId），无 500 |
| 2 | 轮询 jobId | `queryPushJob` status=SUCCESS，details[0].sentContent 与返回的 content 一致 |
| 3 | 实收 | 目标 PM 企微 Leonis 私聊收到消息；无绑定 PM 静默跳过（不算失败） |
| 4 | 与 analyze 对照 | 某项目在 `/analyze` 里的四板块行 = 私聊消息中该项目分段的行数 |
| 5 | 多项目合并 | 名下两个项目的 PM 收到一条消息、两个分段 |
| 6 | foremanId 空 | 日志出现跳过计数与单号清单，不抛异常 |
