---
source: tech-design
date: 2026-12-16
system: scm-workbench / artisan-construction
type: 技术方案 / 日历城市维度
---

# scm-workbench-北京独立日历-技术方案

## 1、背景

交接会（2026-11-02）已知需求 #4「北京工作日特殊规则改造」：**北京的工作日定义和别的城市不一样**，业务已提需求要单独改（当时需求文档未写完）。本次已拍板：**重新给北京拿一套日历**，即考核日历从「全国一份」升级为「全国 + 北京两份」。

## 2、需求理解（本次已确认的四个口径）

| 口径点 | 决定 | 影响 |
|---|---|---|
| 日历「源」放哪 | **上游施工排程加城市维度**（改 `construction_calendar` 表 + 接口），workbench 按城市拉取 | 跨团队改动，需上游配合排期 |
| 差异形态 | **口径级**：日期集合一样，差异在「哪些天打什么标」（跳的假不同），不是新增/删除日期 | 北京行只存与全国不同的日期即可（增量覆盖） |
| 任务类型维度（2026-12-16 补） | **节假日规则按任务类型分档**：同一城市内，不同任务类型跳的假不同（作业类跳周末+法定假、非作业类只跳集团假期——三套引擎均已存在此机制，本次是加城市条件） | 口径选择层升级为 **(城市 × 任务类型) → skipBitmask**；日历数据保持城市一维，除非北京出现全国没有的新日期类型 |
| 扩展性 | **只北京**，不做通用多城市框架 | 城市标识用固定映射（北京分公司码集合 → cityCode=110000），不建城市字典表 |
| 影响范围 | **仅考核**（2026-12-16 确认：考核本身只算 mode 7 排程项目，北京非排程项目考核由 starlord 计算、workbench 不广播——广播闸门③）；工期系统维持全国日历不变 | 上游工期用的 JVM 内存日历必须过滤掉北京行（见 5.3，本方案最高危点之一） |

## 3、现状（2026-12-16 实查代码核实）

整条日历链路**从头到尾没有城市维度**：

| 层 | 现状 | 位置 |
|---|---|---|
| 源头表 | `construction_calendar` 一行一天，字段 date/type/calendar_type/year/month/day/national_type，**无城市列**；骨架由 `CalendarCreatorUtil.createCalender(year)` 生成，节假日标在骨架上补打 | artisan-construction `dao/.../mapper/ConstructionCalendarMapper.xml` |
| 上游查询 | `queryCalendarDay(year)` 直查 DB 返回 year-2 ~ year+1 共 4 年，**无 city 参数** | `ConstructionCalendarServiceImpl.java:363-377` |
| 上游工期计算 | `@PostConstruct init()` 全表加载进 JVM 内存 maps，按 date 作 key | `ConstructionCalendarRepositoryImpl.java:74-106` |
| workbench RPC | `getCalendar(year)` → Feign `queryCalendarDay(year)` | `ConstructionScheduleRpcService.java:128` |
| workbench 转换 | `queryCalendarByYear(year)`：DTO → `Map<日期, bitmask>` | `ConstructionScheduleService.java:121-136` |
| workbench 缓存 | Redis JSON，key `{y-2}{y}{y+1}_holiday_`，1h 滑动 TTL | `HolidayService.java:143-169,181-185` |
| 计算加载点 | `getRecentCalendar()` 无参，**每批一次**，批内跨分公司共用同一份日历 | 旧 `EvalOrderService.java:393` / 新 `EvalScheduleOrderService.java:177` / 报表 `IndicatorOrderQueryService.java:162` |
| 单据上的城市 | `IndicatorOrder` / `IndicatorProjectOrder` 均有 `branchCode`（分公司码）；新模型循环内可经 `scheduleAllNode.orderMap/projectOrderMap` 拿到 | dao `domain/IndicatorOrder.java:85` 等 |

口径体系（skipBitmask / `indicatorHolidayMap`）**与城市无关**——本次北京差异全部落在日历数据行上，口径逻辑一行不改。

<!-- TODO: 现状 -->

## 4、设计决策

| 决策点 | 选项 | 结论 |
|---|---|---|
| 源 | A 上游加城市维度 / B workbench 本地覆盖层 / C 口径配置化 | **A**（已拍板；2026-12-16 复核定稿：等上游排期，排程系统日历未核实即关闭、本地覆盖层放弃）。C 只能表达「跳的假不同」不能表达「某天打什么标」，B 造成日历双源口径分裂 |
| 表结构 | 整表复制北京全年行 / **增量覆盖行**（北京行只存与全国不同的日期） | **增量覆盖**：北京行少（预计几十条/年）、维护清晰、全国行零扰动 |
| 城市标识 | 通用城市字典 / **固定映射**（北京分公司码集合 → cityCode=110000） | **固定映射**：只北京，Apollo 配一个分公司码集合即可 |
| 数据差异表达 | workbench 改口径 bitmask / **差异全在日历数据行** | **数据行**（限「某天打标不同」类差异）：北京行按北京口径打标，workbench 的 skipBitmask 逻辑零改动 |
| 任务类型差异表达（2026-12-16 补） | 数据行 / **口径层城市化**（城市×任务类型→bitmask）/ 混合 | **待北京矩阵定**：同一任务类型在北京跳的假与全国不同 → 口径层加城市条件；北京出现全国没有的日期类型 → 枚举扩展（A5）。三套引擎（indicatorHolidayMap / starlord buildHolidayType / 上游 WorkTypeEnum）已有任务类型→口径机制，本次是给它们加城市条件 |

## 5、详细设计

### 5.1 上游：`construction_calendar` 加城市列 + 北京差异行

```sql
ALTER TABLE construction_calendar ADD COLUMN city_code INT NOT NULL DEFAULT 0 COMMENT '0=全国默认,110000=北京';
ALTER TABLE construction_calendar ADD INDEX idx_city_date (city_code, date);
```

- 存量全国行 `city_code=0` 不变；`CalendarCreatorUtil` / `createNewCalendar` 逻辑**不动**（仍只生成全国骨架）。
- 北京差异行：对「北京与全国打标不同」的日期，插入 `city_code=110000` 行（北京口径的 `calendar_type`）。
- 数据维护：新增后台导入/后门（或人工 SQL），每年跟随全国日历更新节奏 + 变更时按 [[考核/考核改日历SOP（上游改表×删缓存×刷数×验证）]] 走生效流程。**维护责任人：上游团队（待确认）**。

### 5.2 上游：`queryCalendarDay` 加 city 参数 + merge

```java
// ConstructionCalendarFeignService（api jar）
@GetMapping("api/construction/calendar/get-calendar-day")
ResultDTO<List<ConstructionCalendarDTO>> queryCalendarDay(@RequestParam("year") Integer year,
                                                          @RequestParam(value = "cityCode", required = false) Integer cityCode);
```

- Service 层查询 `year between y-2..y+1 and city_code in (0, cityCode)`（cityCode 为空时 `in (0)`，行为与现状完全一致——**向后兼容**）。
- **merge 规则钉死：同 date 时北京行覆盖全国行**（先放全国、后放北京，put 覆盖）。实现处：`ConstructionCalendarServiceImpl.queryCalendarDay`。
- DTO 不加字段（date/calendarTypeList/year 不变）——workbench 转换层零适配。

### 5.3 上游：工期 JVM 内存缓存过滤（⚠️ 最高危点）

`ConstructionCalendarRepositoryImpl.init()` 的 `selectByExample` **必须加 `city_code = 0` 过滤**，否则北京行会以相同 date 覆盖全国行进 date-keyed maps，**工期系统全公司工期计算被污染**（考核侧走的是直查 DB 的 `queryCalendarDay`，不受此缓存影响）。工期若未来也要北京日历，另行评审，不在本次范围。

### 5.4 workbench：RPC → Service → HolidayService 城市化

```java
// ConstructionScheduleRpcService.getCalendar(year) → getCalendar(year, cityCode)，透传 Feign 参数
// ConstructionScheduleService.queryCalendarByYear(year) → queryCalendarByYear(year, cityCode)
// HolidayService.getRecentCalendar() → getRecentCalendar(String branchCode)
```

- `HolidayService` 内部做映射与 key 拼接：
  - `resolveCityCode(branchCode)`：branchCode ∈ Apollo「北京分公司码集合」→ `110000`，否则 `0`。集合放 Apollo（如 `workbench.calendar.beijing.branchCodes`），改配置即时生效。
  - 缓存 key：`{y-2}{y}{y+1}_{cityCode}_holiday_`。全国=0 的新 key 与旧 key `{y-2}{y}{y+1}_holiday_` 不同 → 旧缓存成为孤儿，靠 TTL 自然过期（首次上线全国日历多一次 RPC，可接受）。
  - `deleteHolidayCache(cityCode)` / `getHolidayCache(cityCode)` 同步加参。
- **branchCode 为空或不在集合 → cityCode=0 全国日历，行为与现状一致**。⚠️ 新增盲区：北京单 branchCode 取不到/配置漏配 → 静默用全国日历（A2 同族的「配置缺失静默退化」）——`resolveCityCode` 加 error 日志，上线后首周对账北京单结果。

### 5.5 workbench：考核链（新模型）按 branchCode 加载北京日历

**范围（2026-12-16 定稿）**：考核只算 mode 7（排程项目），北京非排程项目考核由 starlord 算、workbench 不广播（闸门③）→ **零 mode 判定**，判定只剩 `branchCode ∈ 北京分公司码集合`。考核算法（`RuleUnit`/`TimeProcessor`/底线锁）零改动——输入仍是 `Map<LocalDateTime,Integer>`，城市差异全部消化在「这张 map 从哪来」。城市判定收敛在 §5.4 的 `resolveCityCode`，解析一次、下游选两次 map：

```
branchCode ──resolveCityCode──▶ cityCode（110000=北京 / 0=全国）
                                 ├─ 改动① 选日历数据 map：北京份 / 全国份 Map<LocalDateTime,Integer>
                                 └─ 改动② 选「任务类型→假期口径」map：北京变体 / 全国 indicatorHolidayMap
```

**改动① 加载点选日历**——`EvalScheduleOrderService.doScheduleEval:177`（唯一必改加载点）

```java
// 现状：无参，全国一份
Map<LocalDateTime, Integer> calendars = holidayService.getRecentCalendar();
// 改为：按项目 branchCode 取对应城市日历（单项目单 branch，取不到走 null 兜底回全国）
Map<LocalDateTime, Integer> calendars = holidayService.getRecentCalendar(
        scheduleAllNode.getProjectOrderMap().get(scheduleAllNode.getProjectOrderId()).getBranchCode());
```

为什么改这里：已核实 `ScheduleAllNode` 一次只承载一个项目单（`projectOrderId` 单值、`projectOrderMap:33`、`IndicatorProjectOrder.branchCode:85`），一次解析即可；`calendars` 参数沿 `dealOrderNode/dealDispatchNode/figureCore` 传递路径不变；旧模型不改（mode 7 全走新模型链——`EvalScheduleOrderService:10` import starlord `ModeEnum`、`:304` 已有 mode=7 判例佐证；北京非排程项目考核由 starlord 算）。

**改动② 口径层北京变体**——`EvalScheduleOrderService.figureCore:438-441`

```java
// 现状：全国一张静态表
int skipBitmask = HolidayService.CALENDAR_DAY_BITMASK;
if (HolidayService.WORK_DAYS.equals(calculateTime.getScheduleRule().getTimeType())) {
    skipBitmask = HolidayService.indicatorHolidayMap.get(figureNode.getName());
}
// 改为：城市 × 任务类型 二级查表；cityCode 在 :177 解析一次，随 figureCore 形参传入（签名 +1）
int skipBitmask = HolidayService.CALENDAR_DAY_BITMASK;
if (HolidayService.WORK_DAYS.equals(calculateTime.getScheduleRule().getTimeType())) {
    skipBitmask = HolidayService.isBeijing(cityCode)
            ? HolidayService.beijingIndicatorHolidayMap.get(figureNode.getName())
            : HolidayService.indicatorHolidayMap.get(figureNode.getName());
}
```

为什么改这里：需求「按任务类型决定节假日」三套引擎都已有全国机制，本次只加城市条件；`beijingIndicatorHolidayMap` 为**新建**北京矩阵（key 维度与内容待确认 6，未定前先建挂点、回退全国表——不阻塞改动①先行）。

**不改与待定**

| 位置 | 处理 | 原因 |
|---|---|---|
| 旧模型 `EvalOrderService.doEval:393` | 不改 | mode 7 全走新模型；北京非排程项目考核由 starlord 算（闸门③） |
| 报表 `IndicatorOrderQueryService:162` | 待定二选一 | 「剩余工作日」实时算展示值用全国日历会与北京 deadline 分裂：接受仅展示值 / 报表也按 branchCode 懒加载（并行流 → `ConcurrentHashMap`） |
| 后门 `ToolController:134` | `figureFactDays/delete/get` 加可选 `cityCode` | 人工验证北京口径 |

- `branchCode` 为空 → cityCode=0 → 全国日历，行为与现状完全一致（兜底）。
- 汰换缓冲 `adjustExpectTimeForReplacement`（新模型）用同一份日历，无额外处理。
- ⚠️ `HolidayService.figureAssessmentTime` 助手 / `queryAssessmentTime` API（`IndicatorConfigQueryController:125`，签名 `startTime,timeType,interval,holidayType`，**无任何维度参数**）。后端全代码库实查（2026-12-16）：**唯一程序化调用方是 starlord**——`ScmWorkbenchManager` → `EstimatedTimeV2ServiceImpl.plusDuration:994/:999`，按 `taskDispatchNode` 所属 projectOrderId **逐单**算材料任务预计时间（switchTime 分支：生都模式 / 家装 2.5 用工模式）；"AI 配置 check"在后端无调用方（若有应为前端页面直调 HTTP）。该路径拿不到分公司/城市，**永远全国口径**——北京项目若命中该分支，starlord 预计时间与考核 deadline 口径分裂（见 §8 风险 7、§9 待确认 5）。

### 5.6 后门接口与 SOP 更新

- `POST /api/holidayCache/delete`、`POST /api/holidayCache/get` 加可选 `cityCode` 参数（缺省 0）。
- `GET /api/init/holiday/figureFactDays` 加可选 `cityCode`（验证北京口径用）。
- [[考核/考核改日历SOP（上游改表×删缓存×刷数×验证）]] 增补城市维度：北京日历变更 → `holidayCache/delete?cityCode=110000` → 刷北京单 → `figureFactDays?...&cityCode=110000` 验证。

### 5.7 方案变体：连带 Mode 5（北京2.5过渡期）+ 补齐任务类型拆分

**动机**：Mode 5 是北京存量项目（2.5 过渡期、非排程），考核时间由 starlord 计算同步（闸门③）。现状 Mode 5 的假期处理**没有任务类型维度**——mode 6 有（Apollo 列表默认 `6_60`，作业节点跳周末），mode 5 没接；starlord 注释自认「后期需要统一工期和特殊节假日规则」。本变体把两件事绑定（Mode 5 纳入北京日历 + 拆分补齐）：同一条 starlord 链路，一次评审一次上线，Mode 5 不用改第二遍。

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
- ③ workbench `queryAssessmentTime`（`IndicatorConfigQueryApi:95` / `IndicatorConfigQueryController:125`）加可选 `cityCode`（starlord 传 `taskDispatch.gbCode`，全链唯一现成城市字段）→ 内部复用 §5.4 `resolveCityCode` 同族映射，北京 Mode 5 用北京日历；不传 = 全国，向后兼容
- ④ 汰换兜底（`plusDuration:999` 同分支）同步改

**为什么这么改**：拆分与工作日的机制在 starlord `buildHolidayType` + workbench API 都已存在，Mode 5 只需「接线」而非新造——加一个分支条件 + 补 Apollo 条目 + API 扩一个参数。若只做其一：拆分是纯 starlord 配置+分支改动；北京日历若不动拆分，则要改上游 calDuration 链（跨团队），成本更高。

**代价/风险**：

| # | 风险 | 等级 | 缓解 |
|---|---|---|---|
| 1 | Mode 5 是北京存量项目，切换后考核/预计时间口径全量变化 | 🔴 高 | `calculate.estimated.time.switch`（默认 true）就是开关，回滚改 Apollo 即时生效；切换前新旧口径对账跑数 |
| 2 | Mode 5 过渡期是否快退出（切 mode 6/7）——退出则这笔债不用还 | 🟡 中 | 先确认 Mode 5 存量与退出节奏（待确认 9），再定是否连带 |
| 3 | 生都 businessModel 与 Mode 5 同分支，行为面扩大 | 🟡 中 | 新增条件只对 mode 5 生效，生都路径零变化 |

<!-- TODO: 详细设计 -->

## 6、改动清单

| # | 系统 | 文件 / 资源 | 改动 |
|---|---|---|---|
| 1 | 上游 | `construction_calendar` DDL | 加 `city_code` 列 + 索引（§5.1） |
| 2 | 上游 | 数据 | 北京差异行（维护责任人待定） |
| 3 | 上游 | `ConstructionCalendarFeignService`（api jar） | `queryCalendarDay` 加可选 `cityCode` |
| 4 | 上游 | `ConstructionCalendarServiceImpl.queryCalendarDay` | 查询加 city 过滤 + 北京覆盖 merge |
| 5 | 上游 | `ConstructionCalendarRepositoryImpl.init` | 全表查询加 `city_code=0` 过滤 |
| 6 | workbench | 升 `artisan-construction-base/api` jar | 拿新 Feign 签名 |
| 7 | workbench | `ConstructionScheduleRpcService` / `ConstructionScheduleService` | 加 cityCode 透传 |
| 8 | workbench | `HolidayService` | `resolveCityCode` + key 加城市段 + delete/get 加参 |
| 9 | workbench | `EvalScheduleOrderService` | 加载点按 branchCode 选日历（:177）+ 口径层城市×任务类型二级查表（figureCore:438-441，cityCode 随形参传入、北京矩阵挂点）；旧模型不改、报表待定（§5.5） |
| 10 | workbench | `ToolController` | 三个后门接口加 `cityCode` 可选参数 |
| 11 | workbench | Apollo | 新增 `workbench.calendar.beijing.branchCodes`；北京任务×节假日矩阵配置（形式随待确认 6） |
| 12 | vault | 改日历 SOP + 时间计算文档 | 补城市维度说明 |

## 7、发版顺序与兼容

1. **上游先行**：DDL + 北京数据准备 + api jar 发版 + service 发版（接口向后兼容，cityCode 不传 = 现状行为）。
2. **workbench 跟进**：升 jar + 代码改动 + Apollo 配置（初期集合为空 = 全国行为，验证无回归）。
3. **灰度**：配置北京分公司码集合 → 观察北京单结果与对账 → 全量。
4. **回滚**：Apollo 集合清空即回全国行为（日历数据差异行不删，无影响）；缓存侧删 key 后重算即可。

## 8、风险评估

| # | 风险 | 等级 | 缓解 |
|---|---|---|---|
| 1 | 上游工期 JVM 内存缓存被北京行污染（date 同 key 覆盖） | 🔴 高 | §5.3 过滤是上游发版的前置验收项；发版后抽查工期计算结果 |
| 2 | 北京单 branchCode 取不到/集合漏配 → 静默用全国日历 | 🟡 中 | `resolveCityCode` error 日志；上线首周对账北京单；后续可加告警 |
| 3 | merge 顺序错（全国覆盖北京）→ 北京日历形同虚设 | 🟡 中 | §5.2 钉死北京优先；上游单测覆盖同 date 两行场景 |
| 4 | 北京差异行打标质量（谁维护、口径对不对） | 🟡 中 | 数据需求文档待业务给；上线前用 `figureFactDays?cityCode=110000` 对已知日期人工核对 |
| 5 | 缓存 key 变更产生孤儿缓存 | 🟢 低 | TTL 自然过期，首次多一次 RPC |
| 6 | 上游若顺带新增日历类型枚举 → A5 全局 NPE | 🟡 中 | 升 jar 时核对枚举与 `typeBitmaskMap`；先加 `getOrDefault(type,0)` 防御 |
| 7 | starlord 材料任务预计时间逐单走 `queryAssessmentTime` 回调（生都/家装 2.5 用工模式），拿全国日历 → 北京项目预计时间与考核 deadline 分裂 | 🟡 中 | 后端唯一调用方实锤为 starlord（`plusDuration:994/999`，逐单）；向 starlord 确认北京项目（被窝等）是否命中这两个模式；命中则 API 扩城市参数（starlord 手里有 projectOrderId/`taskDispatch.gbCode` 可传）或接受分裂（§9.5） |
| 8 | 报表「剩余工作日」实时算展示值用全国日历，北京考核 deadline 与展示口径分裂 | 🟡 中 | §5.5 两选项：接受（仅展示值）或报表按 branchCode 懒加载（改动面 +1 加载点）；上线前与业务定 |

## 9、待确认问题（需求/上游）

1. **北京分公司码集合**内容（哪些分公司算北京：被窝、北京大宅等？）——Apollo 配置的来源。
2. **北京差异行清单**：哪些日期、打什么标，谁提供、谁维护、每年更新节奏。
3. **工期系统是否需要北京日历**（本方案假设不需要，若需要则 5.3 的过滤设计要重新评审）。
4. 上游 DDL / 接口改动的排期与对接人。
5. **starlord 预计时间路径是否需要北京口径**：`queryAssessmentTime` 回调无城市参数（全国口径），`calDuration` 回调走上游工期（也是全国口径）——北京项目若走 switchTime 分支（生都/家装 2.5 用工模式），预计时间与考核 deadline 会用两套日历（实查：后端唯一调用方是 starlord `plusDuration` 逐单计算，"AI 配置 check"无后端调用方）。另外：starlord 的 `taskDispatch.gbCode` / `n_holiday_cfg.gbCode` 是**全链路唯一的现成城市字段**，workbench 的 branchCode→cityCode 映射可向 starlord 要权威表，而不是拍脑袋配 Apollo。
   - **starlord master 实查（2026-12-16，结合 [[10.项目整理/Model=5、6、7 业务模式影响哪些]]）**：本地关键文件与 master 一致（`git diff master` 为空）。预计时间吃三份日历：① 自有供应商请假日历 `n_holiday_cfg`（`getSkipDates:570-607`，按材料+供应商+mdm+模式+节点查，**`gbCode` 城市过滤被注释 :590** → 请假区间全局命中）；② workbench `queryAssessmentTime`（仅生都业务模型 / mode=6，`switchTime`=Apollo `calculate.estimated.time.switch` **默认 true**）；③ 上游 `queryDateAfterDayIncludeSkipDates`（其余模式，无城市参数）。**Mode 业务含义**：5=北京 2.5 过渡期（八合一老配置聚合，mode 1 被窝是更老的北京模式）；6=**全国 2.5 用工管理**（全国推广标准模式，考核时间走 workbench `queryAssessmentTime` 按工作日算）；7=**排程材料配置**（排程城市专用，**starlord 不独立算预计时间**，由排程系统统一调度）。**北京项目预计时间路径取决于 mode**：mode 1/5 → ③ 上游（全国）；mode 6 → ② workbench（全国）——若北京 2.5 过渡完切全国用工，此路激活；mode 7 → starlord 不算，时间来自排程系统。**starlord 改不改的三个答案**：a) 北京现在/将来走哪个 mode（现在大概率 1/5 → 看 b；若切 mode 6 → ② 要加城市参数；若排程城市 mode 7 → 零改动、分裂点全在上游）；b) 工期要北京日历（待确认 3）→ ③ 要加城市参数透传（北京项目 mode 1/5 预计时间全走 ③，**当前决定性问题**）；c) 供应商请假要按城市差异 → 放开 :590 注释按 gbCode 过滤（独立小改，与考核日历无关）。a/b/c 都不需要 → **starlord 零改动**。
6. **北京「任务类型 → 节假日」规则矩阵**（2026-12-16 补的需求维度）：哪些任务类型在北京跳的假与全国不同、差在哪（三套引擎对应三张表：workbench `indicatorHolidayMap` 指标名五档 / starlord `taskType_nodeType` Apollo 列表 / 上游项目级 `holidayWork` 8 档）；「任务类型」的维度口径——workbench 指标名 / starlord taskType_nodeType / 排程节点 / 业务任务大类。
7. **北京是否有全国枚举之外的新日期类型**（如两会等）——有则 A5 风险升级：枚举扩展 + 数据行打标 + 口径 bitmask 三处都要动，且上游 jar 升级窗口要提前对齐。
8. **报表口径一致性**（§5.5 待定项）：北京项目报表「剩余工作日」接受全国日历展示（仅展示值），还是报表也按 branchCode 加载北京日历。
9. **Mode 5 连带改造**（§5.7 变体）：a) Mode 5 存量多少、过渡期何时退出（切 mode 6/7）——决定这笔债值不值得还；b) 业务是否接受 Mode 5 考核时间口径切换（连带改即全量变口径）；c) starlord 侧改动排期与对接人（本变体动 starlord，主方案不动）。

## 10、Check List

- [ ] 上游 DDL + 索引上线，存量数据 `city_code=0` 回填
- [ ] 上游 api jar 发版（Feign 加参）→ workbench 升 jar
- [ ] 上游 service 发版（merge + 内存过滤），单测覆盖「同 date 全国/北京两行 → 北京优先」
- [ ] 工期结果抽查（内存过滤验收）
- [ ] workbench 代码改动 + Apollo 集合配置（先空后填）
- [ ] 北京差异行数据导入，`figureFactDays?cityCode=110000` 人工核对已知日期
- [ ] 灰度北京单结果对账，确认广播与下游
- [ ] SOP / 时间计算文档补城市维度
- [ ] 评审记录回填本文
