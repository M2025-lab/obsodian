# edar-starlord-下单任务时序倒挂捞取接口-技术方案

> 飞书文档：<链接占位，同步后回填>

## 1、背景[必选]

- 12-22 scm-merchant → starlord 消息积压 5 分 33 秒：测量申请单变更事件 `measure-apply-order`（event_occur_time 17:51:15）17:56:48 才到达，经 workbench 回调 `/material-task/v2/save` 于 17:56:49 创建主材下单任务（`task_dispatch.task_type=4`）；而 scm-ofc 下单事件 `order_info_push_task` 17:52:43 已到达并处理完——`ProjectVssEventHandler.completeOrderTask` 按 projectOrderId+materialCode+supplierCode 匹配任务时**查不到任务，静默空跑、无补偿**，任务永久停在 `process_status=2` 直到超期
- 已知锚点两单：项目 `826110221000004687`（任务 44643416/17，仍卡）；`826102519000004447`（任务 44646379/80，后被 workbench VSS 接单兜底完成，order_no=2395 有值）
- 上周排查靠人工三步 SQL（event_sub 捞事件 → task_dispatch 比对时序 → 算积压），本次把捞取逻辑固化为 **3 个只读后门接口**（核心捞取 / 事件时序明细 / 积压事件列表），替代人工 SQL
- 范围：仅 edar-starlord 本工程；纯只读查询，不改任何业务逻辑

## 2、需求理解[必选]

| # | 需求 | 口径 |
| --- | --- | --- |
| 1 | 倒挂捞取（端点1） | per-(项目,品类) 精确匹配：任务创建时间 `gmt_create` > 最近一次下单事件接收时间 `MAX(oe.ctime)`（项目级 MAX 会漏报）；`startTime` 必填、`endTime` 可空（空=至当前）、窗口跨度 ≤ 31 天；`onlyUnfinished` 默认 true（只捞 order_no 为空=真卡死）；分页 |
| 2 | 事件时序（端点2） | 单项目两条查询（event_sub 事件线 + task_dispatch 下单任务），Java 侧合并输出 `{events, orderTasks}`，**不 merge 成单时间线**；事件线含 event_occur_time(上游发送)/ctime(接收)/delaySeconds(积压) |
| 3 | 积压事件（端点3） | `ctime - event_occur_time >= minDelaySeconds`（默认 60s），`event_occur_time` 为空不参与；三类型事件（4.5 口径）；按差值倒序分页；用于批量巡检积压（非仅下单链路） |
| 4 | 形态 | POST + JSON 后门拉数，挂既有 BackDoorController（工程惯例：Controller 直连 Dao 无 Service 层）；调用方为内网运维/脚本，不新增鉴权；只读、走从库 |

## 3、现状

### 3.1 下单任务生命周期（创建/完成通道）

```
创建：ScmMeasureApplyEventHandler（@EventType bizType=measure-apply-order, serverName=utopia-construction-scm-merchant）
        ──▶ workbench 回调 /material-task/v2/save ──▶ task_dispatch(task_type=4) 落库
完成（唯一入口）：ProjectVssEventHandler（@EventType bizType=order_info_push_task, serverName=scm-ofc）
        ──▶ completeOrderTask 匹配 projectOrderId+materialCode+supplierCode
        ──▶ 查不到任务 → 静默空跑、无补偿（倒挂根因）
不完成：ScmOrderEventHandler（@EventType bizType=oms#order-changed）实测不完成下单任务
兜底（代码核实 2026-12-28）：OMS 子单任意状态变更（下单/接单/发货…）发 oms#order-changed 事件
        ──▶ workbench OmsSubOrderEventHandler.dealPlaceOrderTask ──▶ handleFinishPlaceOrderTask
        把 (项目,品类,供应商) 下未完成未取消的 PLACE_ORDER 履约任务置 FINISHED（executingPartyNo=货单号）
        ──▶ BaseTaskService 每次任务状态变更同步 ──▶ POST /material-task/v2/save（带单号+已完成）
        ──▶ starlord directSaveMaterialTask 匹配任务 ──▶ 下单任务完成 + 补 order_no
        锚点 447 单即被此通道兜底完成（12-24 16:30:20 接单事件触发，order_no=2395）
```

### 3.2 表结构（starlord 库，只读使用）

| 表 | 用到的字段 | 说明 |
| --- | --- | --- |
| `event_sub` | id, event_id, event_occur_time(上游发送), event_group, event_service, event_status, event_context_key, event_type, metadata, payload_data(JSON), lock_version, ctime(接收), mtime | 事件台账；measure-apply-order 的 context_key=项目号，order 事件项目号在 payload |
| `task_dispatch` | id, project_order_id, material_code, material_name, supplier_code, supplier_name, task_type, process_status(2=激活未完成), state(1=有效), order_no, gmt_create | 下单任务；task_type=4 |

- `order_info_push_task` payload 即 `MaterialOrderInfoBO`：projectOrderId(Long), orderNo, supplierId, **category(Map<String,String>，key=materialCode)**, type, orderType 等
- 工程既有 `EventPub` model/resultMap 列名与本表对应（resultMap 声明 event_occur_time 为 VARCHAR 但实际按 datetime 处理，线上 EventPubExtMapper.selectList 在用）；本方案 VO 按 datetime 语义取 Date

### 3.3 事件三类型与口径

**event_type 三段式（字节码核实，2026-12-28）**：`event_sub.event_type` 列值 = `orgName:serverName:bizType` 冒号拼接（`EventTypeUtils.generateEventType`；消费端 `EventDrivenSubscriber.persistAndHandleMessage(contextKey, serverName, bizType, payload)` 用 Apollo 配置 orgName + 消息 serverName/bizType 生成，`DomainEventDispatcher` 按整串精确匹配路由 handler——列里永远是完整三段串，**短名匹配不到任何行**）。orgName 段 = `utopia`（@EventType 注解默认值 + BpmEventListener 硬编码佐证；handler 能正常分发即证明消费端配置一致）。

| event_type（表内存的实际值） | handler | 作用 | 项目号定位 |
| --- | --- | --- | --- |
| `utopia:utopia-construction-scm-merchant:measure-apply-order` | ScmMeasureApplyEventHandler | 创建下单任务（经 workbench 回调） | event_context_key = 项目号 |
| `utopia:scm-order:oms#order-changed` | starlord ScmOrderEventHandler | 订单变更，starlord 侧**不完成**下单任务 | payload JSON 提取 |
| `utopia:scm-order:oms#order-changed`（同一事件，workbench 另有一消费者） | workbench OmsSubOrderEventHandler | **完成 workbench PLACE_ORDER 履约任务**→回写 starlord 补 order_no（3.1 兜底链） | payload JSON 提取 |
| `utopia:scm-ofc:order_info_push_task` | ProjectVssEventHandler | 下单任务**唯一完成通道** | payload JSON 提取 |

> `oms#order-changed` 的 `oms#` 是 bizType 自带前缀（`@EventType(bizType = "oms#order-changed")`），不是列值格式的一部分。
> 兜底链触发事件即 `oms#order-changed`（接单 TAKE_ORDER 等状态变更都会发），**事件本身进 event_sub**；E2 时间线能看到 12-24 16:30:20 接单事件，看不到的是 workbench→starlord 的 HTTP 回调动作。

## 4、详细设计

### 4.1 公共约定与新增类落点

- 包络：`ResultDTO<T>`（com.ke.utopia.common.dto，BackDoorController.java:47），`new ResultDTO<T>().success(data)` / `.fail(msg)`
- 时间格式：入参/出参统一 `yyyy-MM-dd HH:mm:ss` GMT+8（@JsonFormat，仿 MeasureApply.java:44）；入参为 String，Controller 手工校验（必填缺失 / 窗口跨度>31 天 → fail），pageSize 上限 200 超限收敛
- 雪花 id / 21 位项目号出参一律 String（MyBatis 直映 String 属性，防 JS Number.MAX_SAFE_INTEGER 截断）
- 读写分离：`DynamicDataSourceHolder` ThreadLocal **默认 SLAVE**，读查询自动走从库，无需额外注解
- Mapper 接口 `com.ke.utopia.mapper`（@MapperScan 覆盖）+ XML `edar-starlord-dao/src/main/resources/mapper/ext/`（先例 EventPubExtMapper.xml）；Dao 接口 `com.ke.utopia.dao` + impl `com.ke.utopia.dao.impl`（透传 mapper）；自定义查询入参/出参类放 dao 模块 `com.ke.utopia.model`

| 新增 | 模块 | 说明 |
| --- | --- | --- |
| OrderTaskInversionQueryParam / EventTimelineQueryParam / EventDelayQueryParam | dao `com.ke.utopia.model` | 三端点入参（时间 String / 项目号 / 品类 / eventTypes / onlyUnfinished / minDelaySeconds / 分页） |
| OrderTaskInversionVO / EventRowVO / EventTimelineResultVO / EventDelayVO / PageVO\<T\> | dao `com.ke.utopia.model` | 出参；时间 @JsonFormat；PageVO={total, rows} 泛型 |
| OrderTaskInversionExtMapper（@Repository，6 方法 @Param 传参） | dao `com.ke.utopia.mapper` | 仿 EventPubExtMapper |
| OrderTaskInversionExtMapper.xml（6 条手写 SQL） | dao `resources/mapper/ext/` | 见 4.2-4.4 |
| OrderTaskInversionDao + Impl（透传 + 分页组装 + total=0 短路） | dao `com.ke.utopia.dao(.impl)` | 仿 TaskDispatchDao 惯例 |
| Controller 3 端点 | web BackDoorController | `/backdoor/order-task/**`，注入 orderTaskInversionDao |

### 4.2 端点1 倒挂捞取 `POST /backdoor/order-task/inversion/list`

**入参**（body=OrderTaskInversionQueryParam）：

| 字段 | 校验 | 说明 |
| --- | --- | --- |
| startTime | 必填，yyyy-MM-dd HH:mm:ss | 事件接收时间下界 |
| endTime | 可空；与 startTime 跨度 ≤31 天 | 事件接收时间上界（空=至当前） |
| projectOrderId | 可空 | 项目单号过滤 |
| materialCode | 可空 | 品类编码过滤 |
| eventTypes | 可空，默认 `["order_info_push_task"]`；bizType 短名或三段完整串均可（4.5 后缀匹配） | 核心比对事件集 |
| onlyUnfinished | 可空，默认 true | true 只捞 order_no 为空（真卡死）；false 含已兜底完成（归因统计） |
| pageNum / pageSize | 默认 1 / 20，pageSize 上限 200 | 分页 |

**核心 SQL**（mapper/ext/OrderTaskInversionExtMapper.xml `listInversion`，count 同口径）：

```sql
SELECT t.id AS taskDispatchId, t.project_order_id AS projectOrderId,
       t.material_code AS materialCode, t.material_name AS materialName,
       t.supplier_code AS supplierCode, t.supplier_name AS supplierName,
       t.order_no AS taskOrderNo, t.gmt_create AS taskCreateTime,
       inv.last_order_event_ctime AS lastOrderEventCtime,
       TIMESTAMPDIFF(SECOND, inv.last_order_event_ctime, t.gmt_create) AS taskAfterOrderSeconds
FROM (
  SELECT task.id AS tid, MAX(oe.ctime) AS last_order_event_ctime
  FROM task_dispatch task
  JOIN (
    SELECT payload_data, ctime,
           JSON_UNQUOTE(JSON_EXTRACT(payload_data,'$.projectOrderId')) AS project_order_id
    FROM event_sub
    WHERE ( event_type LIKE CONCAT('%:', #{eventTypes 动态 foreach OR}) )   -- ★三段式后缀匹配，短名/完整串均可
      AND ctime >= #{startTime}
      AND ctime < #{endTime}   -- endTime 非空时
      AND JSON_VALID(payload_data)
      AND JSON_EXTRACT(payload_data,'$.projectOrderId') IS NOT NULL
  ) oe ON oe.project_order_id = CAST(task.project_order_id AS CHAR)   -- ★字符串比较，防 BIGINT→DOUBLE 精度丢失
      AND JSON_CONTAINS_PATH(oe.payload_data,'one',CONCAT('$."category"."',task.material_code,'"'))
  WHERE task.task_type = 4 AND task.process_status = 2 AND task.state = 1
    AND (task.order_no IS NULL OR task.order_no = '')   -- onlyUnfinished=true 时
    AND CAST(task.project_order_id AS CHAR) = #{projectOrderId}   -- projectOrderId 非空时
    AND task.material_code = #{materialCode}   -- materialCode 非空时
  GROUP BY task.id
  HAVING MAX(task.gmt_create) > MAX(oe.ctime)   -- ★MAX() 包裹，规避 ONLY_FULL_GROUP_BY
) inv
JOIN task_dispatch t ON t.id = inv.tid
ORDER BY inv.last_order_event_ctime DESC
LIMIT #{offset}, #{limit}
```

- **per-(项目,品类) 匹配**：`oe` 同时按 `project_order_id` 与 payload `category.<materialCode>` 匹配，避免同一项目多品类时「项目级 MAX 倒挂」误判/漏报
- **category 的 key 为品类码（纯数字）**：JSON path 裸段不允许数字开头，必须双引号包裹 `$."category"."029006003"`（本工程 mapper 首次用 JSON_ 函数 + 字符串 JOIN，4.5 精度节注明）

**出参**（`ResultDTO<PageVO<OrderTaskInversionVO>>`，锚点 826110221000004687 期望 2 行）：

```json
{
  "total": 2,
  "rows": [{
    "taskDispatchId": "44643416",
    "projectOrderId": "826110221000004687",
    "materialCode": "...", "materialName": "...",
    "supplierCode": "...", "supplierName": "...",
    "taskOrderNo": null,
    "taskCreateTime": "2026-12-22 17:56:49",
    "lastOrderEventCtime": "2026-12-22 17:52:43",
    "taskAfterOrderSeconds": 246
  }]
}
```

### 4.3 端点2 事件时序 `POST /backdoor/order-task/event-timeline`

**入参**（body=EventTimelineQueryParam）：`projectOrderId` 必填；`startTime` 必填；`endTime` 可空（跨度 ≤31 天）。事件类型固定三类型（3.3），无入参开关。

**两条查询，Java 侧合并输出**（不 merge 成单时间线）：

1. `listProjectEvents`（行=EventRowVO，按 ctime 升序，LIMIT 500）：

```sql
SELECT id, event_type AS eventType, event_context_key AS eventContextKey,
       event_occur_time AS eventOccurTime, ctime,
       TIMESTAMPDIFF(SECOND, event_occur_time, ctime) AS delaySeconds
FROM event_sub
WHERE event_type IN ('utopia:utopia-construction-scm-merchant:measure-apply-order',
                     'utopia:scm-order:oms#order-changed',
                     'utopia:scm-ofc:order_info_push_task')   -- ★三段完整串
  AND ctime >= #{startTime}
  AND ctime < #{endTime}   -- 非空时
  AND ( event_context_key = #{projectOrderId}
        OR (JSON_VALID(payload_data)
            AND JSON_UNQUOTE(JSON_EXTRACT(payload_data,'$.projectOrderId')) = #{projectOrderId}) )
ORDER BY ctime ASC
LIMIT 500
```

2. `listProjectOrderTasks`（行复用 OrderTaskInversionVO，倒挂差值字段为空；CAST AS CHAR 防精度）：

```sql
SELECT t.id AS taskDispatchId, t.project_order_id AS projectOrderId,
       t.material_code AS materialCode, t.material_name AS materialName,
       t.supplier_code AS supplierCode, t.supplier_name AS supplierName,
       t.order_no AS taskOrderNo, t.gmt_create AS taskCreateTime
FROM task_dispatch t
WHERE CAST(t.project_order_id AS CHAR) = #{projectOrderId}
  AND t.task_type = 4 AND t.state = 1
ORDER BY t.id ASC
```

**出参** `ResultDTO<EventTimelineResultVO>`：`{events: [EventRowVO...], orderTasks: [OrderTaskInversionVO...]}`。锚点 826110221000004687 期望：events 含 measure-apply（到达 17:56:48、delaySeconds≈333=5分33秒）与下单事件（17:52:43）；orderTasks 含 44643416/17。

### 4.4 端点3 积压事件 `POST /backdoor/order-task/delayed-events`

**入参**（body=EventDelayQueryParam）：`startTime`/`endTime` 均必填（跨度 ≤31 天）；`minDelaySeconds` 可空默认 60；`eventTypes` 可空默认三类型（3.3）；分页同端点1。

**SQL**（`listDelayedEvents` + count 同口径；按积压秒数倒序）：

```sql
SELECT id, event_type AS eventType, event_context_key AS eventContextKey,
       JSON_UNQUOTE(JSON_EXTRACT(payload_data,'$.projectOrderId')) AS projectOrderId,
       event_occur_time AS eventOccurTime, ctime,
       TIMESTAMPDIFF(SECOND, event_occur_time, ctime) AS delaySeconds
FROM event_sub
WHERE ( event_type LIKE CONCAT('%:', #{eventTypes 动态 foreach OR}) )   -- ★三段式后缀匹配
  AND ctime >= #{startTime} AND ctime < #{endTime}
  AND event_occur_time IS NOT NULL
  AND TIMESTAMPDIFF(SECOND, event_occur_time, ctime) >= #{minDelaySeconds}
ORDER BY delaySeconds DESC
LIMIT #{offset}, #{limit}
```

- 语义：**接收时间比上游发送时间晚** ≥ minDelaySeconds = 消息积压；event_occur_time 为空无法算差值，不参与
- 用途：12-22 类积压的批量巡检（三类型窗口扫描），不限于下单链路

### 4.5 口径与边界

- **核心比对事件集默认只有 `order_info_push_task`**：它是下单任务唯一完成通道；`oms#order-changed`（ScmOrderEventHandler）实测不完成下单任务，仅进端点2/3 的时序展示与积压统计
- **onlyUnfinished=true** 只捞 order_no 为空（真卡死）；**false** 含已兜底完成的（order_no 有值），用于归因统计
- **倒挂判定**：`task.gmt_create > MAX(oe.ctime)`——任务创建晚于最后一次下单事件接收，即事件先到、任务后建，任务错过完成通道
- **精度**：21 位项目号比较两侧一律 `CAST AS CHAR`（BIGINT↔DOUBLE 会丢精度）；JSON path 纯数字品类码段必须双引号包裹；JSON 数字 >2^63 才退化 DOUBLE，项目号/雪花均在 BIGINT 内无损
- **event_type 匹配方式**：列值为 `orgName:serverName:bizType` 三段完整串（3.3 已核实）。SQL 统一用 `event_type LIKE CONCAT('%:', bizType)` 后缀匹配；入参 eventTypes 接受 bizType 短名或完整三段串，Controller 侧 `normalizeEventTypes` 统一截取最后一段（`:` 之后），短名直接透传——orgName/serverName 漂移不影响匹配，且天然兼容上周人工 SQL 的短名习惯。端点2 三类型固定，直接内联三段完整串

## 5、接口改动

| # | 接口路径 | 接口文档 | 改动点 |
| --- | --- | --- | --- |
| 1 | POST `/backdoor/order-task/inversion/list` | 后门拉数：下单任务时序倒挂捞取。body=OrderTaskInversionQueryParam（4.2）；出参 `ResultDTO<PageVO<OrderTaskInversionVO>>` | BackDoorController 新增端点 → OrderTaskInversionDao.pageInversion → ext XML listInversion/countInversion（4.2） |
| 2 | POST `/backdoor/order-task/event-timeline` | 后门拉数：单项目事件时序。body=EventTimelineQueryParam（4.3）；出参 `ResultDTO<EventTimelineResultVO>` | BackDoorController 新增端点 → OrderTaskInversionDao.timeline → ext XML listProjectEvents/listProjectOrderTasks（4.3） |
| 3 | POST `/backdoor/order-task/delayed-events` | 后门拉数：积压事件列表。body=EventDelayQueryParam（4.4）；出参 `ResultDTO<PageVO<EventDelayVO>>` | BackDoorController 新增端点 → OrderTaskInversionDao.pageDelayedEvents → ext XML listDelayedEvents/countDelayedEvents（4.4） |

既有接口零改动；消息/定时任务/业务逻辑零改动。

## 6、上游依赖

无（纯本库只读查询，无新增 jar、无 RPC）。

## 7、表结构改动

无（三接口纯只读，无新表/新列/新索引）。

> 建议（代码外事项，待与 DBA 确认）：`event_sub` 大概率无 (event_type, ctime) 索引，若积压巡检常态化，建议补 `(event_type, ctime)` 组合索引。

## 8、风险评估

- **精度**：21 位项目号两侧 `CAST AS CHAR` 字符串比较（MySQL 隐式转换会把字符串转 DOUBLE 丢精度）；JSON path 纯数字品类码段双引号包裹（裸段数字开头路径非法会静默返回 NULL 导致漏报）。本工程 mapper 首次用 JSON_ 函数 + 字符串 JOIN，已在上线前 SQL 干跑用锚点校验（9）
- **性能**：event_sub 大概率无 (event_type, ctime) 索引 → 窗口扫描。靠 `startTime` 必填 + 窗口跨度 ≤31 天 + 只读从库兜底；端点2 LIMIT 500、端点1/3 分页上限 200。若长期高频巡检，评估补索引（7）
- **MySQL 版本**：JSON_CONTAINS_PATH / JSON_VALID 需 5.7.9+；线上版本不支持时兜底方案 = 事件行按窗口拉回 Java 解析 payload 做 join（代码改造点集中在 mapper，接口契约不变）
- **event_type 存量格式**：列值为 `orgName:serverName:bizType` 三段完整串（3.3 字节码核实，orgName=utopia），SQL 侧已统一后缀匹配（4.5），短名/完整串入参均可；干跑第 0 步 DISTINCT event_type 仅作最终确认
- **后门无鉴权**：与工程既有后门惯例一致，纯只读 + 内网边界约束；无写操作、无敏感字段外泄（payload 原文不出参，只提项目号）

## 9、验证记录

### 编译（已通过）

- dao 模块 + web 模块 `mvn compile`（IDEA bundled maven + Corretto 8，JAVA_HOME 指向 corretto-1.8.0_492）零错误；2026-12-28 修正 event_type 三段式口径（XML 后缀匹配 + Controller normalizeEventTypes + 端点2 完整串内联）后重编译，BackDoorController.class / OrderTaskInversionExtMapper.xml 均 21:1x 新鲜产物，零报错

### SQL 干跑（待执行：DB 平台跑通后再合入/发版）

**第 0 步**：确认 event_type 三段式存量（预期恰为 3.3 表中三条完整串，orgName 段=utopia）：

```sql
SELECT DISTINCT event_type FROM event_sub
WHERE event_type LIKE '%measure-apply-order'
   OR event_type LIKE '%order_info_push_task'
   OR event_type LIKE '%order-changed'
LIMIT 20;
```

**第 1 步**：端点1 核心 SQL 对锚点 `826110221000004687`（onlyUnfinished=true，期望 **2 行**：44643416/17，taskOrderNo 为空）：

```sql
SELECT t.id AS taskDispatchId, t.project_order_id AS projectOrderId,
       t.material_code AS materialCode, t.material_name AS materialName,
       t.supplier_code AS supplierCode, t.supplier_name AS supplierName,
       t.order_no AS taskOrderNo, t.gmt_create AS taskCreateTime,
       inv.last_order_event_ctime AS lastOrderEventCtime,
       TIMESTAMPDIFF(SECOND, inv.last_order_event_ctime, t.gmt_create) AS taskAfterOrderSeconds
FROM (
  SELECT task.id AS tid, MAX(oe.ctime) AS last_order_event_ctime
  FROM task_dispatch task
  JOIN (
    SELECT payload_data, ctime,
           JSON_UNQUOTE(JSON_EXTRACT(payload_data,'$.projectOrderId')) AS project_order_id
    FROM event_sub
    WHERE ( event_type LIKE CONCAT('%:', 'order_info_push_task') )
      AND ctime >= '2026-12-20 00:00:00'
      AND ctime < '2026-12-25 00:00:00'
      AND JSON_VALID(payload_data)
      AND JSON_EXTRACT(payload_data,'$.projectOrderId') IS NOT NULL
  ) oe ON oe.project_order_id = CAST(task.project_order_id AS CHAR)
      AND JSON_CONTAINS_PATH(oe.payload_data,'one',CONCAT('$."category"."',task.material_code,'"'))
  WHERE task.task_type = 4 AND task.process_status = 2 AND task.state = 1
    AND (task.order_no IS NULL OR task.order_no = '')
    AND CAST(task.project_order_id AS CHAR) = '826110221000004687'
  GROUP BY task.id
  HAVING MAX(task.gmt_create) > MAX(oe.ctime)
) inv
JOIN task_dispatch t ON t.id = inv.tid
ORDER BY inv.last_order_event_ctime DESC;
```

**第 2 步**：同 SQL 换锚点 `826102519000004447` 双跑口径：onlyUnfinished=true（删掉 `AND (task.order_no IS NULL ...)` 即 false 版）下期望 **true=0 行 / false=2 行**（taskOrderNo=2395）。

**第 3 步**：端点2 时序对锚点 `826110221000004687`，期望 events 含 measure-apply（ctime 17:56:48、eventOccurTime 17:51:15、delaySeconds≈333=5分33秒）与下单事件（ctime 17:52:43）：

```sql
SELECT id, event_type AS eventType, event_context_key AS eventContextKey,
       event_occur_time AS eventOccurTime, ctime,
       TIMESTAMPDIFF(SECOND, event_occur_time, ctime) AS delaySeconds
FROM event_sub
WHERE event_type IN ('utopia:utopia-construction-scm-merchant:measure-apply-order',
                     'utopia:scm-order:oms#order-changed',
                     'utopia:scm-ofc:order_info_push_task')
  AND ctime >= '2026-12-20 00:00:00' AND ctime < '2026-12-25 00:00:00'
  AND ( event_context_key = '826110221000004687'
        OR (JSON_VALID(payload_data)
            AND JSON_UNQUOTE(JSON_EXTRACT(payload_data,'$.projectOrderId')) = '826110221000004687') )
ORDER BY ctime ASC;
```

### 冒烟（待测试环境部署后）

- curl 三端点：端点1 锚点参数（期望 2 行）；端点2 锚点（期望 delaySeconds≈333）；端点3 12-20~12-25 窗口 minDelaySeconds=60（期望含下单/测量事件积压行）；校验缺失 startTime → fail、窗口 >31 天 → fail、pageSize 300 → 收敛 200

## 10、评审会议纪要

### 参会人员

QA:  
开发:

### Todo List

> 记录评审改进意见。
