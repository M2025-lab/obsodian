---
source: tech-design
date: 2026-12-17
updated: 2026-12-29
system: scm-workbench / edar-starlord
type: 改动实施表
---

# 北京独立日历改造-改动实施表

> 🔗 飞书：https://beike.feishu.cn/docx/ZhBqdIih5oka84xdObPcIXlznCd
>
> 配套 [[scm-workbench-北京独立日历-技术方案]]（论证/风险/待确认见方案）。只列：改哪、怎么改、代码。**上游 artisan-construction 零改动（2026-12-29 定：日历数据沿用全国一份，差异只在「任务→日期类型」口径层）**。表内代码为单行「现状 → 改为」速查，多行完整代码见方案 §5.3/§5.4/§5.6。Mode 5 连带为变体（方案 §5.6，待确认 9 定后启用）。

## 一、workbench（主方案）

| #   | 位置                                            | 怎么改                                                                                                                                                                                                                                                                                                                                                                                                                   | 代码                                                                                                                                                                                                                                                              |
| --- | --------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | `HolidayService`                              | 新增 `resolveCityCode(branchCode)`（branchCode ∈ Apollo 北京集合 → 110000，否则 0）+ `isBeijing(cityCode)`；**新建 `beijingIndicatorHolidayMap`**（北京「任务→日期类型」，数据源另起一套，清单待确认 2/6）；现有 `indicatorHolidayMap` 不动；**日历数据链路不动**（`getRecentCalendar()` 保持无参、缓存 key 不加城市段、delete/get 不加参）                                                                                                                                                   | `resolveCityCode`；`beijingIndicatorHolidayMap.getOrDefault(figureNode.getName(), indicatorHolidayMap.get(figureNode.getName()))`                                                                                                                                |
| 2   | `EvalScheduleOrderService.doScheduleEval:177` | 解析 branchCode → cityCode（解析一次，随 `figureNode/figureCore` 形参传入；**不改日历加载**）。⚠️ branchCode 不能照原表写 `projectOrderMap.get(projectOrderId)`——`projectOrderMap` 是 `Map<Long, IndicatorProjectOrder>`，key 是 id 不是 String 的 projectOrderId；按方案 §5.4 优先级取：`baseDataContext.projectOrderDto.houseDetail.branchOfficeCode`（可能为 null）→ `projectOrderMap.values()` 任一 branchCode → `orderMap.values()` 任一 branchCode；取不到走 null → 全国口径 | `Map<LocalDateTime, Integer> calendars = holidayService.getRecentCalendar();`（不变）；`int cityCode = holidayService.resolveCityCode(branchCode);`                                                                                                                  |
| 3   | `EvalScheduleOrderService.figureCore:438-441` | 城市 × 任务类型二级查表；cityCode 随 `figureCore` 形参传入（签名 +1，调用链 4 处：`dealOrderNode`/`dealDispatchNode`/`figureNode`/`figureCore`）；`:435-437` 的 error 日志也跟着城市口径                                                                                                                                                                                                                                                                   | `skipBitmask = HolidayService.isBeijing(cityCode) ? HolidayService.beijingIndicatorHolidayMap.getOrDefault(figureNode.getName(), HolidayService.indicatorHolidayMap.get(figureNode.getName())) : HolidayService.indicatorHolidayMap.get(figureNode.getName());` |
| 4   | `ToolController` `:127 figureFactDays`        | 加可选 `cityCode`，人工验证北京口径用；`:111 delete` / `:119 get` **不加参**（日历数据全国一份）                                                                                                                                                                                                                                                                                                                                                 | `figureFactDays` 加 `@RequestParam(value = "cityCode", required = false) Integer cityCode`                                                                                                                                                                       |
| 5   | 报表 `IndicatorOrderQueryService:162`           | 待定二选一（方案 §5.4/待确认 8）：接受仅展示值 / 按 branchCode 选口径                                                                                                                                                                                                                                                                                                                                                                        | —                                                                                                                                                                                                                                                               |

> ⚠️ **上游零依赖**：`queryCalendarDay(year)` 单参不变、api jar 不用升、`construction_calendar` 不改、工期 JVM 缓存不动——北京数据不进来不是问题（日历数据全国一份，差异全在口径层）。


### 北京的任务配置

| 业务节点         | 枚举                       | 北京版                                           | 通用版                  |
| ------------ | ------------------------ | --------------------------------------------- | -------------------- |
| 通知安装（约工）     | PLACE_ORDER              | BEIJING_COMPANY_NEW_YEAR_AND_NATIONAL_DAY     | SCHEDULE_NORMAL      |
| 接单（派单）       | TAKE_ORDER               | BEIJING_COMPANY_NEW_YEAR_AND_NATIONAL_DAY     | SCHEDULE_NORMAL      |
| 入仓           | STOCK_IN                 | BEIJING_ALL_FESTIVALS                         | SCHEDULE_NORMAL      |
| 备货完成通知送货     | NOTICE_READY_TO_DELIVERY | BEIJING_ALL_FESTIVALS                         | SCHEDULE_NORMAL      |
| 送货           | DELIVERY_GOODS           | BEIJING_COMPANY_NEW_YEAR_AND_NATIONAL_DAY     | SCHEDULE_NORMAL      |
| 复尺           | RECHECK_SCALE            | BEIJING_COMPANY_NEW_YEAR_AND_NATIONAL_DAY     | SCHEDULE_NORMAL      |
| 通知复尺         | NOTICE_RECHECK_SCALE     | **BEIJING_ALL_FESTIVALS_AND_WEEKEND**         | SCHEDULE_NORMAL      |
| 设计审核         | DESIGN_REVIEW            | BEIJING_COMPANY_NEW_YEAR_AND_NATIONAL_DAY     | SCHEDULE_NORMAL      |
| 安装（提交自检）     | ONCE_INSTALL             | BEIJING_COMPANY_NEW_YEAR_AND_NATIONAL_DAY     | SCHEDULE_NORMAL      |
| 排程（约工）       | SCHEDULING               | BEIJING_ALL_FESTIVALS                         | SCHEDULE_NORMAL      |
| 派工           | WORK_DISPATCH            | BEIJING_COMPANY_NEW_YEAR_AND_NATIONAL_DAY     | SCHEDULE_NORMAL      |
| 提交自检         | SUBMISSION               | BEIJING_COMPANY_NEW_YEAR_AND_NATIONAL_DAY     | SCHEDULE_NORMAL      |
| 实地验收         | INSPECTION               | BEIJING_COMPANY_NEW_YEAR_AND_NATIONAL_DAY     | SCHEDULE_NORMAL      |
| **备货（特殊任务）** | STOCKING                 | **BEIJING_COMPANY_NEW_YEAR_AND_NATIONAL_DAY** | **SCHEDULE_SPECIAL** |


## 二、Apollo 配置

| 项 | 值 | 说明 |
|---|---|---|
| `workbench.calendar.beijing.branchCodes` | 北京分公司码集合（待确认 1） | 先配空集合 = 全国行为，灰度再填；回滚 = 清空集合（无需清缓存/刷数据） |
| 北京任务×日期类型（待确认 2/6） | 喂 `beijingIndicatorHolidayMap` | 与现有 `indicatorHolidayMap` 同 key 维度（任务/指标名）→ 北京口径 skipBitmask；建议 JSON `{指标名: [日期类型...]}`，启动/刷新时转 bitmask；未配置的任务回退全国表 + error 日志 |

## 三、变体：连带 Mode 5（starlord + workbench，待定后启用）

| #   | 位置                                                                                                                                          | 怎么改                                                                           | 代码                                                                                                                                                                                                                    |     |                                                                      |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --- | -------------------------------------------------------------------- |
| 6   | starlord `EstimatedTimeV2ServiceImpl.plusDuration:982`                                                                                      | 分支条件加 Mode 5 → Mode 5 也走工作日 + 任务类型拆分（现状 Mode 5 走 else → calDuration 全国日历、无拆分） | 条件加第三项：`                                                                                                                                                                                                              |     | Objects.equals(taskDispatch.getMode(), ModeEnum.HOME2_5.getValue())` |
| 7   | Apollo `calculate.estimated.holiday.time.type`（starlord）                                                                                    | 补 mode 5 条目——任务类型拆分落地在配置层，零代码（条目清单待业务矩阵）                                      | `6_60` → `6_60,5_60`（5_xx = mode 5 作业类节点，跳过法定+周末）                                                                                                                                                                     |     |                                                                      |
| 8   | workbench `queryAssessmentTime`（`IndicatorConfigQueryApi:95` / `IndicatorConfigQueryController:125`）+ `HolidayService.figureAssessmentTime` | 加可选 cityCode（starlord 传 `taskDispatch.gbCode`）→ 北京 Mode 5 走北京口径（`beijingIndicatorHolidayMap`）；不传 = 全国口径，向后兼容  | Controller 签名加 `Integer cityCode`（可空）；`figureAssessmentTime(startTime, interval, skipBitmask)` → `figureAssessmentTime(..., Integer cityCode)`；starlord `ScmWorkbenchManagerImpl:51-58` 透传 `taskDispatch.getGbCode()` |     |                                                                      |
| 9   | starlord `plusDuration:999` 汰换兜底（同分支内）                                                                                                      | 同步加城市参数                                                                       | `queryAssessmentTime(createTime, ..., holidayType)` → `queryAssessmentTime(createTime, ..., holidayType, taskDispatch.getGbCode())`                                                                                   |     |                                                                      |

## 变更记录

- 2026-12-17：初版（依赖上游加 city 参数，含 RPC 透传/缓存 key 城市段/加载点按 branchCode 取日历）。
- 2026-12-29：用户澄清——上游日历不改；改为主方案只动口径层（`resolveCityCode` + `beijingIndicatorHolidayMap` 新建 + `figureCore` 二级查表），删除 RPC 透传行/缓存 key 城市段/加载点取城市日历行；修正 branchCode 取值来源（`projectOrderMap` key 是 Long id，不是 projectOrderId）。
- 2026-12-30：**实现落地口径变更（以代码为准）**——判定改项目 `gbCode`（`OrderHouseDetailDto.gbCode == 110000`），删 Apollo 分公司名单；北京 36 项映射落 `HolidayService` 代码常量；本表一、二节 branchCode/Apollo 项已过期，详见 [[00.需求/北京日历/北京日历-需求总览]]。
