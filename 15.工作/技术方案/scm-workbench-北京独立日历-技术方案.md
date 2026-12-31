---
source: tech-design
date: 2026-12-16
updated: 2026-12-29
system: scm-workbench
type: 技术方案 / 日历口径城市差异
---

# scm-workbench-北京独立日历-技术方案

## 1、背景

交接会（2026-11-02）已知需求 #4「北京工作日特殊规则改造」：**北京的工作日定义和别的城市不一样**，业务已提需求要单独改（当时需求文档未写完）。

**2026-12-29 口径变更（用户澄清，终稿）**：**上游日历不做任何修改**——`construction_calendar` 表、`queryCalendarDay` 接口、工期 JVM 内存缓存全部沿用现状，日历数据仍是全国一份。北京差异收敛到**口径层**：**「每个任务所对应的日期类型」为北京新起一套**（原来那套是圣都的）。考核与工期共用同一份日历数据，北京与全国只在「每个任务跳哪些日期类型」上分开。

> 原 2026-12-16 初版方案（上游加 city_code/北京差异行/Feign 加 city 参数 + 工期 JVM 缓存过滤）**作废**，见 §4 决策表末尾「历史决策（已作废）」。

## 2、需求理解（本次已确认的口径）

| 口径点 | 决定 | 影响 |
|---|---|---|
| 日历「源」 | **上游日历不改**，沿用现有全国一份 `construction_calendar` 数据 | 上游/工期零改动、零排期依赖 |
| 差异形态 | 日历数据（每天打什么标）**全国一致**；差异只在口径层「每个任务的日期类型」 | 不改日历数据行、不加 city_code 列 |
| 任务类型维度 | **北京新起一套「任务 → 日期类型」**（原来那套是圣都的，北京口径由业务另给） | 口径选择层升级为 **(城市 × 任务) → skipBitmask**；`beijingIndicatorHolidayMap` 新建 |
| 扩展性 | **只北京**，不做通用多城市框架 | 城市标识用固定映射（北京分公司码集合 → cityCode=110000），不建城市字典表 |
| 影响范围 | **仅考核**（2026-12-16 确认：考核本身只算 mode 7 排程项目，北京非排程项目考核由 starlord 计算、workbench 不广播——广播闸门③）；工期系统维持全国日历不变 | 上游日历/工期零改动，无跨团队依赖 |

## 3、现状（2026-12-16 实查代码核实，2026-12-29 复核）

整条日历数据链路**从头到尾没有城市维度**（本次也**不需要**它）：

| 层 | 现状 | 位置 |
|---|---|---|
| 源头表 | `construction_calendar` 一行一天，字段 date/type/calendar_type/year/month/day/national_type，**无城市列**；骨架由 `CalendarCreatorUtil.createCalender(year)` 生成，节假日标在骨架上补打 | artisan-construction `dao/.../mapper/ConstructionCalendarMapper.xml` |
| 上游查询 | `queryCalendarDay(year)` 直查 DB 返回 year-2 ~ year+1 共 4 年，**无 city 参数** | `ConstructionCalendarServiceImpl.java:363-377` |
| 上游工期计算 | `@PostConstruct init()` 全表加载进 JVM 内存 maps，按 date 作 key | `ConstructionCalendarRepositoryImpl.java:74-106` |
| workbench RPC | `getCalendar(year)` → Feign `queryCalendarDay(year)` | `ConstructionScheduleRpcService.java:128` |
| workbench 转换 | `queryCalendarByYear(year)`：DTO → `Map<日期, bitmask>` | `ConstructionScheduleService.java:121-136` |
| workbench 缓存 | Redis JSON，key `{y-2}{y}{y+1}_holiday_`，1h 滑动 TTL | `HolidayService.java:143-169,181-185` |
| 计算加载点 | `getRecentCalendar()` 无参，**每批一次**，批内跨分公司共用同一份日历 | 旧 `EvalOrderService.java:393` / 新 `EvalScheduleOrderService.java:177` / 报表 `IndicatorOrderQueryService.java:162` |
| 单据上的城市 | `IndicatorOrder` / `IndicatorProjectOrder` 均有 `branchCode`（分公司码） | dao `domain/IndicatorOrder.java:85` 等 |

口径体系（skipBitmask / `indicatorHolidayMap`）**与城市无关**——现状是全国统一的一套（含圣都八合一指标 + 排程任务指标），本次改造点即在此：**为北京新建一套口径**。

## 4、设计决策

| 决策点 | 选项 | 结论 |
|---|---|---|
| 日历数据源 | 上游加城市维度 / **不动沿用全国** | **不动**（2026-12-29 定）：日历数据全国一份，上游/工期/Feign/JVM 缓存零改动 |
| 城市差异落点 | 日历数据行 / **口径层（任务→日期类型）** | **口径层**：北京新建一套「任务→日期类型」映射，现有那套（圣都）不动，作为非北京回退 |
| 城市标识 | 通用城市字典 / **固定映射**（北京分公司码集合 → cityCode=110000） | **固定映射**：只北京，Apollo 配一个分公司码集合即可 |
| 任务类型差异表达 | 数据行 / **口径层城市化**（城市×任务类型→bitmask）/ 混合 | **口径层城市化**：workbench `indicatorHolidayMap` 的北京变体 `beijingIndicatorHolidayMap`（新建，内容待确认 2/6） |
| 历史决策（已作废） | 上游 `city_code` 列 + 北京增量覆盖行 + Feign 加 `cityCode` + 工期 JVM 缓存过滤 | 2026-12-16 初版；2026-12-29 用户澄清后废弃，上游零改动 |

## 5、详细设计

### 5.1 上游：零改动

- `construction_calendar` 不加列、不加北京行；`queryCalendarDay(year)` 仍单参、直查 DB；`ConstructionCalendarRepositoryImpl.init()` 不动；api jar 不用升级（无新签名）。
- 原方案 §5.1/§5.2/§5.3（DDL、Feign 加 cityCode、merge、JVM 内存缓存过滤）**全部作废**；对应风险（工期内 JVM 缓存被北京行污染、merge 顺序、缓存孤儿 key）一并消失。
- 上游 `construction.apolloTaskCalendarType`（material_task / material_special_task / basic_task → 日期类型集合）属**工期**口径，本次不动。

### 5.2 workbench 日历数据链路：零改动

`ConstructionScheduleRpcService.getCalendar(year)` → `queryCalendarByYear(year)` → Redis key `{y-2}{y}{y+1}_holiday_` → `getRecentCalendar()` 全部不改；缓存 key 不加城市段；`deleteHolidayCache` / `getHolidayCache` 不加参。

- 日历仍每批一次加载、批内跨分公司共用同一份 `Map<LocalDateTime,Integer>`（日历数据本身已全国统一，城市差异不在此处）。

### 5.3 workbench 口径层：北京新建一套「任务→日期类型」

- `HolidayService` 新增：
  - `resolveCityCode(String branchCode)`：branchCode ∈ Apollo 北京分公司码集合（如 `workbench.calendar.beijing.branchCodes`）→ `110000`，否则 `0`。改配置即时生效。
  - `isBeijing(cityCode)`：`110000` 判定。
  - `beijingIndicatorHolidayMap`：新建 `Map<String, Integer>`，与现有 `indicatorHolidayMap` 同 key 维度（任务/指标名）→ 北京口径的 skipBitmask。**数据源另起一套（原套是圣都的）**，清单由业务提供（待确认 2/6）。建议 Apollo JSON（如 `{指标名: [日期类型...]}`，启动/刷新时转成 bitmask 求和），改配置不改代码。
- 现有 `indicatorHolidayMap`（全国/圣都那套）**不动**，作为非北京及北京表缺项时的回退。
- ⚠️ 查表未命中（`beijingIndicatorHolidayMap` 无该任务名）→ error 日志 + 回退 `indicatorHolidayMap`，不要直接 null 退化（现有 `skipBitmask` 为 int，null 拆箱会 NPE）。

### 5.4 考核链：解析 branchCode → 选北京口径

**范围（2026-12-16 定稿）**：考核只算 mode 7（排程项目），北京非排程项目考核由 starlord 算、workbench 不广播（闸门③）→ **零 mode 判定**，判定只剩 `branchCode ∈ 北京分公司码集合`。考核算法（`RuleUnit`/`TimeProcessor`/底线锁）零改动——输入仍是 `Map<LocalDateTime,Integer>`。

```
branchCode ──resolveCityCode──▶ cityCode（110000=北京 / 0=全国）
                                 └─ 选「任务→日期类型」map：beijingIndicatorHolidayMap / indicatorHolidayMap
```

**改动① 解析 cityCode**——`EvalScheduleOrderService.doScheduleEval:177`（唯一必改位置）

- 不再改日历加载（`getRecentCalendar()` 保持无参）。
- branchCode 来源（2026-12-29 实查修正）：`ScheduleAllNode.projectOrderMap` 是 `Map<Long, IndicatorProjectOrder>`，key 是 `IndicatorProjectOrder::getId`（`IndicatorScheduleDAGService:617-618`），**不是** String 的 projectOrderId；原方案示例 `.get(scheduleAllNode.getProjectOrderId())` 取不到（恒为 null）。正确来源按优先级：
  1. `scheduleAllNode.getBaseDataContext().getProjectOrderDto().getHouseDetail().getBranchOfficeCode()`（`BaseDataContext` 在 `getScheduleTimeTrack:654` 挂上；dataNodeList 为空时提前 return，可能为 null，需判空）；
  2. `scheduleAllNode.getProjectOrderMap().values()` 任一 `IndicatorProjectOrder.getBranchCode()`；
  3. `scheduleAllNode.getOrderMap().values()` 任一 `IndicatorOrder.getBranchCode()`。
- 都取不到 → null → cityCode=0 全国口径（兜底 + warn 日志）。
- 解析一次、随 `figureNode/figureCore` 形参传入（签名 +1；调用链 4 处：`dealOrderNode` / `dealDispatchNode` / `figureNode` / `figureCore`）。

**改动② 口径层二级查表**——`EvalScheduleOrderService.figureCore:438-441`

```java
// 现状：全国一张静态表
int skipBitmask = HolidayService.CALENDAR_DAY_BITMASK;
if (HolidayService.WORK_DAYS.equals(calculateTime.getScheduleRule().getTimeType())) {
    skipBitmask = HolidayService.indicatorHolidayMap.get(figureNode.getName());
}
// 改为：城市 × 任务类型 二级查表（cityCode 随形参传入；查不到优先回退全国表）
int skipBitmask = HolidayService.CALENDAR_DAY_BITMASK;
if (HolidayService.WORK_DAYS.equals(calculateTime.getScheduleRule().getTimeType())) {
    skipBitmask = HolidayService.isBeijing(cityCode)
            ? HolidayService.beijingIndicatorHolidayMap.getOrDefault(figureNode.getName(),
                    HolidayService.indicatorHolidayMap.get(figureNode.getName()))
            : HolidayService.indicatorHolidayMap.get(figureNode.getName());
}
```

- `containsKey` 的 error 日志（`:435-437`）也跟着城市口径走。
- `beijingIndicatorHolidayMap` 未定内容前先建挂点（为空 → 自然回退全国表），不阻塞代码落地。

**不改与待定**

| 位置 | 处理 | 原因 |
|---|---|---|
| 旧模型 `EvalOrderService.doEval:393` | 不改 | mode 7 全走新模型；北京非排程项目考核由 starlord 算（闸门③） |
| 报表 `IndicatorOrderQueryService:162` | 待定二选一 | 报表「剩余工作日」用全国口径（`indicatorHolidayMap`）会与北京 deadline 分裂：接受仅展示值 / 报表也按 branchCode 选口径（并行流 → `ConcurrentHashMap`） |
| 后门 `ToolController:127 figureFactDays` | 加可选 `cityCode` | 人工验证北京口径（`:111/:119` 的缓存 delete/get 不加参——日历数据全国一份） |
| `HolidayService.figureAssessmentTime` / `queryAssessmentTime` API（`IndicatorConfigQueryController:125`） | 见 §5.6 变体 / 待确认 5 | 现签名 `startTime,timeType,interval,holidayType`，无任何维度参数；后端唯一程序化调用方是 starlord `plusDuration:994/:999` |

- `branchCode` 为空 → cityCode=0 → 全国口径，行为与现状完全一致（兜底）。
- 汰换缓冲 `adjustExpectTimeForReplacement`（`:219/:293`）用同一份日历 + `CALENDAR_DAY_BITMASK`（自然日），不受口径层影响。

### 5.5 后门接口与 SOP 更新

- `GET /api/init/holiday/figureFactDays` 加可选 `cityCode`（验证北京口径用）。
- `POST /api/holidayCache/delete`、`POST /api/holidayCache/get` **不加参**（日历数据全国一份，缓存无城市维度）。
- [[13.考核/考核改日历SOP（上游改表×删缓存×刷数×验证）]] 增补北京口径说明：北京口径变更（Apollo 北京任务→日期类型配置）→ 刷北京单 → `figureFactDays?cityCode=110000` 验证。

### 5.6 方案变体：连带 Mode 5（北京2.5过渡期）+ 补齐任务类型拆分

**动机**：Mode 5 是北京存量项目（2.5 过渡期、非排程），考核时间由 starlord 计算同步（闸门③）。现状 Mode 5 的假期处理**没有任务类型维度**——mode 6 有（Apollo 列表默认 `6_60`，作业节点跳周末），mode 5 没接；starlord 注释自认「后期需要统一工期和特殊节假日规则」。本变体把两件事绑定（Mode 5 接入北京口径 + 任务类型拆分补齐）：同一条 starlord 链路，一次评审一次上线，Mode 5 不用改第二遍。

**现状（实查 2026-12-17）**：

| 事实 | 位置 |
|---|---|
| Mode 5 不进 switchTime 分支 → `calDuration` → 上游 `queryDateAfterDayIncludeSkipDates`（全国日历、无任务类型拆分） | starlord `EstimatedTimeV2ServiceImpl.plusDuration:982`（分支只含生都 + mode 6） |
| 拆分机制已存在：`taskType_nodeType` ∈ Apollo 列表 → 法定+周末档，否则集团假期档 | starlord `buildHolidayType:1029-1036`，Apollo `calculate.estimated.holiday.time.type`（默认 `6_60`，无 mode 5 条目） |
| workbench API 已有两档假期口径（八合一任务 ORIGIN_NORMAL / 八合一特殊任务 ORIGIN_SPECIAL），无城市参数 | workbench `IndicatorConfigQueryController:125` |

**改动**（相对主方案新增，starlord + workbench API 层）：

```java
// ① starlord plusDuration:982 分支加 Mode 5 → Mode 5 也走工作日 + 任务类型拆分
if (switchTime && (Objects.equals(projectOrderDetailBO.getBusinessModel(), BusinessModelEnum.SHENG_DU.getCode())
        || Objects.equals(taskDispatch.getMode(), ModeEnum.HOME2_5_MANPOWER.getValue())
        || Objects.equals(taskDispatch.getMode(), ModeEnum.HOME2_5.getValue()))) {   // ★新增
    int holidayType = this.buildHolidayType(taskDispatch, taskDispatchNode);
    estimatedTime = scmWorkbenchManager.queryAssessmentTime(estimatedTime, type, day, holidayType); // ★签名 +cityCode
}
```

- ② Apollo `calculate.estimated.holiday.time.type` 补 mode 5 条目（如 `6_60,5_60`）——拆分落地在配置层，零代码
- ③ workbench `queryAssessmentTime`（`IndicatorConfigQueryApi:95` / `IndicatorConfigQueryController:125`）加可选 `cityCode`（starlord 传 `taskDispatch.gbCode`，全链唯一现成城市字段）→ 内部复用 §5.3 `resolveCityCode` 同族映射，北京 Mode 5 走北京口径（`beijingIndicatorHolidayMap`）；不传 = 全国口径，向后兼容
- ④ 汰换兜底（`plusDuration:999` 同分支）同步改

**为什么这么改**：拆分与工作日的机制在 starlord `buildHolidayType` + workbench API 都已存在，Mode 5 只需「接线」而非新造——加一个分支条件 + 补 Apollo 条目 + API 扩一个参数。上游日历本次不动（全国一份），Mode 5 要接入北京口径只能走 workbench `queryAssessmentTime` 这条路（走 `calDuration` 的上游链没有城市维度、也不会有）。

**代价/风险**：

| # | 风险 | 等级 | 缓解 |
|---|---|---|---|
| 1 | Mode 5 是北京存量项目，切换后考核/预计时间口径全量变化 | 🔴 高 | `calculate.estimated.time.switch`（默认 true）就是开关，回滚改 Apollo 即时生效；切换前新旧口径对账跑数 |
| 2 | Mode 5 过渡期是否快退出（切 mode 6/7）——退出则这笔债不用还 | 🟡 中 | 先确认 Mode 5 存量与退出节奏（待确认 9），再定是否连带 |
| 3 | 生都 businessModel 与 Mode 5 同分支，行为面扩大 | 🟡 中 | 新增条件只对 mode 5 生效，生都路径零变化 |

## 6、改动清单

| # | 系统 | 文件 / 资源 | 改动 |
|---|---|---|---|
| 1 | workbench | `HolidayService` | 新增 `resolveCityCode(branchCode)` + `isBeijing(cityCode)` + `beijingIndicatorHolidayMap`（新建北京口径，来源见 §5.3）；现有 `indicatorHolidayMap` 不动；**日历数据链路/getRecentCalendar/缓存 key 不改** |
| 2 | workbench | `EvalScheduleOrderService` | `doScheduleEval:177` 解析 branchCode → cityCode（来源按 §5.4，修正原 `projectOrderMap.get(projectOrderId)` 取不到的问题）；`figureCore:438-441` 口径层二级查表（cityCode 随形参传入，4 处签名）；旧模型不改、报表待定（§5.4） |
| 3 | workbench | `ToolController` | `figureFactDays`（:127）加可选 `cityCode`（验证北京口径用）；缓存 delete/get 不加参 |
| 4 | workbench | Apollo | 新增 `workbench.calendar.beijing.branchCodes`（北京分公司码集合）；新增北京「任务→日期类型」配置（喂 `beijingIndicatorHolidayMap`，清单/形式待确认 2/6） |
| 5 | vault | 改日历 SOP + 时间计算文档 | 补城市口径说明 |
| — | 上游 artisan-construction | — | **零改动**（原 6 项上游改动作废：DDL/数据/Feign/Service/JVM 缓存/升 jar） |

## 7、发版顺序与兼容

1. **workbench 单侧上线**：代码改动 + Apollo 配置（北京分公司码集合先空 = 全国行为，验证无回归）。
2. **灰度**：配置北京分公司码集合 + 北京任务→日期类型 → 观察北京单结果与对账 → 全量。
3. **回滚**：Apollo 集合清空即回全国口径；无需清缓存/刷数据（日历数据未动）。
4. **存量重算**：北京口径是计算输入，配好/切换后**不会自动重算**（系统无级联重算）→ 按刷数 SOP 重算受影响范围。

## 8、风险评估

| # | 风险 | 等级 | 缓解 |
|---|---|---|---|
| 1 | 北京口径表缺项（任务名对不上）→ `beijingIndicatorHolidayMap.get()` 为 null → `skipBitmask` 拆箱 NPE 或静默退化 | 🔴 高 | 查表 `containsKey` + error 日志 + 回退全国表（§5.4 代码已含 getOrDefault）；上线前用 `figureFactDays?cityCode=110000` 对已知日期核对 |
| 2 | 北京单 branchCode 取不到 / Apollo 集合漏配 → 静默用全国口径 | 🟡 中 | `resolveCityCode` error 日志；上线首周对账北京单；后续可加告警 |
| 3 | 北京「任务→日期类型」映射配错（跳的假不对） | 🟡 中 | 业务清单评审；Apollo 改动留档；`figureFactDays` 人工核对已知日期 |
| 4 | 北京口径未配期间（先挂点）| 🟡 中 | 回退全国表 + 日志，先在灰度环境配好再上量 |
| 5 | starlord 材料任务预计时间逐单走 `queryAssessmentTime` 回调（圣都/家装 2.5 用工模式），拿全国口径 → 北京项目预计时间与考核 deadline 分裂 | 🟡 中 | 后端唯一调用方实锤为 starlord（`plusDuration:994/999`，逐单）；向 starlord 确认北京项目（被窝等）是否命中这两个模式；命中则 API 扩 cityCode（starlord 手里有 `taskDispatch.gbCode` 可传）或接受分裂（§9.5） |
| 6 | 报表「剩余工作日」实时算展示值用全国口径，北京考核 deadline 与展示口径分裂 | 🟡 中 | §5.4 两选项：接受（仅展示值）或报表按 branchCode 选口径；上线前与业务定 |
| 7 | 上游若将来新增日历类型枚举 → A5 全局 NPE | 🟡 中 | 现有 `typeBitmaskMap.get(type)` → null 拆箱 NPE；升 jar 时核对枚举，先加 `getOrDefault(type,0)` 防御（与本次改动无关，属存量风险） |

> 随上游方案作废已消失的风险：上游工期 JVM 内存缓存被北京行污染（原风险 1）、merge 顺序错（原风险 3）、缓存 key 城市段孤儿缓存（原风险 5）。

## 9、待确认问题（需求）

1. **北京分公司码集合**内容（哪些分公司算北京：被窝、北京大宅等？）——Apollo 配置的来源。
2. **北京「任务 → 日期类型」清单**（替代原「北京差异行清单」）：哪些任务/指标、各自跳哪些日期类型（类型列表或 bitmask）、谁提供、谁维护；现有那套（圣都）作对照。
3. ~~工期系统是否需要北京日历~~ → **已定（2026-12-29）**：上游日历不动，工期维持全国口径，无需改动。
4. ~~上游 DDL / 接口改动排期与对接人~~ → **已作废**（上游不改）。
5. **starlord 预计时间路径是否需要北京口径**：`queryAssessmentTime` 回调无城市参数（全国口径），`calDuration` 回调走上游工期（也是全国口径）——北京项目若走 switchTime 分支（生都/家装 2.5 用工模式），预计时间与考核 deadline 会用两套口径（实查：后端唯一调用方是 starlord `plusDuration` 逐单计算，"AI 配置 check"无后端调用方）。另外：starlord 的 `taskDispatch.gbCode` / `n_holiday_cfg.gbCode` 是**全链路唯一的现成城市字段**，workbench 的 branchCode→cityCode 映射可向 starlord 要权威表，而不是拍脑袋配 Apollo。
   - **starlord master 实查（2026-12-16，结合 [[10.项目整理/Model=5、6、7 业务模式影响哪些]]）**：预计时间吃三份日历：① 自有供应商请假日历 `n_holiday_cfg`（`getSkipDates:570-607`，按材料+供应商+mdm+模式+节点查，**`gbCode` 城市过滤被注释 :590** → 请假区间全局命中）；② workbench `queryAssessmentTime`（仅生都业务模型 / mode=6，`switchTime`=Apollo `calculate.estimated.time.switch` **默认 true**）；③ 上游 `queryDateAfterDayIncludeSkipDates`（其余模式，无城市参数）。**Mode 业务含义**：5=北京 2.5 过渡期（八合一老配置聚合，mode 1 被窝是更老的北京模式）；6=**全国 2.5 用工管理**；7=**排程材料配置**（排程城市专用，**starlord 不独立算预计时间**）。**北京项目预计时间路径取决于 mode**：mode 1/5 → ③ 上游（全国）；mode 6 → ② workbench（全国）——若北京 2.5 过渡完切全国用工，此路激活；mode 7 → starlord 不算，时间来自排程系统。**starlord 改不改的三个答案**：a) 北京现在/将来走哪个 mode；b) 工期/预计时间要不要北京口径；c) 供应商请假要按城市差异 → 放开 :590 注释按 gbCode 过滤（独立小改，与考核日历无关）。a/b/c 都不需要 → **starlord 零改动**。
6. **北京「任务类型 → 日期类型」规则矩阵**（本次核心待确认）：北京新起的那套口径——哪些任务/指标对应哪些日期类型（三套引擎对应三张表：workbench `indicatorHolidayMap` 指标名五档 / starlord `taskType_nodeType` Apollo 列表 / 上游项目级 `holidayWork` 8 档）；「任务类型」的维度口径——workbench 指标名 / starlord taskType_nodeType / 排程节点 / 业务任务大类。
7. **北京是否有全国枚举之外的新日期类型**（如两会等）——有则 A5 风险升级：枚举扩展 + 口径 bitmask 处都要动，且上游 jar 升级窗口要提前对齐。
8. **报表口径一致性**（§5.4 待定项）：北京项目报表「剩余工作日」接受全国口径展示（仅展示值），还是报表也按 branchCode 选口径。
9. **Mode 5 连带改造**（§5.6 变体）：a) Mode 5 存量多少、过渡期何时退出（切 mode 6/7）——决定这笔债值不值得还；b) 业务是否接受 Mode 5 考核时间口径切换（连带改即全量变口径）；c) starlord 侧改动排期与对接人（本变体动 starlord，主方案不动）。

## 10、Check List

- [ ] Apollo 北京分公司码集合 + 北京「任务→日期类型」配置（先空后填）
- [ ] `HolidayService`：`resolveCityCode` / `isBeijing` / `beijingIndicatorHolidayMap` 挂点（查表缺项回退全国 + error 日志）
- [ ] `EvalScheduleOrderService`：branchCode 解析（按 §5.4 正确来源，修正 projectOrderMap 取值）+ `figureCore` 二级查表（cityCode 形参穿透）
- [ ] `ToolController.figureFactDays` 加可选 `cityCode`
- [ ] 单测：同任务 北京/全国 两套口径；branchCode 缺失兜底全国；北京表缺项回退全国
- [ ] `figureFactDays?cityCode=110000` 人工核对已知日期
- [ ] 灰度北京单结果对账，确认广播与下游
- [ ] SOP / 时间计算文档补城市口径
- [ ] 评审记录回填本文

## 变更记录

- 2026-12-16：初版（上游加 city_code/北京差异行/Feign 加 city 参数 + 工期 JVM 缓存过滤）。
- 2026-12-29：**用户澄清**——上游日历不做修改，直接沿用原来的；只为北京新起一套「每个任务对应的日期类型」口径（原套是圣都的）。删除上游 §5.1–§5.3 及对应风险；workbench 侧重写为「口径层城市化」（§5.3/§5.4）；修正 branchCode 取值来源（`projectOrderMap` 的 key 是 Long id，不是 projectOrderId）。
- 2026-12-30：**实现落地口径变更（以代码为准）**——判定字段由 `branchCode ∈ Apollo 北京分公司码集合` 改为项目 `gbCode`（`OrderHouseDetailDto.gbCode == 110000`），删除分公司名单配置与解析；北京 36 项映射（14 项与全国有差异）直接落 `HolidayService` 代码常量。需求档案/最新口径/验证状态见 [[00.需求/北京日历/北京日历-需求总览]]，接口影响见 [[scm-workbench-北京独立日历-对外接口影响说明]]。
