---
source: tech-design
date: 2026-12-17
system: scm-workbench / edar-starlord
type: 改动实施表
---

# 北京独立日历改造-改动实施表

> 🔗 飞书：https://beike.feishu.cn/docx/ZhBqdIih5oka84xdObPcIXlznCd
>
> 配套 [[scm-workbench-北京独立日历-技术方案]]（论证/风险/待确认见方案）。只列：改哪、怎么改、代码。上游 artisan-construction **不在本表**（上游团队负责，接口契约见方案 §5.2）。表内代码为单行「现状 → 改为」速查，多行完整代码见方案 §5.2/§5.5/§5.7。Mode 5 连带为变体（方案 §5.7，待确认 9 定后启用）。

## 一、workbench（主方案）

| # | 位置 | 怎么改 | 代码 |
|---|---|---|---|
| 1 | `ConstructionScheduleRpcService` / `ConstructionScheduleService` | cityCode 透传（Feign → Service，配合上游新签名） | `getCalendar(Integer year)` → `getCalendar(Integer year, Integer cityCode)`；`queryCalendarByYear(Integer year)` → `queryCalendarByYear(Integer year, Integer cityCode)` |
| 2 | `HolidayService` | 新增 `resolveCityCode`（branchCode ∈ Apollo 北京集合 → 110000，否则 0）+ 缓存 key 加城市段 + `getRecentCalendar(branchCode)` | `getRecentCalendar()` → `getRecentCalendar(String branchCode)`；key `%s%s%s_holiday_` → `%s%s%s_%s_holiday_`（cityCode 段）；`queryCalendarByYear(year)` → `queryCalendarByYear(year, cityCode)` |
| 3 | `EvalScheduleOrderService.doScheduleEval:177`（唯一必改加载点） | 按项目 branchCode 取对应城市日历（单项目单 branch，取不到走 null 兜底回全国） | `Map<LocalDateTime, Integer> calendars = holidayService.getRecentCalendar();` → `Map<LocalDateTime, Integer> calendars = holidayService.getRecentCalendar(scheduleAllNode.getProjectOrderMap().get(scheduleAllNode.getProjectOrderId()).getBranchCode());` |
| 4 | `EvalScheduleOrderService.figureCore:438-441` | 城市 × 任务类型二级查表；cityCode 在 :177 解析一次随 figureCore 形参传入（签名 +1）；`beijingIndicatorHolidayMap` 新建（内容待确认 6，先挂点回退全国表） | `skipBitmask = HolidayService.indicatorHolidayMap.get(figureNode.getName());` → `skipBitmask = HolidayService.isBeijing(cityCode) ? HolidayService.beijingIndicatorHolidayMap.get(figureNode.getName()) : HolidayService.indicatorHolidayMap.get(figureNode.getName());` |
| 5 | `ToolController` 三个后门（:111/:119/:127） | 加可选 cityCode，人工验证北京口径用 | `delete` / `get` / `figureFactDays` 各加 `@RequestParam(value = "cityCode", required = false) Integer cityCode` |

> ⚠️ **依赖上游**：行 1/2 的 RPC 透传依赖上游 api jar 新签名 `queryCalendarDay(year, cityCode)`（方案 §5.2，上游团队负责）；上游没改之前北京数据进不来——若上游彻底不动，只能退回 B「workbench 本地北京覆盖层」（方案 §4）。

## 二、Apollo 配置

| 项 | 值 | 说明 |
|---|---|---|
| `workbench.calendar.beijing.branchCodes` | 北京分公司码集合（待确认 1） | 先配空集合 = 全国行为，灰度再填；回滚 = 清空集合（北京差异行不删，无影响） |
| 北京任务×节假日矩阵（待确认 6） | 喂给 `beijingIndicatorHolidayMap` | key 维度（指标名 / taskType_nodeType / 任务大类）待定；未定前挂点回退全国表 |

## 三、变体：连带 Mode 5（starlord + workbench，待定后启用）

| #   | 位置                                                                                                                                          | 怎么改                                                                           | 代码                                                                                                                                                                                                                    |     |                                                                      |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --- | -------------------------------------------------------------------- |
| 6   | starlord `EstimatedTimeV2ServiceImpl.plusDuration:982`                                                                                      | 分支条件加 Mode 5 → Mode 5 也走工作日 + 任务类型拆分（现状 Mode 5 走 else → calDuration 全国日历、无拆分） | 条件加第三项：`                                                                                                                                                                                                              |     | Objects.equals(taskDispatch.getMode(), ModeEnum.HOME2_5.getValue())` |
| 7   | Apollo `calculate.estimated.holiday.time.type`（starlord）                                                                                    | 补 mode 5 条目——任务类型拆分落地在配置层，零代码（条目清单待业务矩阵）                                      | `6_60` → `6_60,5_60`（5_xx = mode 5 作业类节点，跳过法定+周末）                                                                                                                                                                     |     |                                                                      |
| 8   | workbench `queryAssessmentTime`（`IndicatorConfigQueryApi:95` / `IndicatorConfigQueryController:125`）+ `HolidayService.figureAssessmentTime` | 加可选 cityCode（starlord 传 `taskDispatch.gbCode`）→ 北京 Mode 5 用北京日历；不传 = 全国，向后兼容  | Controller 签名加 `Integer cityCode`（可空）；`figureAssessmentTime(startTime, interval, skipBitmask)` → `figureAssessmentTime(..., Integer cityCode)`；starlord `ScmWorkbenchManagerImpl:51-58` 透传 `taskDispatch.getGbCode()` |     |                                                                      |
| 9   | starlord `plusDuration:999` 汰换兜底（同分支内）                                                                                                      | 同步加城市参数                                                                       | `queryAssessmentTime(createTime, ..., holidayType)` → `queryAssessmentTime(createTime, ..., holidayType, taskDispatch.getGbCode())`                                                                                   |     |                                                                      |
