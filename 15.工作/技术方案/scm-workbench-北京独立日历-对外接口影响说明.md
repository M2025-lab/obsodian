---
source: tech-design
date: 2026-12-30
updated: 2026-12-30
system: scm-workbench
type: 对外接口影响说明
---

# 北京日历需求 · 对外接口影响说明

> 分支：`feature-20261229-beijingCalendar`（HEAD `435f93002`，基线 `master` = `b8f66400e`）
> 一句话总结：**北京项目（`gbCode = 110000`）的排程考核改用北京独立节假日口径，其余项目仍用全国口径；对外 HTTP 接口仅 `figureFactDays` 多了一个暂未启用的可选参数。**

---

## 1. 涉及哪些对外接口

| # | 接口 | 类别 | 是否改动 |
|---|---|---|---|
| 1 | `GET /api/init/holiday/figureFactDays` | 日历工具（算实际天数） | ✅ **签名改动**（新增可选参数 `cityCode`，方法体未使用） |
| 2 | `POST /api/refresh/eval/schedule/projectOrder` | 排程考核重算后门 | ⚠️ 签名不变，触发的计算结果受北京口径影响 |
| 3 | `GET /api/tool/projectAssessment` | 项目考核结果查询 | ⚠️ 签名不变，返回的考核时间受北京口径影响 |
| 4 | `GET /api/workbench/indicator/assessmentTime/query` | 考勤截止时间计算 | ❌ 未改动（仍全国口径） |
| 5 | `POST /api/holidayCache/delete`、`POST /api/holidayCache/get` | 节假日缓存删/查 | ❌ 未改动 |

> 除 HTTP 接口外，排程考核还由 6 个 MQ/事件处理器触发（`OfcFulfillmentEventHandler`、`MaterialTaskCreateHandler`、`MaterialTaskCompleteHandler`、`MaterialTaskStateChangeHandler`、`ConstructionScheduleTaskChangeEventHandler`、`PlaceOrderIndicatorService`），它们都调用同一个内部入口 `EvalScheduleOrderService#calculateScheduleIndicatorByEvents`，因此同样受北京口径影响。

---

## 2. 原来的功能 vs 现在的功能

### 2.1 核心业务逻辑（不改接口，改的是计算口径）

| | 原来（master） | 现在（435f93002） |
|---|---|---|
| 城市判断 | 无城市区分，全部按全国统一口径 | 取项目 `OrderHouseDetailDto.gbCode`（城市国标码）：`= 110000` → 北京口径；其它或 `null` → 全国口径（`HolidayService.resolveCityCode` / `isBeijing`） |
| 排程考核跳过的假期 | 所有项目统一用 `indicatorHolidayMap`（排程常规任务跳全部节日 + 周末 + 中考 + 高考） | 北京项目用新增的 `beijingIndicatorHolidayMap`：14 个任务按北京口径（仅跳春节+十一 / 全节日 / 全节日+周末三档），其余排程节点和 12 项八合一任务沿用全国口径 |
| 考核时间计算入口 | `EvalScheduleOrderService#doScheduleEval` 不带城市信息 | `doScheduleEval` 解析 `gbCode → cityCode`，透传至 `figureCore`，按城市选 `skipBitmask`；北京缺项回退全国；gbCode 取不到按全国口径并打 warn |

### 2.2 逐接口对比

| 接口 | 原来 | 现在 |
|---|---|---|
| `GET /api/init/holiday/figureFactDays` | 4 个参数 `startTime / endTime / timeType / holidayType`，按全国 `CALENDAR_DAY_BITMASK` / `ORIGIN_NORMAL_BITMASK` / `ORIGIN_SPECIAL_BITMASK` 算区间内实际天数 | 新增可选参数 `cityCode`（`required=false`）；**方法体未引用它，计算逻辑与返回值不变**，仅为兼容/预留 |
| `POST /api/refresh/eval/schedule/projectOrder` | 按项目 ID 重算排程考核，统一的全国节假日口径 | 请求与返回结构不变；北京项目重算时按北京口径得出考核时间，非北京项目结果不变 |
| `GET /api/tool/projectAssessment` | 查询项目下各任务的考核开始/结束时间（全国口径计算结果） | 请求与返回结构不变；北京项目查询到的考核时间来自北京口径计算结果 |
| `GET /api/workbench/indicator/assessmentTime/query` | 按 `startTime / timeType / interval / holidayType` 算预计考核截止时间（全国口径） | 不变 |

---

## 3. 改动了哪些接口（清单）

**真正发生改动的对外接口，只有 1 个：**

- `GET /api/init/holiday/figureFactDays`（`ToolController.java:127-148`）：入参新增 `cityCode`（可选，非必填）；**当前未生效**，对现有调用无影响、向后兼容。

**行为受影响但接口定义未变的对外接口（2 个）：**

- `POST /api/refresh/eval/schedule/projectOrder`（`ToolController.java:231-265`）：作为计算入口，北京项目产出北京口径考核时间。
- `GET /api/tool/projectAssessment`（`ToolController.java:409-419`）：作为查询出口，返回北京口径下的考核时间。

**内部计算改造（非对外接口）：**

- `HolidayService.java`：新增城市码常量、北京三套 bitmask、`beijingIndicatorHolidayMap`（36 项映射）、`resolveCityCode(Integer)`、`isBeijing(Integer)`；删除上一版的分公司名单配置与解析。
- `EvalScheduleOrderService.java`：新增 `resolveGbCode` 单点取项目 `gbCode`，`doScheduleEval` → `figureCore` 全链路透传 `cityCode`。

---

## 4. 注意事项

- `figureFactDays` 的 `cityCode` 参数是本次唯一接口签名改动，但**未接入计算**；若业务期望该接口也支持北京口径，需另行补实现（见《测试用例与覆盖范围》缺口 G1）。
- 北京口径与全国口径的差异只体现在特定日期类型（周末、五一、中高考等），样本项目的考核区间未覆盖这些日期时，两套口径结果一致属正常。

---

## 5. 跨服务影响（starlord / 上游 / 其他服务）

**结论：starlord 与其他服务不受影响，本次不需要改。**

| 方向 | 调用点 | 是否受本次影响 | 依据 |
|---|---|---|---|
| starlord → workbench | `ScmWorkbenchManagerImpl.java:51,58` 调 `IndicatorConfigQueryApi.queryAssessmentTime`（4 参）← `EstimatedTimeV2ServiceImpl.java:994,999`（`plusDuration`） | ❌ 签名未改，无影响 | `git diff master...HEAD -- scm-workbench-api` 为空；`IndicatorConfigQueryApi.java:95` 仍 4 参 |
| workbench → starlord | `EdarStarlordRpc`（16 个方法：taskDetail / queryProjectInScheduleSwitch 等） | ❌ 调用参数未改 | 本分支仅改 3 个文件（HolidayService、EvalScheduleOrderService、ToolController），未动 rpc 包 |
| workbench → 上游 artisan-construction | `ConstructionScheduleRpcService.getCalendar` / `queryCalendarDay` | ❌ 零改动（日历仍全国一份，无 city 参数） | 技术方案 §5.1；rpc 包 diff 为空 |
| scm-beiwo → workbench | `IndicatorConfigQueryRpc` 仅调配置查询方法（`indicatorConfigQuery` 等） | ❌ 未涉及日历/考核接口 | `scm-beiwo-rpc/.../IndicatorConfigQueryRpc.java` 无 `queryAssessmentTime` 调用 |
| OFC / OMS / Kafka | 6 个 MQ handler 在 workbench 内部调 `calculateScheduleIndicatorByEvents` | ❌ MQ 事件结构、topic 未变 | 同上 3 文件改动范围 |

### 5.1 唯一的业务口径遗留（非契约破坏，需业务确认）

- starlord `plusDuration` 在 `switchTime && (圣都 businessModel || Mode 2.5 HOME2_5_MANPOWER)` 时回调 workbench 的 `queryAssessmentTime`（`EstimatedTimeV2ServiceImpl.java:981-1002`）——该接口**仍按全国口径**，未传 `gbCode`/`cityCode`。
- 本次范围是北京**排程**考核（mode 7）走北京口径；北京非排程（2.5）考核由 starlord 算、workbench 不广播。因此这条链上北京项目继续用全国口径，**可能与 workbench 北京排程考核口径不一致**（技术方案「待确认 5 / 风险 5」）。
- 若业务要求一致，需另做（技术方案 §5.6 Mode 5 变体）：① `queryAssessmentTime` 加可选 `cityCode`（starlord 传 `taskDispatch.gbCode`）；② starlord `plusDuration` 的 Mode 5 分支接线。**不在本分支范围内。**
- workbench 内部报表链路 `IndicatorOrderQueryService.java:387/391/399` 仍固定用全国 `indicatorHolidayMap`（属 workbench 内部，非其他服务，同步列为待定项）。
