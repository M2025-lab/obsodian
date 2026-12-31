---
source: tech-design
date: 2026-12-30
updated: 2026-12-30
system: scm-workbench
type: 测试数据准备清单
---

# 北京日历需求 · 测试数据准备清单（测试库实查结果）

> 来源：直连测试库 `10.228.1.254:31249`（`application-test.properties` 的 `SCM_MYSQL_MASTER_*`），只读查询。
> 实查时间：2026-12-30。项目号均为测试库真实存在数据。

---

## 1. 关键结论（先读）

1. **`gbCode` 的权威来源是项目中心 RPC `ProjectOrderDto.houseDetail.gbCode`，本库无法可靠坐实**：
   - 本库雪花项目 ID 对应的是 `scm_order.super_order.project_code`（字符串），不是 `project_order_id`（bigint 内部 ID）。
   - 但 `super_order` 中**同一个 `project_code` 可对应多条不同 `gb_code` 的订单**（例如 `826081018000003590` 的 `gb_code` 为 `310000`、`''`、`110000` 三种），因此不能仅凭「`gb_code=110000` 命中」判定项目属于北京。
   - 唯一可靠的交叉证据是 `indicator_project_order.qvyv='北京'` + `branch_code='V201601528'`（`dic_branch_company` = 北京被窝装饰有限公司）+ `super_order.gb_code` 唯一为 `110000`。下表 4 个样本三者一致。
   - **最终 `gbCode` 仍需调接口时从日志 `cityCode` 或项目中心确认。**

2. **排程开关当前主要放开了重庆/成都**：`schedule_project` 白名单（5112 个项目）∩ `indicator_project_order` 只有 4 个、全是重庆；2026-12 真实跑过排程考核 (`indicator_task_dispatch_node`) 的项目也全是重庆/成都，没有北京项目。而 `POST /api/refresh/eval/schedule/projectOrder` 重算条件是 `isScheduleProject(projectOrderId) || edarStarlordRpc.queryProjectInScheduleSwitch(projectOrderId)`，因此北京样本能否触发重算取决于外部 RPC 排程开关是否放开。

3. **测试环境服务当前不可用**：探测 `scm-workbench.zhangchengkui004.ttb.test.ke.com` 与 `scm-workbench.liuwenqiang015.ttb.test.ke.com` 均返回 502 / 超时，说明应用尚未部署，E01–E07 的接口验证暂无法执行。

---

## 2. 推荐样本（测试库真实项目号）

### A. 北京样本（4 个，三重证据一致：`qvyv=北京` + `branch_code=V201601528` + `super_order.gb_code` 唯一 `110000`）

| project_order_id | 排程考核记录数 | 现有考核时间 | 证据 SQL 命中 |
|---|---|---|---|
| `826030315000004904` | 92 | 2026-06-01 | qvyv=北京, V201601528, gb_code=110000（唯一） |
| `826052514000004100` | 25 | 2026-05-27 | 同上 |
| `826052715000003707` | 24 | 2026-05-29 | 同上 |
| `826061214000004023` | 44 | 2026-06-22 | 同上 |

> 这 4 个是测试库里**真实跑过排程考核**且区域证据最干净的北京项目，优先用它们。

### B. 非北京对照（真实排程考核、数据量大、跨周末/节假日明显）

| project_order_id | qvyv | branch_code | 考核区间 | 记录数 |
|---|---|---|---|---|
| `826012222000000051` | 重庆 | `V201800236` | 2026-12-03 ~ 2026-12-29 | 6360 |
| `826122516000002623` | 重庆 | `V201800236` | 2026-12-25 ~ 2027-07-17 | 6210 |
| `826110618000004017` | 成都 | `V2021034277` | 2026-12-01 ~ 2026-12-02 | 1656 |

> 重庆/成都项目排程开关已放开，可直接触发重算，适合做「全国口径对照」与「重算链路是否通」的验证。

### C. 缺 gbCode 样本
本库 106 个 `super_order.gb_code` 为空/0 的项目有排程考核记录（如 `826010814000002417`、`826030215000001076`），但同样受限制 1 影响（一个项目可能混有非空 gb_code 订单），只能作为候选；实际触发重算时以日志 `未获取到项目gbCode` warn 为准。

---

## 3. 核对 SQL（可直接复跑）

```sql
-- 北京样本（4 个）：qvyv + branch_code + 排程考核记录
SELECT n.project_order_id, i.qvyv, i.branch_code,
       MIN(n.assessment_start_time), MAX(n.assessment_end_time), COUNT(*)
FROM scm_workbench.indicator_task_dispatch_node n
JOIN scm_workbench.indicator_project_order i
  ON i.project_order_id = n.project_order_id AND i.is_delete = 0
WHERE n.is_delete = 0 AND i.qvyv = '北京' AND n.assessment_end_time > '2000-01-01'
GROUP BY n.project_order_id, i.qvyv, i.branch_code;

-- 核对某项目 super_order 的 gb_code 是否唯一
SELECT DISTINCT project_code, gb_code, city, city_code
FROM scm_order.super_order WHERE project_code = '826030315000004904';
-- 预期唯一：('826030315000004904', '110000', '市辖区', '110100')

-- 北京被窝装饰分公司字典
SELECT * FROM scm_workbench.dic_branch_company WHERE branch_company_code = 'V201601528';
-- 预期：(130, 'V201601528', '北京被窝装饰有限公司', '北京', '京沪')
```

---

## 4. 日历数据（已就绪）

`indicator_holiday` 表有 2026 年数据（元旦、周末等，`holiday_year=2026`）。运行时日历走上游 RPC `constructionScheduleRpcService.getCalendar(year)`（`HolidayService.java:223-246`，Redis key 形如 `202420262027_holiday_`），执行前置刷新确认：

```bash
curl -X POST "http://scm-workbench.pandi.ttb.test.ke.com/api/holidayCache/delete"
curl -X POST "http://scm-workbench.pandi.ttb.test.ke.com/api/holidayCache/get"
```
`get` 返回非空 JSON 即就绪。

---

## 5. 待服务部署后执行的验证命令

```bash
# 1) 刷新日历缓存
curl -X POST "http://scm-workbench.pandi.ttb.test.ke.com/api/holidayCache/delete"
curl -X POST "http://scm-workbench.pandi.ttb.test.ke.com/api/holidayCache/get"

# 2) 触发北京样本 + 非北京对照重算（注意限制 2：北京样本可能需先开排程开关）
curl -X POST "http://scm-workbench.pandi.ttb.test.ke.com/api/refresh/eval/schedule/projectOrder" \
  -H "Content-Type: application/json" \
  -d '["826030315000004904","826012222000000051"]'

# 3) 查考核结果对比
curl "http://scm-workbench.pandi.ttb.test.ke.com/api/tool/projectAssessment?projectOrderId=826030315000004904"
curl "http://scm-workbench.pandi.ttb.test.ke.com/api/tool/projectAssessment?projectOrderId=826012222000000051"

# 4) figureFactDays 兼容性回归（2026-06-05 周五 ~ 06-09 周二，跨周末）
curl "http://scm-workbench.pandi.ttb.test.ke.com/api/init/holiday/figureFactDays?startTime=2026-06-05%2000:00:00&endTime=2026-06-09%2000:00:00&timeType=2&holidayType=1"
curl "http://scm-workbench.pandi.ttb.test.ke.com/api/init/holiday/figureFactDays?startTime=2026-06-05%2000:00:00&endTime=2026-06-09%2000:00:00&timeType=2&holidayType=1&cityCode=110000"
```

---

## 6. 结论与阻塞点

测试库已给出可用样本（北京 4 个 + 非北京 3 个 + 2026 日历数据），但**接口验证仍被两点阻塞**：

1. **测试环境服务未部署**（502 / 超时）——需先部署含 `435f93002` 的分支。
2. **北京样本排程开关未放开**（`schedule_project` 白名单无北京项目）——需 edar-starlord 侧打开北京样本项目的 `queryProjectInScheduleSwitch`，才能触发 `/api/refresh/eval/schedule/projectOrder`。
3. **北京样本 `gbCode=110000` 的最终确认**以接口运行时日志 `cityCode` 为准（本库 `super_order` 一项目多订单混杂，仅作交叉参考）。

部署完成并放开排程开关后，即可用第 5 节命令跑完 E01–E07；当前北京口径正确性由 28/28 通过的单元测试保障。

---

## 7. 2026-12-31 补载体实测（样本 826102017000003651）

### 7.1 原缺口
- 该样本 `indicator_order` 0 条；`fulfillment_task` 31 条全是 task_type 27/29（无 task_type=6 下单服务任务）；`schedule_project` 白名单无它 → `refreshEvalScheduleProjectOrder` 进不去计算（返回 2000 但 0 落库）。

### 7.2 已写入的测试数据（scm_workbench，可回滚）

| 表 | 条数 | id | 说明 |
|---|---|---|---|
| `schedule_project` | 1（+2 备选） | 5162（651）、5163（428）、5164（2379） | 走 `isScheduleProject` 白名单路径打开排程开关 |
| `indicator_order` | 4 | 78551~78554 | order_no `0120261031180000001~004`；覆盖模板 2351 的 3 个品类：地板（dt0 仓库 360123010001、dt1 代销直送 5001603）、集成吊顶（dt1 5001809）、定制柜-套外（dt1 500007） |
| `fulfillment_task` | 4 | 342230~342233 | task_type=6 下单服务任务（order_no `FT2026102018000001~004`），对齐上面 4 组品类+delivery，供 `initOrderNode` 的 `existsMap` 匹配 |

### 7.3 重算结果（`POST /api/refresh/eval/schedule/projectOrder` → 2000）

- `indicator_order` 78551（地板/仓库配送 360123010001）`base_eval_result` 写入 **通知送货**：`expectStartTime/expectCompTime = 2026-10-30 23:59:59`，`matchStartNode=70004`（开工交底），`interval=0`，`endNode=013009002000_3030`，`realFlag=1`。
- 其余 3 条 indicator_order 暂无结果；`indicator_task_dispatch_node` 仍 0 条（样本在 starlord 仅有 task_type=4 下单任务，缺用工任务载体）。
- 未出结果原因（按引用代码）：
  - 从 00004 之后，集成吊顶的 通知复尺 需要 dispatch（复尺 taskType=3）载体，而 starlord `task_dispatch` 只有 task_type=4（ORDER 下单 14 条），`DISPATCH_NODE_TASK_TYPES`（1/10/3/11/9/6）无命中；
  - 「送达」需要上一节点（通知送货）的时间轨迹（OMS/OFC 事件），pandi 环境该样本无此轨迹数据；
  - 后续若要补更多节点：往 starlord 库（m10666 …/starlord）造 task_dispatch(task_type∈{3,6,9,10,11,1})+task_dispatch_node，或补 OMS/OFC 事件时间。

### 7.4 回滚 SQL

```sql
DELETE FROM scm_workbench.schedule_project WHERE id IN (5162,5163,5164);
DELETE FROM scm_workbench.indicator_order WHERE id IN (78551,78552,78553,78554);
DELETE FROM scm_workbench.fulfillment_task WHERE id IN (342230,342231,342232,342233);
```

---

## 8. 候选样本全量搜索（2026-12-31）

按《测试数据覆盖矩阵》§5 的缺口，对测试库做了全量双条件（模板规则 + 载体数据）扫描，结论与候选清单见 `scm-workbench-北京独立日历-测试数据覆盖矩阵.md` §7。要点：

- 北京候选 4497 → 有交付流程 2282 → **模板有考核规则只剩 614（19 个模板）** → 有排程数据 345；其余 1668 个模板 rule=0，重算空转。
- 无需造数可直接用的样本：`826082814000002413`（下单/接单/备货/送达）、`826061214000004023` / `826092416000004968`（通知复尺/复尺/报价变更/下单）、`826030910000000428`（mode7，通知送货/送达/签收）、`826030315000004904`（模板 2137：复尺/通知复尺/测量/通知测量 + 唯一自然日规则）。
- **入仓、预埋件安装、设计类、业主验收、gbCode 缺失边界：0 个天然样本 → 需造数**（位置见覆盖矩阵 §7.5）。
- 修正：§5.1 建议的 2379/4077 模板快照为 1568（仅洗碗机 3 节点），双条件命中 0 类，不能补货单类覆盖。

---

## 9. 2026-12-31 实测造数汇总（样本 826030315000004904，模板 2137）

- 白名单 `schedule_project` id 5167；`indicator_order` 7 条（78561~78567：010 dt0/dt1、002000 dt0/dt1、003000 dt2/dt3、005000 dt2）；starlord 5 条用工任务（10250293171~175，21 节点）→ 重算产出 `indicator_order` 结果 7 条 + `indicator_task_dispatch_node` 16 条（13101~13116）。
- 实测覆盖：修改类型 13/14（缺 报价变更）、未修改类 8/10（缺 通知设计、业主验收 无基础事件定义）。逐条数据见《测试数据覆盖矩阵》§9.5/§9.6 与《接口功能符合性测试报告》§4。
- 回滚 SQL 见覆盖矩阵 §9.5/§9.6 与报告 §4.4/§4.6。

## 10. 非北京（圣都口径）对照样本（2026-12-31）

- 项目 `826012214000003053`（重庆 / `V201800236` / gb 310000 / 模板 2137 / `00004=2026-05-29`），白名单 id 5169，货单 78568~78570；重算后 `通知送货/送达/接单/入仓/签收/复尺` 全部 2026-06-01（圣都口径），与北京项目 04904 的 2026-05-30 形成对照。
- 详见 `scm-workbench-北京独立日历-排程考核口径测试报告.md`。
