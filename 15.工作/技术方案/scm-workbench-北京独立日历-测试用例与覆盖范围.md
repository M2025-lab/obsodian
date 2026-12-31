---
source: tech-design
date: 2026-12-30
updated: 2026-12-30
system: scm-workbench
type: 测试用例与覆盖范围
---

# 北京日历需求 · 测试用例与覆盖范围

> 用途：部署到测试环境后，按本文执行验证。
> 对应分支：`feature-20261229-beijingCalendar`（HEAD `435f93002`「改为取项目的gbcode」，基线 `master` = `b8f66400e`）
> 文档版本：v1.2 · 2026-12-30（含测试环境实测结果）
> 测试环境实测 host：`http://scm-workbench.pandi.ttb.test.ke.com`

---

## 0. 执行前参数（已实测回填，2026-12-30）

测试环境已部署可用，以下为本次实测确认值：

| 参数 | 获取方式 | 填写值 |
|---|---|---|
| `<HOST>` 测试环境域名 | 实际部署域名 | `http://scm-workbench.pandi.ttb.test.ke.com` |
| `<BJ_PROJECT_ORDER_ID>` 北京样本项目 ID | 测试库 `qvyv='北京'` + `branch_code='V201601528'` + `super_order.gb_code=110000`（唯一），且有排程考核记录 | `826030315000004904`（备用：`826052514000004100`、`826052715000003707`、`826061214000004023`） |
| `<NON_BJ_PROJECT_ORDER_ID>` 非北京对照项目 ID | 测试库 `qvyv=重庆`、`branch_code='V201800236'`、有真实排程考核记录 | `826012222000000051`（备用：`826122516000002623`） |
| `<GBCODE_MISSING_PROJECT_ORDER_ID>` 缺失 gbCode 样本（可选） | 测试库 `super_order.gb_code` 为空且有排程考核记录 | 未坐实（`super_order` 同项目多订单 `gb_code` 混杂，以触发时日志 `未获取到项目gbCode` warn 为准） |
| 日历数据源是否就绪 | `POST /api/holidayCache/get` 返回非空 JSON（`yyyy-MM-dd` → bitmask） | ✅ 已就绪：1461 天（2024–2027，2026 全年 365 天） |

> 口径说明：北京/全国口径**由项目自身的 `OrderHouseDetailDto.gbCode` 决定**（`110000` → 北京，其它或 `null` → 全国），不再依赖 Apollo 分公司名单配置。因此测试环境做「北京 vs 全国」对比时，需使用两个不同的样本项目，而不是改配置开关。

> 说明：本文中的「预期结果」分两类——**代码级**（已由单元测试实测通过，见第 3 节）与**测试环境级**（需按第 4 节步骤在测试环境实测后填写「实际结果」）。

---

## 1. 需求改动范围（代码证据）

`git diff --stat master...HEAD` 共 3 个生产文件（含最新提交 `435f93002` 将分公司名单改为项目 gbCode）：

| 文件 | 改动 | 行号锚点 |
|---|---|---|
| `scm-workbench-service/.../service/HolidayService.java` | 城市码常量 `NATIONAL_CITY_CODE=0` / `BEIJING_CITY_CODE=110000`；北京三套 bitmask 与 `beijingIndicatorHolidayMap`（12 八合一 + 24 排程全量映射）；`resolveCityCode(Integer gbCode)`（`null`→0，其余原样返回）、`isBeijing(Integer)`（仅 `110000` 为北京） | `HolidayService.java:23-25, 41, 88-106, 108-196, 198-204` |
| `scm-workbench-service/.../service/EvalScheduleOrderService.java` | `doScheduleEval` 入口调用 `resolveGbCode` 取项目 `houseDetail.gbCode` → `holidayService.resolveCityCode(gbCode)`，`null` 时打 warn 并按全国口径；`cityCode` 透传 `dealOrderNode`/`dealDispatchNode`→`figureNode`→`figureCore`；`figureCore` 按城市选 `beijingIndicatorHolidayMap`/`indicatorHolidayMap`，北京缺项回退全国 | `EvalScheduleOrderService.java:179-183, 221-231, 328, 392, 399-401, 459-470` |
| `scm-workbench-start/.../controller/ToolController.java` | `GET /api/init/holiday/figureFactDays` 新增可选参数 `cityCode`（**但方法体未使用，见第 5 节缺口 G1**） | `ToolController.java:127-148` |

配套单元测试（位于 `scm-workbench-service/src/test/java/.../service/`）：
- `HolidayServiceBeijingCalendarTest.java`（15 个用例）
- `EvalScheduleOrderServiceBeijingCalendarTest.java`（13 个用例）

---

## 2. 覆盖范围总览

### 2.1 分层覆盖

| 层次 | 覆盖对象 | 手段 | 状态 |
|---|---|---|---|
| L1 单元测试 | `HolidayService` gbCode→城市码解析、`isBeijing`、bitmask 定义、全量映射、`RuleUnit` 真实日期计算 | JUnit4 + `ReflectionTestUtils`，15 个用例 | ✅ 已执行通过 |
| L2 调用链单元测试 | `EvalScheduleOrderService.resolveGbCode` 空值链路、`doScheduleEval` 入口接线、`figureCore` 城市分流 | 反射调用 private 方法 + 构造真实规则/轨迹/日历，13 个用例 | ✅ 已执行通过 |
| L3 测试环境接口验证 | 缓存刷新、北京/全国项目排程考核端到端结果、全国口径回归 | HTTP 后门接口 + 考核结果查询 | ⏳ 待部署后执行（第 4 节） |

### 2.2 维度覆盖矩阵

| 维度 | 覆盖点 | L1/L2 | L3 |
|---|---|---|---|
| 项目 gbCode 分流 | `110000`→北京；其它城市码原样返回；`null`→全国口径 0；`isBeijing` 仅认 `110000`（非 `11000`/`1100000`） | ✅ | ⏳ |
| gbCode 取值链路 | `baseDataContext.projectOrderDto.houseDetail.gbCode`；`scheduleAllNode`/`baseDataContext`/`projectOrderDto`/`houseDetail`/`gbCode` 各层为 null 均返回 null | ✅ | ⏳ |
| 北京三套 bitmask 语义 | 仅春节+十一 / 全节日 / 全节日+周末；不含周末、中高考（除显式叠加） | ✅ | ⏳ |
| 全量映射 | 36 项（12 八合一与全国一致 + 24 排程逐项核对）；14 项差异集合 | ✅ | ⏳ |
| 真实日期计算 | 周末、五一、中高考差异；自然日一致；interval=0 顺延；`figureFactDays` | ✅ | ⏳ |
| 调用链透传 | `doScheduleEval` 入口接线及 gbCode 缺失/节点为 null 不抛异常；`figureCore` 货单/用工双载体；自然日忽略城市；北京缺项回退全国 | ✅ | ⏳ |
| 缓存与回归 | holidayCache 增删查、全国口径不变 | — | ⏳ |

**不在本次范围**：`RuleUnit`、`TimeProcessor` 的通用算法正确性（未改动）；旧八合一查询链路 `IndicatorOrderQueryService.java:387/391/399`（固定用全国 `indicatorHolidayMap`，因北京八合一映射与全国完全一致，无口径差异，测试已验证一致性）。

---

## 3. 单元测试用例清单（28 个，已执行通过）

运行命令（本机 JDK 21 会因 Lombok 1.18.10 编译失败，须用 Corretto 8）：

```bash
JAVA_HOME=/Users/mirror/Library/Java/JavaVirtualMachines/corretto-1.8.0_492/Contents/Home \
mvn -q -pl scm-workbench-service -am test \
  -Dtest=HolidayServiceBeijingCalendarTest,EvalScheduleOrderServiceBeijingCalendarTest \
  -Dsurefire.failIfNoSpecifiedTests=false
```

实测结果：`HolidayServiceBeijingCalendarTest` 15/15、`EvalScheduleOrderServiceBeijingCalendarTest` 13/13，Failures 0、Errors 0。

### 3.1 `HolidayServiceBeijingCalendarTest`（15）

| 编号 | 方法 | 覆盖点 |
|---|---|---|
| U01 | `shouldResolveCityCodeDirectlyFromProjectGbCode` | `110000`→110000；`310000`→310000；`null`→0 |
| U02 | `shouldOnlyTreatBeijingGbCodeAsBeijing` | `isBeijing` 仅 `110000` 为 true；`0`/`null`/`310000`/`11000`/`1100000` 为 false |
| U03 | `shouldDefineBeijingBitmasksExactly` | 三套 bitmask 精确位组合；不跳周末/中高考；与全国不等 |
| U04 | `shouldInitializeBeijingHolidayMapInCode` | 业务调整清单 14 项 + 沿用全国项（签收、自检验收） |
| U05 | `shouldCoverEveryScheduleEventNameInBeijingMap` | 36 项完整性；24 个排程枚举无漏配 |
| U06 | `shouldKeepAllEightInOneTasksSameAsNationalInBeijingMap` | 12 项八合一与全国映射一致 |
| U07 | `shouldMatchExactDiffSetBetweenBeijingAndNationalScheduleMap` | 与全国差异的 14 项集合精确匹配 |
| U08 | `shouldMapEveryScheduleEventToExpectedBeijingBitmask` | 24 个排程节点逐项 bitmask 断言 |
| U09 | `shouldSkipWeekendInNationalButNotInBeijingForOrder` | 下单：全国跳周末、北京不跳（06-09 vs 06-07） |
| U10 | `shouldSkipLaborDayInBothButKeepWeekendOnlyInNationalForScheduling` | 约工：均跳五一，全国额外跳周末（05-04 vs 05-03） |
| U11 | `shouldNotSkipLaborDayInBeijingButSkipInNationalForOrder` | 下单：全国跳五一、北京不跳（05-04 vs 05-01） |
| U12 | `shouldNotSkipEntranceExamInBeijingButSkipInNationalForNoticeRecheckScale` | 通知复尺：全国跳中高考、北京不跳（06-18 vs 06-15） |
| U13 | `shouldKeepCalendarDayBitmaskIdenticalBetweenCities` | 自然日口径与城市无关（02-20） |
| U14 | `shouldDeferZeroIntervalOnlyWhenStartDaySkippedByCityBitmask` | interval=0 时仅当被本城市口径跳过才顺延 |
| U15 | `shouldComputeDifferentFactDaysBetweenCities` | `figureFactDays` 全国 2 天 / 北京 4 天 |

### 3.2 `EvalScheduleOrderServiceBeijingCalendarTest`（13）

| 编号 | 方法 | 覆盖点 |
|---|---|---|
| C01 | `shouldResolveNullGbCodeWhenScheduleAllNodeNull` | `scheduleAllNode=null` 返回 null |
| C02 | `shouldResolveNullGbCodeWhenNoBaseData` | 无 `baseDataContext` 返回 null |
| C03 | `shouldResolveGbCodeFromProjectHouseDetail` | 从 `houseDetail.gbCode` 取到 `110000` |
| C04 | `shouldResolveNullGbCodeWhenProjectOrHouseDetailMissing` | `projectOrderDto` / `houseDetail` 为 null 返回 null、不 NPE |
| C05 | `shouldResolveNullGbCodeWhenHouseDetailGbCodeIsNull` | `houseDetail` 存在但 `gbCode` 为 null 返回 null |
| C06 | `shouldResolveCityCodeThroughHolidayServiceForProjectGbCode` | `resolveGbCode` 结果经 `resolveCityCode` 得 `110000` / `310000` |
| C07 | `shouldResolveCityCodeAtDoScheduleEvalEntry` | `doScheduleEval` 入口确实解析并传入项目 gbCode |
| C08 | `shouldUseNationalCityCodeWhenGbCodeMissingAtDoScheduleEvalEntry` | gbCode 缺失及 `scheduleAllNode=null` 时按全国口径、warn 分支不 NPE |
| C09 | `shouldUseBeijingBitmaskInFigureCoreForWorkDays` | 下单工作日：全国 06-08/06-09，北京 06-06/06-07 |
| C10 | `shouldUseBeijingAllFestivalsBitmaskInFigureCoreForScheduling` | 约工：北京跳五一不跳周末（05-03/05-04） |
| C11 | `shouldIgnoreCityCodeForCalendarDaysInFigureCore` | 自然日口径两城市结果一致 |
| C12 | `shouldFallbackToNationalMapWhenBeijingEventMissing` | 北京口径缺项时回退全国口径 |
| C13 | `shouldUseBeijingBitmaskInFigureCoreForDispatchNode` | 用工载体 `dispatchNode` 同样走城市口径 |

---

## 4. 测试环境可执行用例（部署后执行）

> 本文命令中的 host 已按实测环境回填为 `http://scm-workbench.pandi.ttb.test.ke.com`（第 0 节参数表）。执行前先完成第 4.1 节前置准备。
> 「实际结果」列请在测试环境执行后填写，并附响应/日志/DATABUS 截图。

### 4.1 前置准备

1. 确认部署分支为 `feature-20261229-beijingCalendar`（含提交 `435f93002`），服务启动无异常。
2. 刷新节假日缓存（避免旧缓存影响）：

```bash
curl -X POST "http://scm-workbench.pandi.ttb.test.ke.com/api/holidayCache/delete"
curl -X POST "http://scm-workbench.pandi.ttb.test.ke.com/api/holidayCache/get"
```
   预期：`get` 返回 `ResultDTO` 且 `data` 为非空 JSON 字符串（键 `yyyy-MM-dd`，值为 bitmask 之和，由 `ConstructionScheduleService.java:121-136` 生成）。若为空，需先确认上游 `constructionScheduleRpcService.getCalendar(year)` 有数据。

3. 确认样本项目的 `house_detail.gb_code`（`OrderHouseDetailDto.getGbCode()`，城市国标码）。

### 4.2 用例表

| 用例 | 目的 | 操作 / 请求 | 预期结果 | 对应代码 |
|---|---|---|---|---|
| **E01 北京项目命中** | 验证 `gbCode=110000` 解析为北京口径 | 触发 `<BJ_PROJECT_ORDER_ID>` 排程考核（E04） | 按北京口径计算；`gbCode` 非空，无 `未获取到项目gbCode` warn | `EvalScheduleOrderService.java:179-183, 221-231` |
| **E02 非北京项目对照** | 验证非北京 `gbCode` 走全国口径 | 触发 `<NON_BJ_PROJECT_ORDER_ID>` 排程考核（E04） | 按 `indicatorHolidayMap` 全国口径计算，考核时间不受北京口径影响 | `EvalScheduleOrderService.java:459-470` |
| **E03 gbCode 缺失回退** | 验证无 gbCode 时按全国口径 | 触发 `<GBCODE_MISSING_PROJECT_ORDER_ID>`（可选） | 日志出现 `doScheduleEval未获取到项目gbCode` warn，按全国口径计算，无异常 | `EvalScheduleOrderService.java:182-183` |
| **E04 排程考核重算（主入口）** | 触发北京/全国口径实际计算 | `curl -X POST "http://scm-workbench.pandi.ttb.test.ke.com/api/refresh/eval/schedule/projectOrder" -H "Content-Type: application/json" -d '["<BJ_PROJECT_ORDER_ID>"]'`（再对 `<NON_BJ_PROJECT_ORDER_ID>` 执行一次） | 返回 `ResultDTO.success()`，无 `排程考核后门计算失败`；考核时间按对应项目城市口径写入 | `ToolController.java:231-265` → `EvalScheduleOrderService.java:129-170` |
| **E05 考核结果查询与比对** | 验证最终考核时间差异 | `curl "http://scm-workbench.pandi.ttb.test.ke.com/api/tool/projectAssessment?projectOrderId=<BJ_PROJECT_ORDER_ID>"`（及非北京样本） | 对比北京样本（E01）与非北京样本（E02）落在周末/五一/中高考附近节点的 `tasks[].conditions[].expectCompTime` / `tasks[].assessmentEndTime`：北京按 `beijingIndicatorHolidayMap` 顺延，非北京按 `SCHEDULE_NORMAL_BITMASK` 顺延 | `ToolController.java:409-419`、`ToolService.java:289-`、`ToolService.java:531-558` |
| **E06 全国口径回归（figureFactDays）** | 验证新增可选参数不破坏旧调用 | `curl "http://scm-workbench.pandi.ttb.test.ke.com/api/init/holiday/figureFactDays?startTime=2026-06-05%2000:00:00&endTime=2026-06-09%2000:00:00&timeType=2&holidayType=1"`；再用同一请求加 `&cityCode=110000` | 两次均正常返回 int，且**结果相同**（因 `cityCode` 当前未接入计算，见 G1） | `ToolController.java:127-148` |
| **E07 缓存健壮性** | 删除/重建缓存后计算一致 | 依次执行 4.1 的 delete → get → E04 → E05 | 无异常；结果与缓存存在时一致 | `HolidayService.java:206-246` |

> **E05 判定要点**：北京口径与全国口径的**差异只出现在特定日期类型**（周末、五一、中高考等）。因此两个样本项目的考核时间区间须覆盖这些日期，否则两套口径结果相同属正常。判定依据是 `HolidayService.java:170-195` 的映射与 `RuleUnit.figureAssessmentTime`（`RuleUnit.java:63-94`），可参考第 3.1 节 U09–U15 的具体日期算例。

### 4.3 执行记录（测试环境填写）

测试环境：`http://scm-workbench.pandi.ttb.test.ke.com`（2026-12-30 实测，样本来自测试库 `10.228.1.254:31249`）。

| 用例 | 执行人 | 执行时间 | 实际结果 | 通过/失败 | 备注/截图 |
|---|---|---|---|---|---|
| E01 北京项目命中 | 悟空 | 2026-12-30 17:0x | `826030315000004904` 重算返回 `code=2000 success=true`，但 `indicator_task_dispatch_node` 未更新（ctime 仍 2026-05-29） | ⏸ 未达成（环境阻塞） | 排程开关未开，`isScheduleProject \|\| queryProjectInScheduleSwitch` 为 false，跳过实际计算；`cityCode` 日志未取到 |
| E02 非北京对照 | 悟空 | 2026-12-30 17:0x | `826012222000000051` 重算返回 `code=5000 排程考核后门计算失败` | ❌ 失败（上游依赖） | 进入计算分支但上游 RPC 异常，pandi 环境上游数据/RPC 不全 |
| E03 gbCode 缺失回退 | — | — | 未执行 | ⏸ 未执行 | 无能真实触发重算的缺失样本 |
| E04 排程考核重算主入口 | 悟空 | 2026-12-30 17:0x | 白名单项目 `825091619000004966` / `826012021000000665` / `826030514000001177` 返回 success；北京样本返回 success 但未落库；重庆样本报 5000 | ⚠️ 接口通、计算未落库 | 重算链路受排程开关与上游 RPC 限制，无新增考核记录 |
| E05 考核结果查询与比对 | 悟空 | 2026-12-30 17:0x | `projectAssessment`：北京样本返回 5 个任务（下单 end=2026-05-27），重庆样本返回 869 个任务（入仓 end=2026-01-23），均 `code=2000` | ✅ 查询接口正常；差异比对 ⏸ 未达成 | 因 E01/E02 未产出北京口径重算结果，无法比对北京 vs 全国差异 |
| E06 figureFactDays 兼容性 | 悟空 | 2026-12-30 17:0x | 不带 `cityCode` 与带 `cityCode=110000` 均返回 `data=1`、`code=2000` | ✅ 通过 | 两次结果一致，符合 G1 现状（cityCode 未接入计算） |
| E07 缓存健壮性 | 悟空 | 2026-12-30 17:0x | `delete` 后 `get` 返回空，`figureFactDays` 触发重建后 `get` 返回 1461 天（2024–2027，2026 覆盖全年 365 天） | ✅ 通过 | delete 接口返回 `success=false` 但缓存确实清空；重建后正常 |

### 4.4 测试环境实测结论

- **已通过**：E06（figureFactDays 兼容性）、E07（缓存健壮性）、E05 查询接口本身。
- **受环境阻塞、未达成北京口径端到端差异验证**：E01–E04。原因有二：
  1. 北京样本项目 `isScheduleProject=false`（不在 `schedule_project` 白名单）且 edar-starlord 排程开关未放开，`refreshEvalScheduleProjectOrder` 的 `if (scheduleInit || inSchedule)` 不进入，直接返回 success 但不计算（`EvalScheduleOrderService.java:179-183` 的 cityCode 逻辑未被触发）。
  2. 已进入计算分支的重庆样本因上游 RPC 异常报 `排程考核后门计算失败`，pandi 环境上游依赖不完整。
- **北京口径正确性的保障**：当前由 28/28 通过的单元测试（U01–U15、C01–C13）覆盖，含 `doScheduleEval` 入口接线、`figureCore` 城市分流、真实日历算例。
- **后续解锁条件**：① edar-starlord 侧为北京样本项目打开 `queryProjectInScheduleSwitch`；② 补齐 pandi 环境上游 RPC 数据；③ 取服务日志确认 `cityCode=110000`。满足后重跑 E01–E05 即可完成端到端差异比对。

---

## 5. 已知缺口与风险（明确标注，未擅自修改实现）

| 编号 | 位置 | 描述 | 影响 / 建议 |
|---|---|---|---|
| **G1** | `ToolController.java:129-148` | `GET /api/init/holiday/figureFactDays` 新增可选参数 `cityCode`，但方法体未引用它，仍固定使用 `CALENDAR_DAY_BITMASK` / `ORIGIN_NORMAL_BITMASK` / `ORIGIN_SPECIAL_BITMASK` | 该接口当前无法验证北京口径差异（E06 已按现状写预期）。若业务要求此接口支持北京口径，需先补实现并补充用例 |

> 已消除的旧风险：分公司名单 Apollo 配置（`workbench.calendar.beijing.branchCodes`）及配置重启生效问题，随 `435f93002` 改为项目 gbCode 后不再存在；`doScheduleEval` 中 `scheduleAllNode == null` 的 warn 分支也已补 null 保护（`EvalScheduleOrderService.java:182-183`），对应 C08 用例。

---

## 6. 附录

### 6.1 北京三套 bitmask 定义（`HolidayService.java:88-106`）

| 常量 | 跳过类型 | 不跳过 |
|---|---|---|
| `BEIJING_COMPANY_NEW_YEAR_AND_NATIONAL_DAY_BITMASK` | 公司春节 `NEW_YEAR` + 十一 `NATIONAL_DAY` | 周末、其它节日、中高考 |
| `BEIJING_ALL_FESTIVALS_BITMASK` | `HOLIDAY_DAY` + 全部节日（春节/法定春节/除夕/清明/五一/端午/中秋/十一） | 周末、中高考 |
| `BEIJING_ALL_FESTIVALS_AND_WEEKEND_BITMASK` | 上一套 + `DOUBLE_CEASE`（周末） | 中高考 |

全国排程常规 `SCHEDULE_NORMAL_BITMASK`（`HolidayService.java:68-79`）= 全部节日 + 周末 + 中高考 + 高考。

### 6.2 北京口径相对全国的 14 项差异（`HolidayService.java:170-195`）

仅 `公司春节+十一`：`下单`、`接单`、`送达`、`复尺`、`报价变更`、`预埋件安装`、`派工`、`提交自检`、`实地验收`、`备货`
`全部节日`：`入仓`、`通知送货`、`约工`
`全部节日+周末`：`通知复尺`
其余排程节点与全部 12 项八合一任务沿用全国口径。

### 6.3 参考文件

- 单元测试源码：`scm-workbench-service/src/test/java/com/ke/utopia/scm/workbench/service/service/HolidayServiceBeijingCalendarTest.java`、`EvalScheduleOrderServiceBeijingCalendarTest.java`
- 测试环境 host 样例：`doc/http/http-client.env.json`
- 接口源码：`doc/http/init.http`、`ToolController.java`
