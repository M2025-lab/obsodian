---
source: tech-design
date: 2026-12-28
system: scm-workbench
type: 技术方案 / 考核时间联动重算
---

# scm-workbench-送达失败重启激活时间重算与考核联动-技术方案

## 1、背景

供应商送货被驳回（OMS `TRANSIT_FAILED`）后重启通知送货任务，现状存在两个问题：

1. **激活时间不重算**：重启走 `updateStatus` 但 context 未设 operationTime → activeTime 保留驳回前的旧值，与真实重启时刻脱节。
2. **考核时间不联动**：激活时间变了，但「通知送货及时」等以激活时间为数据源的考核项不重算，考核口径与任务实际进度分裂。

需求拍板（方向 B）：重启时**激活时间重算为重启时刻并同步 starlord**，且**考核时间跟随激活时间重算**。

<!-- 已验证结论 2026-12-28，代码实查见 §3 -->

## 2、需求理解

| 口径点 | 决定 | 影响 |
|---|---|---|
| 激活时间口径 | **重算为重启时刻**（事件操作时间优先，无则当前时刻） | Kafka 重放幂等：同一条 TRANSIT_FAILED 重放，activeTime 稳定取事件内 operateTime |
| 考核时间联动 | **方向 B：跟随激活时间重算**（复用排程模式事件驱动 DAG 计算） | 不在 starlord 侧手改，不绕过 workbench 计算引擎 |
| 同步 starlord | **复用现成链路**（doSyncMaterialTask → directSaveMaterialTask） | starlord 零改动 |
| 语义定位 | **同一任务复活**，非 restartCount 换代 | 驳回重启 ≠ 「新节点隔离历史」，与 `TwoZeroPlaceOrderTaskBizService` 重激活先例同语义 |

## 3、现状（已验证）

实查代码（2026-12-28），三条关键链路结论：

| # | 结论 | 位置 |
|---|---|---|
| 1 | `transitFailed()` 重启任务时 context 未设 operationTime → `BaseTaskService.updateStatus` L79-86 走自赋值分支，**activeTime 保留原值**；考核时间也不动 | scm-workbench `OmsSubOrderEventHandler.java:408-424` |
| 2 | **直接赋值不触发任何考核重算**：starlord `directSaveMaterialTask` 更新分支零重算调用；必发的 `material-task-dispatch-change` 消息被 workbench `MaterialTaskStateChangeHandler` 的用工任务门槛挡死（ENTER=5 不在 `DISPATCH_NODE_TASK_TYPES`） | starlord `TaskDispatchV2ServiceImpl.java:548-608`；workbench `MaterialTaskStateChangeHandler.java:145-148` |
| 3 | 排程模式考核重算的真实触发器是**事件驱动的 DAG 计算**，其「通知送货激活时间」事件的数据源就是 `fulfillment_task.active_time` | workbench `evalScheduleOrderService.calculateScheduleIndicatorByEvents`；`FulfillmentTimeExtractor.java:64-65` |

考核时间重算后**自动流回 starlord**（无需手动同步）：

```
dealOrderNode → updateFulfillmentTask → fulfillmentTaskWriteService.updateTask
→ BaseTaskService.updateStatus → doSyncMaterialTask（estimatedTime=assessmentTime）
→ starlord diff 出 estimatedTime 变化 → 发 material-task-dispatch-time-change（VSS/SDM 联动）
```

## 4、设计决策

| 决策点 | 选项 | 结论 |
|---|---|---|
| 激活时间重算实现 | A 手写 update activeTime / B 走 `operationTime` 现成机制 | **B**：`BaseTaskService.java:79-81` operationTime 非空 → activeTime=operationTime，一行 context 赋值即可，不绕过任务状态机 |
| 考核重算触发方式 | A starlord 侧手改 / B 等 state-change 消息 / C 显式调 DAG 事件计算 | **C**：B 路径被用工任务门槛挡死（ENTER=5 不在 DISPATCH_NODE_TASK_TYPES），A 违背「考核计算收敛在 workbench」；C 复用 `OfcFulfillmentEventHandler.doExecute` 的既有分支模式 |
| 重算时机 | A updateTask 之前 / B 之后 | **B**：DAG 计算从 DB 读 `fulfillment_task.active_time`（`FulfillmentTimeExtractor` ← `buildScheduleTimeDataContext` L860-867 全量查库），**先写后算**才能拿到新激活时间 |
| 同步 starlord | A 手动推 / B 复用 doSyncMaterialTask | **B**：考核重算链路自动把新 estimatedTime 推 starlord 并发 time-change，零额外代码 |
| restartCount 换代 | 用 / 不用 | **不用**：那是「新节点隔离历史」语义；驳回重启是同一任务复活，语义不符（先例 `TwoZeroPlaceOrderTaskBizService.updatePlaceOrderTaskStatus` 同任务重激活） |
| 执行方式 | 同步 / 异步 | **异步**（`indicatorCalcExecutor.execute`）：DAG 计算重（全量查库+多节点 dfs），不能挡 MQ 消费线程；`OfcFulfillmentEventHandler` 已有同款先例 |

## 5、详细设计

### 5.1 改动 1：重算激活时间 — `transitFailed()` 加一行

`scm-workbench-service/.../mq/listener/handler/OmsSubOrderEventHandler.java:416-421`

```java
TaskOperationContext context = new TaskOperationContext();
context.setTargetStatusEnum(FulfillmentTaskStatusEnum.ACTIVATED);
context.setOperationTime(payloadData.getOperateTime() != null ? payloadData.getOperateTime() : new Date());  // 新增
```

- 生效机制：`BaseTaskService.java:79-81` operationTime 非空 → activeTime=operationTime。
- 时间源优先取事件里的操作时间（Kafka 重放幂等），无则 `new Date()`。
- 落库后经 `doSyncMaterialTask` 把新 activeTime 作为 startTime 传 starlord（`SyncMaterialTaskService.java:146`）。
- 副作用确认过：同链传的 endTime/submitTime=1970 占位值（现状即如此，非新问题）；starlord 侧无重算、无 time-change 消息（estimatedTime 未变）。

### 5.2 改动 2：重启后显式触发考核重算

同方法内，`updateTask` 之后异步执行：

```java
fulfillmentTaskWriteService.updateTask(fulfillmentTaskExample, context);   // 先落 activeTime（现有代码）
// 新增：异步触发考核重算（复用 OfcFulfillmentEventHandler.doExecute 的分支模式）
indicatorCalcExecutor.execute(() -> triggerAssessmentRecalc(payloadData));
```

`triggerAssessmentRecalc` 复用现有服务（模仿 `OfcFulfillmentEventHandler.doExecute`，`OfcFulfillmentEventHandler.java:720-760`）：

```java
boolean isInSchedule = edarStarlordRpc.queryProjectInScheduleSwitch(projectOrderId);
Integer actionType = DispatchReceiveActionTypeEnum.OMS_NOTIFY_READY_TO_ENTER.getCode(); // 3030 通知可以送货
if (isInSchedule || indicatorScheduleDAGService.isScheduleProject(projectOrderId)) {
    FigureScheduleParam p = indicatorScheduleDAGService.transEventNodeByOrder(orderNo, null, null, actionType);
    if (p != null) {
        evalScheduleOrderService.calculateScheduleIndicatorByEvents(p.getProjectOrderId(), p.getStartNodes(), p.getExtNodes(), isInSchedule);
    }
} else {
    FigureParam p = indicatorDAGService.transEventNodeByOrder(orderNo, null, null, actionType);
    if (p != null) {
        evalOrderService.calculateIndicatorByEvents(p.getProjectOrderNo(), p.getStartNodes(), p.getExtNodes());
    }
}
```

- **必须在 updateTask 之后**：DAG 计算从 DB 读 `fulfillment_task.active_time`，先写后算才能拿到新激活时间。
- **actionType 用 3030**：`getBaseEventsByActionType`（`IndicatorScheduleDAGService.java:739-742`）对 3030 会同时带上「上门时间」事件——这正是通知送货激活的既有事件映射。⚠️ 实施时查 `indicator_base_event` 表确认该品类下「通知送货激活时间」（taskInfo+timeType=4）事件确实挂在 3030 下，品类配置不同则调整。
- 重算链路自动完成：assessmentTime 更新（`EvalScheduleOrderService.dealOrderNode → updateFulfillmentTask`，只更新值变化的任务）→ 第二次 doSyncMaterialTask 把新 estimatedTime 推 starlord → starlord 发 time-change → VSS/SDM。

### 5.3 不改的东西

- `BaseTaskService.updateStatus` / `SyncMaterialTaskService` / starlord 全部零改动。
- 不走 restartCount 换代机制（语义不符，见 §4）。
- 欧索/返补特殊链路：transitFailed 目前无欧索特殊处理，保持不变。

## 6、改动清单

| # | 系统 | 文件 | 改动 |
|---|---|---|---|
| 1 | scm-workbench | `OmsSubOrderEventHandler.transitFailed()` | context 设 operationTime（事件操作时间优先，无则 new Date()）——重算 activeTime |
| 2 | scm-workbench | `OmsSubOrderEventHandler` | updateTask 之后 `indicatorCalcExecutor.execute(() -> triggerAssessmentRecalc(payloadData))`，新增私有方法（排程/非排程两分支，actionType=3030）+ 注入所需服务与 executor |

仅此一个文件一个入口；`BaseTaskService` / `SyncMaterialTaskService` / starlord 零改动。

## 7、发版顺序与兼容

1. 单系统（scm-workbench）改动，单次发版；无 DDL、无 Apollo 新增、无跨系统依赖。
2. 兼容性：旧事件（无 operateTime）→ `new Date()` 兜底；非排程品类走 `indicatorDAGService` 旧链路分支不变。
3. 回滚：回退 scm-workbench 版本即可，无数据残留（activeTime 已写为重启时刻属业务正确值，无需回填）。


## 8、风险评估

| # | 风险 | 等级 | 说明 |
|---|---|---|---|
| 1 | starlord 收到两次 `directSaveMaterialTask`：第一次新 startTime+旧 estimatedTime（改动 1 触发），第二次新 startTime+新 estimatedTime（改动 2 触发） | 🟡 中 | 第二次 diff 出 estimatedTime 变化才发 time-change。可接受；省一次需跳过改动 1 的同步，不值得加分支 |
| 2 | DAG 下游连带重算：以通知送货事件为起点的 dfs 连带重算送达及时/签收及时等下游考核 | 🟡 中 | 大概率正是期望（下游考核本就基于通知送货时间），但需跟产品确认「只重算通知送考核」还是「连带下游」 |
| 3 | 考核规则不依赖激活时间的品类：重算结果不变 | 🟢 低 | `updateFulfillmentTask` 值过滤（`EvalOrderService.java:1024-1027`）跳过更新，无副作用 |
| 4 | 非排程模式的 starlord 同步 | 🟢 低 | `IndicatorChangedEvent`（kafka indicator_changed）只对「送达及时」发布（`EvalOrderService.java:453`），通知送货及时不经过它，靠 doSyncMaterialTask 直推——链路成立 |
| 5 | 3030 事件映射品类差异 | 🟡 中 | 实施前查 `indicator_base_event` 确认（§9 待确认 1） |

## 9、待确认问题

1. **3030 事件映射**：查 `indicator_base_event` 表确认该品类下「通知送货激活时间」（taskInfo+timeType=4）事件确实挂在 3030 下；品类配置不同需调整 actionType。
2. **executor 注入**：确认 `indicatorCalcExecutor` 在 `OmsSubOrderEventHandler` 可注入（`OfcFulfillmentEventHandler` 已有同款）。
3. **DAG 下游连带重算口径**（风险 2）：产品确认「只重算通知送考核」还是「连带送达/签收及时」。

## 10、Check List

- [ ] 查 `indicator_base_event` 确认 3030 → 通知送货激活时间事件映射
- [ ] 确认 `indicatorCalcExecutor` 在 `OmsSubOrderEventHandler` 可注入
- [ ] 代码改动：改动 1（operationTime）+ 改动 2（triggerAssessmentRecalc）
- [ ] 本地/单测：构造 `TRANSIT_FAILED` payload（含/不含 operateTime），断言 activeTime=重启时刻、考核重算被触发（mock eval 服务）
- [ ] 测试环境端到端（排程项目 + 已通知送货的订单，发 oms#order-changed TRANSIT_FAILED 事件）：
    - [ ] `fulfillment_task`：status=ACTIVATED、active_time=重启时刻、finish_time=1970 占位、assessment_time=重算值
    - [ ] `indicator_order` baseEvalResult/cusEvalResult 里「通知送货及时」expectCompTime 重算
    - [ ] starlord `task_dispatch_node`（ENTER/NOTIFY_CAN_START）：start_time=新激活时间、estimated_time=新考核时间
    - [ ] fast 日志：`doScheduleEval`、两次 `taskDispatchV2Feign.directSaveMaterialTask`、`material-task-dispatch-time-change` 消息
    - [ ] 确认 `MaterialTaskStateChangeHandler` 未触发用工重算（日志无「基于用工任务激活消息开始计算」）
- [ ] 跟产品确认 DAG 下游连带重算口径（风险 2）
- [ ] 完成后追加工作日志（`80.日报周报/工作日志.md`）
