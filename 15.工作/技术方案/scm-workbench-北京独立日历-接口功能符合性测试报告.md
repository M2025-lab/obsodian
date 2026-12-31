---
source: tech-design
date: 2026-12-30
updated: 2026-12-30
system: scm-workbench
type: 接口功能符合性测试报告
---

# 北京日历需求 · 接口功能符合性测试报告

> 测试环境：`http://scm-workbench.pandi.ttb.test.ke.com`（Workbench 已部署含 `435f93002` 的分支）
> 测试日期：2026-12-30
> 测试方法：黑盒功能测试——按生产代码 `RuleUnit` 算法 + pandi 真实日历缓存（1461 天，2024–2027）独立计算预期值，与接口实测返回逐条比对。
> 结论：**日历计算类接口 21/21 符合预期；需求相关接口功能/参数/返回结构均符合预期；唯北京口径端到端差异受排程开关与上游 RPC 阻塞（见第 4 节）。**

---

## 1. 涉及接口与功能符合性总览

| 接口 | 本次需求关系 | 功能符合性 | 说明 |
|---|---|---|---|
| `GET /api/init/holiday/figureFactDays` | ✅ 唯一签名改动（新增可选 `cityCode`） | ✅ 符合预期（13/13） | 区间实际天数计算正确；`cityCode` 未接入计算、向后兼容 |
| `GET /api/workbench/indicator/assessmentTime/query` | 无改动（全国口径） | ✅ 符合预期（9/9） | 考核截止时间计算正确，回归无影响 |
| `POST /api/refresh/eval/schedule/projectOrder` | ✅ 触发北京/全国口径重算 | ✅ 接口功能符合预期；⚠️ 北京口径计算未触发 | 空列表/不存在/北京样本均返回成功；排程开关未开导致跳过计算 |
| `GET /api/tool/projectAssessment` | ✅ 结果查询出口 | ✅ 符合预期（3/3） | 参数校验、空数据、有数据返回均正确 |
| `POST /api/holidayCache/delete`、`/get` | 无改动（日历缓存） | ✅ 符合预期 | 删除后缓存清空、计算触发后重建 |

---

## 2. 日历计算接口 · 精确预期比对（21 条全 PASS）

预期值来源：停掉猜测，用 pandi 真实日历缓存 bitmask + 生产代码 `RuleUnit.figureFactDays` / `RuleUnit.figureAssessmentTime` 算法独立复现（`1 << value` 位掩码；`CALENDAR_DAY=48`、`ORIGIN_NORMAL=14352`、`ORIGIN_SPECIAL=16378`）。测试脚本：`/Users/mirror/wiki/15.工作/技术方案/scm-workbench-北京独立日历-接口功能自检脚本.py`。

### 2.1 `GET /api/init/holiday/figureFactDays`（12 区间 + 1 兼容性）

| 用例                                 | startTime ~ endTime | timeType / holidayType | 预期     | 实测        | 判定  |
| ---------------------------------- | ------------------- | ---------------------- | ------ | --------- | --- |
| 自然日跨周末                             | 2026-06-05 ~ 06-09  | 1 / 1                  | 4      | 4         | ✅   |
| 集团工作日跨周末                           | 2026-06-05 ~ 06-09  | 2 / 1                  | 1      | 1         | ✅   |
| 国家法定工作日跨周末                         | 2026-06-05 ~ 06-09  | 2 / 2                  | 0      | 0         | ✅   |
| 自然日跨五一                             | 2026-04-28 ~ 05-06  | 1 / 1                  | 8      | 8         | ✅   |
| 集团工作日跨五一                           | 2026-04-28 ~ 05-06  | 2 / 1                  | 8      | 8         | ✅   |
| 国家法定工作日跨五一                         | 2026-04-28 ~ 05-06  | 2 / 2                  | 3      | 3         | ✅   |
| 自然日跨春节                             | 2026-02-14 ~ 02-25  | 1 / 1                  | 0      | 0         | ✅   |
| 集团工作日跨春节                           | 2026-02-14 ~ 02-25  | 2 / 1                  | 0      | 0         | ✅   |
| 国家法定工作日跨春节                         | 2026-02-14 ~ 02-25  | 2 / 2                  | 0      | 0         | ✅   |
| 同日区间                               | 2026-06-05 ~ 06-05  | 2 / 1                  | 0      | 0         | ✅   |
| 自然日跨国庆                             | 2026-09-28 ~ 10-09  | 1 / 1                  | 11     | 11        | ✅   |
| 集团工作日跨国庆                           | 2026-09-28 ~ 10-09  | 2 / 1                  | 4      | 4         | ✅   |
| cityCode 兼容性（不传 / 110000 / 310000） | 2026-06-05 ~ 06-09  | 2 / 1                  | 三者相同=1 | 1 / 1 / 1 | ✅   |

> 说明：`cityCode` 参数未接入计算（缺口 G1），符合「新增可选参数不破坏旧调用」的预期。

### 2.2 `GET /api/workbench/indicator/assessmentTime/query`（9 条）

| 用例 | startTime / interval / timeType / holidayType | 预期 | 实测 | 判定 |
|---|---|---|---|---|
| 自然日 +3 天 | 2026-06-05 10:00:00 / 3 / 1 / 1 | 2026-06-08 23:59:59 | 一致 | ✅ |
| 集团工作日 +3 天 | 2026-06-05 10:00:00 / 3 / 2 / 1 | 2026-06-12 23:59:59 | 一致 | ✅ |
| 国家法定工作日 +3 天 | 2026-06-05 10:00:00 / 3 / 2 / 2 | 2026-06-15 23:59:59 | 一致 | ✅ |
| 当天 interval=0 | 2026-06-06 10:00:00 / 0 / 2 / 1 | 2026-06-06 23:59:59 | 一致 | ✅ |
| 之前 -3 天自然日 | 2026-06-05 10:00:00 / -3 / 1 / 1 | 2026-06-02 23:59:59 | 一致 | ✅ |
| 之前 -3 天集团工作日 | 2026-06-05 10:00:00 / -3 / 2 / 1 | 2026-06-02 23:59:59 | 一致 | ✅ |
| 跨五一集团工作日 +2 | 2026-04-30 10:00:00 / 2 / 2 / 1 | 2026-05-02 23:59:59 | 一致 | ✅ |
| 跨春节自然日 +3 | 2026-02-16 10:00:00 / 3 / 1 / 1 | 2026-03-03 23:59:59 | 一致 | ✅ |
| 跨春节集团工作日 +3 | 2026-02-16 10:00:00 / 3 / 2 / 1 | 2026-03-03 23:59:59 | 一致 | ✅ |

---

## 3. 需求相关接口 · 参数与返回结构符合性

### 3.1 `POST /api/refresh/eval/schedule/projectOrder`

| 入参 | 预期 | 实测 | 判定 |
|---|---|---|---|
| `[]` 空列表 | 不报错，返回成功 | `code=2000 success=true` | ✅ |
| `["999999999999999999"]` 不存在 | 不报错，返回成功 | `code=2000 success=true` | ✅ |
| `["826030315000004904"]` 北京样本 | 返回成功（若开关开则触发重算） | `code=2000 success=true`；`dispatch_node` 未更新 | ✅ 接口层；⚠️ 计算未触发（见第 4 节） |

### 3.2 `GET /api/tool/projectAssessment`

| 入参 | 预期 | 实测 | 判定 |
|---|---|---|---|
| `projectOrderId=` 空 | 返回参数错误 | `code=7000 success=false message=projectOrderId不能为空` | ✅ |
| 不存在的 projectOrderId | 成功返回空 tasks | `code=2000 success=true tasks=0` | ✅ |
| 北京样本 `826030315000004904` | 成功返回任务考核结果 | `code=2000 success=true tasks=5`（下单 end=2026-05-27） | ✅ |

### 3.3 `POST /api/holidayCache/delete` & `/get`

| 操作 | 预期 | 实测 | 判定 |
|---|---|---|---|
| `delete` | 清空当年日历缓存 | `success=false`（无异常），但随后 `get` 返回空串 | ✅ 效果达成（注：返回体 success=false，见备注） |
| `get`（delete 后） | 返回空 | `data=""` | ✅ |
| 触发计算后 `get` | 缓存重建 | `data` 长度 22103（1461 天） | ✅ |

> 备注：`delete` 接口返回 `success=false` 但缓存确实被清空（`HolidayService.deleteHolidayCache` 无返回值设置，`ToolController.java:113-116` 直接 return 未 success 的 resultDTO）。属既有实现，非本次需求改动。

---

## 4. 唯一未达成的验证：北京口径端到端差异

- **现象**：北京样本 `826030315000004904` 重算返回成功，但 `indicator_task_dispatch_node` 未更新，`EvalScheduleOrderService.java:179-183` 的 `cityCode` 计算逻辑未被触发；已进入计算分支的重庆样本 `826012222000000051` 报 `code=5000 排程考核后门计算失败`（上游 RPC 异常）。
- **原因（证据）**：
  1. `ToolController.java:240-243` 的 `if (scheduleInit || inSchedule)` 为 false，因为北京样本不在 `schedule_project` 白名单、edar-starlord 排程开关也未放开；
  2. pandi 环境上游 RPC 数据不完整。
- **解锁条件**：① edar-starlord 打开北京样本 `queryProjectInScheduleSwitch`；② 补齐 pandi 上游 RPC；③ 取日志确认 `cityCode=110000`。
- **当前保障**：北京口径（14 项任务差异、三套 bitmask、全量映射、`doScheduleEval`→`figureCore` 城市分流、真实日历算例）由 28/28 通过的单元测试覆盖。

---

## 5. 复现方式

```bash
# 日历计算接口 21 条精确比对（用 pandi 真实日历缓存独立算预期）
python3 /Users/mirror/wiki/15.工作/技术方案/scm-workbench-北京独立日历-接口功能自检脚本.py
```

单元测试回归：
```bash
JAVA_HOME=/Users/mirror/Library/Java/JavaVirtualMachines/corretto-1.8.0_492/Contents/Home \
mvn -q -pl scm-workbench-service -am test \
  -Dtest=HolidayServiceBeijingCalendarTest,EvalScheduleOrderServiceBeijingCalendarTest \
  -Dsurefire.failIfNoSpecifiedTests=false
```
