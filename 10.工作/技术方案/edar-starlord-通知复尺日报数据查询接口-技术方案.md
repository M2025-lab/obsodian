# edar-starlord-通知复尺日报数据查询接口-技术方案

> 飞书文档：<链接占位，同步后回填>

## 1、背景[必选]

- 消费方：「通知复尺新增日报」脚本 `notify_recheck_ledger.py`，每天 8:30 推送两个企微群；现直连 KE Cloud MySQL DQL 执行 5 条 SQL（S1 明细 / S2 接收总数 / S3 四类判定计数 查 `starlord.material_site_recognize_result`，S4 项目→项目经理 查 `shuttle_order.project_order`，S5 项目经理→工号 查 `ruban.personal_info`），跨库结果在脚本内存拼接
- 问题：脚本强耦合库表与 KE 登录态（cookie 自愈约 120 行）；跨库关联无法复用；S2/S3 与 S1 的口径一致性（均不过滤 `notify_execute_type`）靠人记
- 本期：edar-starlord 新增 **3 个只读后门拉数接口**替代 5 条 SQL，调用方零数据库知识、零 cookie 维护
- 范围：仅 edar-starlord 本工程；脚本侧台账 diff 逻辑不变，仅切换取数通道（4.5）
- 另（推送侧）：脚本推送企微现直连群机器人 webhook（[企微 99110 群机器人](https://developer.work.weixin.qq.com/document/path/99110)：POST `application/json`，`msgtype` 固化在脚本代码里）。本期顺带新增**通用推送后门接口**：curl 地址（robotKey）、内容类型（msgtype）、内容（content）均作接口入参可配置，推送通道同样收敛服务端，脚本零 webhook 维护

## 2、需求理解[必选]

| #    | 需求                           | 口径                                                         |
| ---- | ------------------------------ | ------------------------------------------------------------ |
| 1    | 明细接口（替代 S1）            | 接收时间下界必填（日报固定 `2026-09-18 00:00:00`）、上界可空（空=至当前）；`notifyExecuteType` 可选过滤（日报传 1=一键通知，空=不过滤）；分页；每行附带项目经理展示名（可关） |
| 2    | 汇总接口（替代 S2+S3）         | 合一保证同口径：`totalRecv` 与判定分类计数**均不过滤 `notify_execute_type`**（分母=全量接收，与明细"可通知项"形成对照）；服务端保证分类计数之和+NULL 数 == totalRecv，供调用方自检 |
| 3    | 项目经理映射接口（替代 S4+S5） | 合一因同属一条业务链（projectOrderId → foremanId → userCode），调用方只关心最终 `display=姓名(工号)`；批量入参上限 1000；查不到的进 `missing` |
| 4    | 5 条 SQL 收敛为 3 个接口       | 明细独立：明细持续增长（当前全量接收 3678 条、日报口径 49 条），汇总只要 count，合并会迫使轻量场景拉全量 |
| 5    | 形态                           | POST + JSON 后门拉数，挂既有 BackDoorController（工程惯例：Controller 直连 Dao/Manager 无 Service 层，先例 `/backdoor/resetNodeAndRecognizeByResultTableId`，BackDoorController.java:154-159）；调用方为内网脚本，不新增鉴权 |
| 6    | 通用推送接口                   | 走企微群机器人 webhook（99110）；入参可配三件套：`robotKey`（webhook key，域名固定服务端拼接，零 SSRF 面）、`msgtype`（text/markdown/markdown_v2）、`content`（字符串，服务端按 msgtype 拼 body）；出参透传企微 `errcode/errmsg`，errcode=0 成功 |
| 7    | 剔除测试数据（4.8）            | 两道过滤（`gb_code=666666`、工长名纯中文数字），作用窗口同全链路（`receive_time>=2026-09-18`）；剔除后重算订单集合，明细与后续映射只针对有效订单；汇总保持 SQL 全窗口口径（不剔除，已拍板） |

## 3、现状

### 3.1 识别结果表既有访问链路

```
BackDoorController(:99-100)
        │  已注入 MaterialNotifyTaskAutomationDao(:151)
        │  先例：/backdoor/resetNodeAndRecognizeByResultTableId(:154)
        │        Controller 直连 Dao.selectByEntity(:159)，无 Service 层
        ▼
MaterialNotifyTaskAutomationDao(:10-39)  ──▶  MaterialNotifyTaskAutomationMapper.xml
  ⚠️ 未暴露 countByExample/listByExample        selectByExample(:83, 支持 orderBy+limit)
                                                countByExample(:219)
ext/MaterialNotifyTaskAutomationExtMapper.xml —— 空壳（仅 namespace，可挂手写聚合 SQL）
```

- Model `MaterialNotifyTaskAutomation.java` 字段（本方案用到的）：`id:22`(Long)、`projectOrderId:27`(Long)、`materialCode:32`、`judgeResult:42`(Byte)、`receiveTime:57`(Date)、`notifyExecuteType:72`(Byte)、`aiAdoptionType:77`(Byte)
- 既有查询均走 `(project_order_id, material_code, task_type)` 精确维度（`queryLatestNotifyUnDoneByDimension`，Dao :24，DaoImpl :55 按 500 维度分批 :26/:61-66），**无按 receive_time 范围拉明细/聚合的先例**，本方案新增
- 时间字段序列化惯例：@JsonFormat `yyyy-MM-dd HH:mm:ss` GMT+8（MeasureApply.java:44）

### 3.2 项目经理/工号既有链路（RPC，非跨库 SQL）

> ⚠️ 原设计稿的 S4/S5 跨库 SQL（直查 `shuttle_order.project_order`、`ruban.personal_info`）不可行：本工程不直连这两个库。以代码为准，复用既有 Manager RPC（已确认）。

```
ProjectOrderManagerImpl.getProjectOrders(Set<Long>)(:277)
  ──▶ this.getProjectDetails(:284, 实现 :293)
      Lists.partition 100/批(:295) ──▶ ProjectOrderService.getProjectDetails(:298)
      （shuttle-order-api Feign，注入 :63；异常/失败抛 UtopiaBussinessException :300-306）
  ──▶ ProjectOrderConvert.convert(:287→:23-27)
  ──▶ ProjectOrderDetailBO.foremanId(String, :43) / foremanName(:45)
              │ foremanId 即 ucId
              ▼
RubanManager.getUser(Long ucId)(接口 :13，Impl :69-85，仅单个无批量)
  ──▶ UserCenterFeign.getUser(:73，ruban-api 2.3.4)──▶ UserInfoDTO.userCode(:31)
```

- foreman 工号在现有链路中**无现成拼接展示逻辑**，`姓名(工号)` 拼接为本次新增
- 单查带三层缓存的 `getProjectOrder(Long, Map)`(:254，Redis TTL 120s :269) 可作兜底，批量场景直接用 `getProjectOrders`

### 3.3 码值枚举（以工程枚举为准）

> ⚠️ 原设计稿与工程枚举不一致，以代码为准：`notify_execute_type` 原稿漏 **3=手动通知**（日报过滤传 1 不受影响；明细不过滤时会出该码值，desc 转换需覆盖）。`judge_result`/`ai_adoption_type` 与原稿一致。

| judge_result（NotifyJudgeResultEnum.java） | ai_adoption_type（AiAdoptionTypeEnum.java） | notify_execute_type（NotifyExecuteTypeEnum.java） |
| ------------------------------------------ | ------------------------------------------- | ------------------------------------------------- |
| 1 可通知(:13)                              | 0 未处理(:11)                               | 0 未执行(:15)                                     |
| 2 不可通知(:15)                            | 1 采纳(:12)                                 | 1 一键通知(:17)                                   |
| 3 无法判断(:17)                            | 2 未采纳(:13)                               | 2 自动通知(:19)                                   |
| 4 现场已完成，任务需关闭(:19)              | 3 图片采纳(:14)                             | 3 手动通知(:21)                                   |
|                                            | 4 上门时间采纳(:15)                         |                                                   |

出参 `*_desc` 一律取枚举 desc（如 ai_adoption_type=1 出"采纳"，不再用原稿"图片和上门时间均采纳"）。

### 3.4 企微机器人推送既有链路（通用推送接口的底座）

```
WeChatRobotUtil（servicev2/util，2023-03 既有，全工程 7+ 处调用）
  ├─ sendMarkDownMsg(msg, robotKey)   ─┐
  ├─ sendTextMsg(msg, mentionedList, robotKey)
  └─ postToRobot(requestBody, robotKey) ◀── 底层：OkHttp 5s 超时
         URL 固定拼接 "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=" + robotKey
         Content-Type 固定 application/json；errCode≠0 / HTTP 非成功抛 UtopiaBussinessException
```

- 现状距「通用能力」只差一步：`msgtype` 固化在方法里（markdown/text 两个），地址只收 robotKey（域名固定）
- 本次新增：入参透传 `robotKey + msgtype + content`，复用 `postToRobot`（:52-93），**不改底层发送逻辑**

## 4、详细设计

### 4.1 公共约定与新增类落点

- 包络：`ResultDTO<T>`（com.ke.utopia.common.dto，BackDoorController.java:47），`new ResultDTO<T>().success(data)` / `.fail(msg)`
- 时间格式：入参/出参统一 `yyyy-MM-dd HH:mm:ss` GMT+8（@JsonFormat，仿 MeasureApply.java:44）；原稿的 `since=2026-09-18` 日期格式口径化为 `2026-09-18 00:00:00`
- 原稿 `notify_execute_type=-1 表示不过滤` 口径化为 **null=不过滤**（与工程可选筛选惯例一致）

| 新增                         | 模块                                                         | 说明                                                         |
| ---------------------------- | ------------------------------------------------------------ | ------------------------------------------------------------ |
| RecheckLedgerQueryParam      | dao `com.ke.utopia.model`                                    | 三端点共用入参：`startTime`(必填)/`endTime`(可空)/`notifyExecuteType`(可空)/`withManager`(可空，默认 true)/`pageNum`/`pageSize`/`orderIds`(List\<String\>，foremen 用) |
| MaterialRecognizeResultVO    | dao `com.ke.utopia.model`                                    | 明细出参：`id`/`projectOrderId` Long→String（雪花号超 JS Number.MAX_SAFE_INTEGER，防精度截断）；`receiveTime` @JsonFormat；`receiveDate`=DATE(receiveTime) 由 Controller 截取；`judgeResultDesc`/`aiAdoptionDesc`/`notifyExecuteDesc` 按 3.3 枚举转换；`projectManager` 展示名（4.4 逻辑填充） |
| RecheckSummaryDTO            | dao `com.ke.utopia.model`                                    | 汇总出参（平铺，别名即属性名 resultType 直映）：`totalRecv`/`judgeCnt1`~`judgeCnt4`/`nullCount`/`sumCheck` |
| Ext XML `statByExample` 语句 | dao `resources/mapper/ext/MaterialNotifyTaskAutomationExtMapper.xml` | 既有空壳挂手写聚合 SQL（4.3）；Mapper 接口追加 `statByExample(MaterialNotifyTaskAutomationExample)` 方法签名——命名与传参同 `selectByExample`/`countByExample` 惯例：WHERE 条件由 Example 通用传入，聚合列固定（GROUP BY 聚合超出 Example 表达力故手写，条件片段复用 `Example_Where_Clause`）。4.8 曾尝试删除改 Java 重算，已拍板回退保留：汇总不剔除测试数据 |
| Dao 追加方法                 | dao `MaterialNotifyTaskAutomationDao`(:10-39) + Impl         | 透传 `statByExample`；暴露 `countByExample`/`listByExample`（BaseMapper 既有语句 :219/:83） |
| Controller 3 端点            | web BackDoorController                                       | `/backdoor/recheck/**`（4.2-4.4），复用已注入的 materialNotifyTaskAutomationDao(:151)，新增注入 ProjectOrderManager/RubanManager |
| WechatRobotMsgParam          | web `com.ke.utopia.dto`（同 ProjectSearchParam 包）          | 通用推送入参：`robotKey`(必填)/`msgtype`(必填，text/markdown/markdown_v2)/`content`(必填)，校验见 4.6 |

### 4.2 明细接口 `/backdoor/recheck/tasks`

Controller 内拼 Example（无自定义 SQL）：`receiveTime >= startTime`（必填，缺失 fail）+ `endTime` 非空则 `<=` + `notifyExecuteType` 非空则等值 + `orderByClause("receive_time asc")` + `limitStart/limitSize`；`countByExample` 出 total（total=0 短路不查 rows）。出参 `{total, rows}`。

分页：`pageNum` 默认 1；`pageSize` 默认 2000、上限 5000（调用方为脚本一次性拉全量）。

`withManager=true`（默认）：rows 收集 `projectOrderId` 去重 → 走 4.4 同一链路批量取 `display` → 回填 `projectManager`；`false` 则跳过（省 RPC）。

rows 示例（单条）：

```json
{
  "receiveTime": "2026-10-20 14:32:11",
  "receiveDate": "2026-10-20",
  "projectOrderId": "1059247301893",
  "materialCode": "1020304050607080",
  "id": "8842513667123",
  "judgeResult": 1, "judgeResultDesc": "可通知",
  "aiAdoptionType": 1, "aiAdoptionDesc": "采纳",
  "notifyExecuteType": 1, "notifyExecuteDesc": "一键通知",
  "projectManager": "高武宽(10012345)"
}
```

### 4.3 汇总接口 `/backdoor/recheck/summary`

ext XML 语句 `statByExample`（入参 Example，Controller 只拼时间条件，**不拼 notifyExecuteType 段**——刻意口径，见 2 需求表 #2）：一条 SQL 单行返回，单次往返：

```
totalRecv  = COUNT(*)
judgeCntN  = IFNULL(SUM(judge_result = N), 0)      -- N ∈ 1..4（3.3 枚举全集）
nullCount  = IFNULL(SUM(judge_result IS NULL), 0)
```

`sumCheck` = judgeCnt1..4 之和（Controller 计算后出参）。**契约：`sumCheck + nullCount == totalRecv` 恒成立**（同一 SQL 行内必然），调用方断言不等即告警，防上游脏数据静默污染日报。

> ⚠️ 4.8 澄清：汇总保持本 SQL 全窗口口径（含测试数据，不剔除）——测试数据剔除只作用于明细、订单映射与台账。曾尝试删除 `statByExample` 改 Java 按有效行重算，已拍板回退。

出参示例：

```json
{
  "totalRecv": 3678,
  "judgeCnt1": 1254, "judgeCnt2": 1119, "judgeCnt3": 789, "judgeCnt4": 516,
  "nullCount": 0,
  "sumCheck": 3678
}
```

### 4.4 项目经理映射接口 `/backdoor/recheck/foremen`

入参 `orderIds`（必填，上限 1000，超限 fail）。链路（3.2）：

1. `ProjectOrderManagerImpl.getProjectOrders(Set<Long>)`(:277) 批量取 `ProjectOrderDetailBO`（内部 getProjectDetails :293 按 100 一批 :295；RPC 失败抛 UtopiaBussinessException :300-306，Controller 捕获转 fail）
2. `foremanId`(String, :43) 非空的去重后逐个 `RubanManager.getUser(Long)`(:13) 取 `UserInfoDTO.userCode`(:31)——getUser 无批量接口，用本地 Map 去重防同一 foreman 重复 RPC；`Long.valueOf` 加 NumberFormat 保护，解析失败视同工号缺失
3. `display` 拼接（本次新增逻辑）：有工号 `姓名(工号)`；工号缺失 `姓名`；foremanName 缺失 `"未知"`（与现有脚本行为一致）

出参：`map`（key=projectOrderId 字符串，value={foremanName, foremanId, userCode(缺失为空串), display}）+ `missing`（入参有但 RPC 查不到的 orderIds）。

### 4.5 脚本迁移与回滚

> 终局形态（已拍板）：日报推送全链路收敛**服务端定时任务**（4.7），脚本整体退役。本节保留迁移期对照与回滚口径。

日报取数流程（迁移期脚本侧，服务端 4.7 上线并双跑核对后退役）：

| 步骤 | 内容                                                         | 变化                                                         |
| ---- | ------------------------------------------------------------ | ------------------------------------------------------------ |
| ①    | `POST /backdoor/recheck/tasks`（startTime=2026-09-18 00:00:00，notifyExecuteType=1，无上界，分页拉全量） | 替代 S1                                                      |
| ②    | `POST /backdoor/recheck/summary`（同 startTime）→ totalRecv + judgeCnt1..4，断言 sumCheck+nullCount==totalRecv | 替代 S2+S3                                                   |
| ③④   | 读本地台账 → 「昨日新增」= ①集合 ∖ 台账（唯一键 projectOrderId+materialCode） | **不变**：必须集合差，不用时间窗口（补推/漏跑场景窗口会重复或漏算） |
| ⑤    | 汇总文案推送企微                                             | 改为调通用推送接口（4.6）；明细已带 projectManager，**不再调 ③'** |
| ③'   | `POST /backdoor/recheck/foremen`                             | 替代 S4+S5；仅当①以 withManager=false 拉取时由脚本单独调用   |
| ⑥    | 推送成功（接口出参 errcode=0）才落盘新台账，按 ledger_date 每天只记首次成功 | 判定依据从「curl 原始返回」改为「推送接口出参」                     |

**推送节奏**：每日 8:30 查一遍全量并落台账，**数据先记录、次日推送**——消息永远滞后一天（标题「截止『昨日』」），「昨日新增」= 当日 8:30 全量 ∖ 昨日 8:30 台账（时间窗为 8:30~8:30 的 24h 窗口，非自然日）。

**台账（每日基线）存储约定**：

- 路径：`recheck_ledger.json`，**与脚本同目录**（部署目录即台账目录；本方案为该路径的唯一权威定义，脚本按此实现，登服务器直接到脚本目录排查）
- 格式：**JSON（UTF-8）**，单文件全量快照，结构：

```json
{
  "updated_at": "2026-12-26 09:23:53",
  "records": {
    "826050823000002052|029006003": {
      "project_order_id": "826050823000002052",
      "material_code": "029006003",
      "id": "981",
      "first_seen": "2026-09-19"
    }
  },
  "ledger_date": "2026-12-26"
}
```

| 字段       | 说明                                                                                          |
| ---------- | --------------------------------------------------------------------------------------------- |
| ledger_date | 最近一次成功推送日期（YYYY-MM-DD）；当日已成功则跳过重写（每天只记首次成功）                    |
| updated_at | 台账最近写入时间（yyyy-MM-dd HH:mm:ss）                                                         |
| records   | 已推送明细全量 map：key=`projectOrderId\|materialCode`（管道符分隔），value=`{project_order_id, material_code, id, first_seen}`；「昨日新增」= 当日全量 ∖ records.keySet（集合差，③④ 不变）；first_seen=该条首次进入台账的日期（老记录保留、新记录=当天） |

- 写入时机：推送成功（接口出参 errcode=0）后**原子写**——先写 `recheck_ledger.json.tmp` 再 rename 覆盖，防进程中断留下半截 JSON 损坏基线
- 损坏自愈：JSON 解析失败视为无台账，全量拉取重建基线；脚本侧加保护——集合差「新增」条数异常大（> 500，历史日增约数十）时暂停推送并告警，人工确认后 `--force` 重推（宁可停，不可把全量错推成「昨日新增」）

**群消息文案模板**（实例）：

```
📋 通知复尺新增日报 · 截止「昨日」
⏱ 昨日（2026-12-25 08:30 ~ 2026-12-26 08:30）
📌 新增0个人完成了0项任务
📊 2026-12-25 08:30 ~ 2026-12-26 08:30 新增 0 项
· 无
✅ 汇总：从 2026-09-18 至 2026-12-26 08:30 共有22个人完成了102项任务，100项图片和上门时间均采纳，一项图片采纳，一项未采纳。一共接收到了13404任务（可通知「4045」个、不可通知「2493」个、无法识别「5447」个、现场已关闭「1419」个）；目前所有任务都在西安市
```

模板槽位 → 出参字段映射：

| 槽位                                             | 来源                                                         |
| ------------------------------------------------ | ------------------------------------------------------------ |
| ⏱ 窗口、📊 窗口                                  | 前日 08:30 ~ 当日 08:30（推送时刻往前 24h）                   |
| 📌 新增人数/项数、明细列表                        | 「昨日新增」集合（集合差，唯一键 projectOrderId+materialCode）；无新增固定「· 无」，有新增时逐项列明细（格式沿用脚本现状） |
| ✅ 人数/项数                                      | 明细侧汇总：完成项数=一键通知明细条数（taskCount）、人数=展示名去重（foremanCount） |
| ✅ 采纳分布文案                                   | 明细侧 aiAdoptionType 分布；群口径：1 →「图片和上门时间均采纳」、3 →「图片采纳」、2 →「未采纳」 |
| ✅ totalRecv / 四类计数                           | summary.totalRecv / judgeCnt1~4（实例 13404 = 4045+2493+5447+1419，配平自检通过） |
| ✅ 城市                                           | summary.cities（实例「目前所有任务都在西安市」）              |

> ⚠️ 文案口径：汇总行「无法识别」「现场已关闭」是群消息定制文案，与枚举 desc（judge_result 3=「无法判断」、4=「现场已完成，任务需关闭」）**不一致**——群文案以脚本模板为准，`*_desc` 仅用于 rows 明细展示；「采纳分布」的「图片和上门时间均采纳」同理（3.3 原则不适用于群文案槽位）。

脚本删除项：cookie 加载、`q()` 重试、`_selfheal_cookies()`、`_raw_query()`（约 120 行，KE 登录态维护职责收敛到服务端既有 RPC 通道，不再需要）。

回滚开关：脚本保留 `RECHECK_DATA_SOURCE=api|sql` 环境变量，`sql`（默认，现状直连 DQL）/`api`（新接口），任一异常即切回，无需发版。分阶段：P0 服务端 3 端点上线 → P1 脚本切 api 双跑核对数字 → P2 其它报表（广角、视频）复用 foremen 映射 → P3 删脚本直连 SQL 与 cookie 自愈代码。

### 4.6 通用推送接口 `/backdoor/sendWechatRobotMsg`

后门推数：企微群机器人 webhook 通用推送（99110），**不限复尺日报使用**，任何调用方（脚本/服务）可复用。与拉数接口同挂 BackDoorController，无新增 Service 层。

**入参** `WechatRobotMsgParam`（`com.ke.utopia.dto`，@RequestBody）：

| 字段       | 校验                                                         | 说明                                                         |
| ---------- | ------------------------------------------------------------ | ------------------------------------------------------------ |
| robotKey   | 必填，非空                                                   | webhook key；域名固定服务端拼接 `https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=`，**不收完整 URL，零 SSRF 面** |
| msgtype    | 必填，枚举 `text` / `markdown` / `markdown_v2`               | 内容类型可配置；news/image 需复杂结构/文件上传，留扩展位（后续按需收） |
| content    | 必填，非空；text ≤ 2048 字节、markdown(_v2) ≤ 4096 字节，超限 fail | 内容可配置；服务端按 msgtype 拼 body                          |

**body 拼装**（Controller 内）：

```
text         → {"msgtype":"text","text":{"content":content}}
markdown     → {"msgtype":"markdown","markdown":{"content":content}}
markdown_v2  → {"msgtype":"markdown_v2","markdown_v2":{"content":content}}
```

**发送**：`WeChatRobotUtil.postToRobot(body, robotKey)`（3.4，复用既有底层：OkHttp 5s 超时、errCode≠0 抛 UtopiaBussinessException）→ Controller catch 转 `ResultDTO.fail(msg)`。

**出参**：`ResultDTO<WeChatResponseBo>`：成功即 `{errcode:0, errmsg:"ok"}`（postToRobot 内部已断言 errcode=0 才正常返回，Controller 原样构造）；失败转 `fail(msg)`（含企微/网络错误信息）；脚本按出参 errcode=0 落台账（4.5 ⑥）。

**边界**：后门无鉴权 + 可向任意 robotKey 发消息——依赖内网边界 + 全量审计日志（logger.info 落 robotKey 摘要、msgtype、content 长度）兜底；企微侧限频 20 条/分钟由调用方低频场景天然满足，不引入排队。

### 4.7 服务端日报推送定时任务（终局形态）

> 复尺日报推群全链路收敛服务端（已拍板）：拉数 → 基线 diff → 拼 📋 文案 → 推两群 → 更新基线，全部在工程内完成，脚本退役。

**分层**（本需求为有业务语义的编排链路，破例抽 Service 层；拉数/推数单点能力仍留 Controller 惯例）：

| 层                        | 落点                                                         | 职责                                                         |
| ------------------------- | ------------------------------------------------------------ | ------------------------------------------------------------ |
| `RecheckLedgerDailyReportSchedule` | service `com.ke.utopia.service.schedule`（@LianjiaSchedule，工程定时惯例，同 SupplierLoginSchedule） | 每日 08:30 触发；仅编排，调 Service |
| `RecheckLedgerDailyReportService`（接口）+ `Impl` | servicev2 `com.ke.utopia.servicev2`（+ impl，同工程 Service 惯例） | 业务编排：查库 → 基线 diff → 拼文案 → 推群 → 落基线，事务性保证（推送全成功才落基线） |
| 既有能力复用               | listByExample 分页全量拉取（Dao）+ `statByExample` SQL 单行汇总（全窗口口径，不剔除）+ `getProjectOrders` 批量订单详情（4.8 分类 + 工长回填）+ `queryByProjectOrderId`（城市回填）+ `WeChatRobotUtil.postToRobot`（推送）+ 新增 `RecheckTestDataFilter`（订单分类） | 零新增 SQL、零新增 RPC；`/backdoor/recheck/daily` 后门同步加 4.8 过滤（同口径），Service 按**同源口径独立实现**（startTime/taskType=3/一键通知/过滤常量对齐），不做下沉重构 |

**流程**（每日 08:30，对应 4.5 ①~⑥ 的服务端化）：

```
① 查库：分页全量拉明细（起点 2026-09-18 + 复尺任务，无 notify 过滤；5000/页，稳定序 receive_time,id）
       → 测试数据过滤（4.8：批量 getProjectOrders 分类，gb_code=666666 / 工长名纯中文数字剔除）
       → 汇总 statByExample SQL 单行聚合（全窗口口径，不剔除测试数据）+ 有效行一键通知明细（同 recheckDaily 固化条件）
② 基线：读基线文件（Apollo recheck.daily.report.ledger.file 可配，默认 /pvc/tmp/recheck_ledger.json；结构同 4.5：ledger_date/updated_at/records）
       → 「昨日新增」= 明细 keys ∖ records.keySet（唯一键 projectOrderId|materialCode）
③ 保护：新增条数 > 500（历史日增约数十）→ 暂停推送 + logger.error 告警，人工确认后调
       手动触发端点 --force 重推（宁可停，不可把全量错推成「昨日新增」）
④ 文案：4.5 群消息模板渲染（📋/⏱/📌/📊/✅ 槽位映射同前）
⑤ 推群：WeChatRobotUtil.postToRobot(拼好的 markdown body, robotKey)，两个群逐一推；
       任一群失败 → 整体不落基线，次日 diff 出的新增会包含今天（自动补救，无需补推）
⑥ 基线：两群均成功（errcode=0）才落盘基线文件（tmp+rename 原子写，
       ledger_date=当天、updated_at=当前时间、records 全量重建且老记录 first_seen 保留；
      当天已成功过则跳过——幂等，防定时重复触发）
```

**基线文件落点**：Apollo `recheck.daily.report.ledger.file` 可配，默认 `/pvc/tmp/recheck_ledger.json`（持久卷绝对路径；本地开发无该目录则不落盘，仅日志提示）。部署目录可能被发版整体替换，挂载目录不受影响，基线持久留存。仅全新环境（文件不存在）首跑无基线，由保护闸 ③ 兜底。

**初始基线（首跑种子）**：与现网脚本台账**同构**（4.5 字段口径一致，2026-12-26 现网台账已 109 条 records）——首跑用 `POST /backdoor/recheck/dailyReport/seed` 把脚本侧台账 JSON 原文导入配置的基线路径即无缝续跑（**免 scp 拷文件**）；不导入则首跑按无基线全量重建，由保护闸 ③ 兜底（新增数异常大暂停，人工 force 确认）。

**robotKey 来源**：Apollo `@Value` 注入（工程惯例，同 `supplier.replace.wecom.webhook` 先例），两个群两个 key：

```
recheck.daily.report.robot.key.one   # 群一
recheck.daily.report.robot.key.two   # 群二
recheck.daily.report.ledger.file     # 基线文件路径（默认 /pvc/tmp/recheck_ledger.json，持久卷）
```

默认值空：未配置时不推、log 提示，防误推测试 key 到生产群。

**手动触发**（补跑/重推用）：BackDoorController 加 `POST /backdoor/recheck/dailyReport/push`（无参默认走完整流程；`force=true` 跳过 ③ 保护闸与 ⑥ 幂等闸）——定时任务挂了/首跑/人工确认后重推的运维出口。

**基线运维端点**（种子导入/清除，免上服务器改文件）：

| 端点 | 作用 |
| ---- | ---- |
| `POST /backdoor/recheck/dailyReport/seed`（body=台账 JSON 原文，String 直传） | 校验结构（ledger_date/updated_at/records 且每条四字段 project_order_id/material_code/id/first_seen 齐全）后原子落盘，**覆盖现有基线**（显式运维动作）；非法 JSON/结构缺失/落盘失败 fail 回显原因 |
| `POST /backdoor/recheck/dailyReport/clearBaseline` | 删除基线（含 .tmp 残留）；下次推送按无基线全量重建，新增>500 触发保护闸需 force 确认 |

**与 4.5 迁移期脚本的关系**：4.7 上线后脚本进入双跑期（脚本推测试群、服务端推真群或反之，按日核对数字），核对一致后脚本退役（P3）；基线由脚本侧 JSON（服务器本地）切换为服务端基线（Apollo 可配，默认 /pvc/tmp/recheck_ledger.json），两者口径字段完全一致可对账。

### 4.8 测试数据剔除（两道过滤，拉数端点与推送管线同口径）

- **作用范围**：日报窗口内出现过的**订单集合**（`receive_time >= 2026-09-18` 全量明细去重出的 `projectOrderId`）——与全链路同窗口，不额外限定
- **两道判定**（命中任一 → 剔除该订单全部明细，然后重算订单集合）：

| #    | 过滤       | 判定口径                                                     |
| ---- | ---------- | ------------------------------------------------------------ |
| 1    | 测试楼盘   | 订单详情 `houseDetail.gb_code = 666666`（现网脚本 join `order_house_detail` 的口径；服务端等价于批量订单详情的 `gbCode`） |
| 2    | 测试工长   | 项目经理（工长）名称为**纯中文数字**（如「三五五二一」）：正则 `^[零〇一二三四五六七八九十百千万亿两]+$`（非空全匹配，含姓名但非全数字的不剔除） |

- **重算**：剔除后订单集合只含有效订单，**明细、台账 diff、工长映射、文案渲染、基线落盘全部只在有效订单上进行**。汇总**保持 `statByExample` SQL 单行聚合、全窗口口径（含测试数据，不剔除）**——已拍板：汇总不区分测试数据（4.3 契约不变：`sumCheck + nullCount == totalRecv`，出现未知 judge 码值会打破配平即告警）
- **数据来源与异常口径**：
  - 批量 `ProjectOrderManager.getProjectOrders(Set<Long>)`（100/批，3.2）一次性拿全部订单的 `gbCode`/`foremanName` 做分类，其返回 map 复用于明细工长回填（省二次 RPC）；城市 BO 无字段，仍按单 `queryByProjectOrderId` 回填（仅一键通知明细，百级）
  - RPC 整体异常 → **推送中止不落基线（次日重试）、拉数端点 fail**——与 4.7 ⑤「宁可停」同一原则，测试数据不可静默漏滤
  - 个别订单查不到（已删除/缺失）→ 按有效保留（不因订单侧数据缺失隐藏真实工作量），warn 日志
- **台账影响**：首轮过滤推送后 records 全量重建只含有效订单，基线里历史测试条目自然淘汰，无需手工清洗
- **可观测**：`/backdoor/recheck/daily` 出参新增 `excludedOrders`（剔除订单数）/`excludedRows`（剔除明细条数）便于双跑核对；推送结果摘要同步带剔除数

## 5、接口改动

| #    | 接口路径                         | 接口文档                                                     | 改动点                                                       | 估时 |
| ---- | -------------------------------- | ------------------------------------------------------------ | ------------------------------------------------------------ | ---- |
| 1    | POST `/backdoor/recheck/tasks`   | 后门拉数：复尺任务明细。body=RecheckLedgerQueryParam：`startTime` 必填（`yyyy-MM-dd HH:mm:ss`，缺失 fail）、`endTime/notifyExecuteType/withManager(默认true)/pageNum(默认1)/pageSize(默认2000上限5000)` 可选；出参 `ResultDTO<{total, rows}>`，rows=MaterialRecognizeResultVO（Long id 转 String、日期 `yyyy-MM-dd HH:mm:ss`、`*_desc` 枚举文案、`projectManager` 展示名） | BackDoorController 新增端点（仿 :154 直连 Dao 惯例，复用注入 :151）→ Dao 暴露 countByExample/listByExample → 纯 Example + VO 转换（4.2），无新增 SQL |      |
| 2    | POST `/backdoor/recheck/summary` | 后门拉数：接收汇总。body 同 #1（仅 startTime/endTime 生效，**无 notifyExecuteType 过滤**）；出参 `ResultDTO<RecheckSummaryDTO>`：`totalRecv/judgeCnt1..judgeCnt4/nullCount/sumCheck`，契约 sumCheck+nullCount==totalRecv | BackDoorController 新增端点 → Dao.statByExample → ext XML `statByExample` 条件聚合单 SQL（Example 传时间条件，4.3） |      |
| 3    | POST `/backdoor/recheck/foremen` | 后门拉数：项目经理映射。body：`orderIds` 必填（数组，上限1000，超限 fail）；出参 `ResultDTO<{map, missing}>`，map value=`{foremanName, foremanId, userCode, display}`，display 规则见 4.4 | BackDoorController 新增端点（新增注入 ProjectOrderManager/RubanManager）→ getProjectOrders(:277) + getUser(:13) 去重循环 + display 拼接（4.4），无新增 SQL |      |

| 4    | POST `/backdoor/sendWechatRobotMsg` | 后门推数：企微群机器人 webhook 通用推送（99110）。body=WechatRobotMsgParam：`robotKey` 必填、`msgtype` 必填（text/markdown/markdown_v2）、`content` 必填（长度校验 text≤2048/markdown≤4096）；出参 `ResultDTO<WechatResponseBo>` （成功 errcode=0/errmsg=ok，失败 fail 含错误信息） | BackDoorController 新增端点 → 拼 body → 复用 WeChatRobotUtil.postToRobot（:52-93，零改动）→ 异常转 fail，无新增 SQL/依赖 |      |
| 5    | POST `/backdoor/recheck/dailyReport/push` | 手动触发日报推送（补跑/重推运维出口，4.7）。入参可选 `force`（默认 false：走完整流程含保护闸与幂等闸；true：跳过两闸直接推）；出参 `ResultDTO<String>`（推送结果摘要） | BackDoorController 新增端点 → RecheckLedgerDailyReportService.push(force)；@LianjiaSchedule 定时任务每日 08:30 调同一 Service |      |
| 6    | POST `/backdoor/recheck/dailyReport/seed` | 基线种子导入（4.7 首跑运维出口）。body=现网台账 JSON 原文（String 直传）；Service 校验结构后原子落盘（覆盖现有基线）；出参 `ResultDTO<String>` 摘要（records 条数/ledger_date/路径），非法 fail 回显原因 | BackDoorController 新增端点 → RecheckLedgerDailyReportService.importSeedLedger |      |
| 7    | POST `/backdoor/recheck/dailyReport/clearBaseline` | 基线清除（4.7 运维出口）。无参；删除基线（含 .tmp 残留）；出参 `ResultDTO<String>` 摘要 | BackDoorController 新增端点 → RecheckLedgerDailyReportService.clearLedger |      |
| 8    | `/backdoor/recheck/daily`（口径变更） | 拉数端点与推送管线统一加测试数据剔除（4.8）：全量分页拉数 → 批量订单分类 → 明细只含有效&一键通知（汇总保持 statByExample 全窗口口径不剔除）；出参新增 `excludedOrders`/`excludedRows` | 新增 RecheckTestDataFilter 组件 + Controller/Service 两处管线改造；Dao.statByExample 及 ext XML 保留复用 |      |

既有接口零改动；消息/定时任务零改动。tasks 的 withManager 复用 #3 链路（Controller 内私有方法，两处共用）。

## 6、上游依赖

均为工程既有依赖，无新增 jar、不卡上线：

| #    | 依赖方            | 接口 / 位置                                                  | 依赖字段/能力                                |
| ---- | ----------------- | ------------------------------------------------------------ | -------------------------------------------- |
| 1    | shuttle-order-api | `ProjectOrderService.getProjectDetails`（ProjectOrderManagerImpl.java:63 注入，:298 调用） | foremanId / foremanName，批量（100/批 :295） |
| 2    | ruban-api 2.3.4   | `UserCenterFeign.getUser`（RubanManagerImpl.java:73）        | `UserInfoDTO.userCode`(:31)，仅单个查询      |

## 7、表结构改动

无（三接口纯只读，无新表/新列/新索引；聚合 SQL 挂既有空壳 ext XML，无 DDL）。

## 8、风险评估

- tasks/summary 均带 `receive_time` 下界收敛扫描区间，但**该表 receive_time 索引情况未核实**（工程与 wiki 库表文档均无此表 DDL）。表当前千级（全量接收 3678 条）、日频一次拉数，即便全表扫亦可接受。

  > ⚠️ TODO（待与 DBA/线上确认）：`material_site_recognize_result` 是否有 `receive_time` 索引；若明细量长期增长至数万再评估补索引。

- foremen 的 getUser 为去重后逐个 RPC（无批量接口）：日报场景 orderIds≈49、去重后更少，上限 1000 时最坏 1000 次单查——低频人工拉数可接受，不引入并行化复杂度。

- getProjectOrders 对 RPC 失败直接抛异常（:300-306），无静默降级：foremen/tasks(withManager) 会在订单服务异常时整体 fail，调用方按重试处理。

- 测试数据过滤依赖批量 getProjectOrders（4.8）：订单服务异常时推送中止不落基线、次日重试（同日 RPC 恢复后重推，新增自动涵盖）；拉数端点 fail 由脚本重试兜底。个别订单查不到按有效保留（宁多勿漏真实工作量）。

- summary 单 SQL 单次往返、tasks 为 count+list 两次查询，无循环查询放大。

- 通用推送接口：后门无鉴权且可向任意 robotKey 推送（等价「代发消息」能力）——依赖内网边界约束调用方，Controller 落全量审计日志（robotKey 摘要、msgtype、content 长度，不落 content 明文）；域名固定拼接收 robotKey 不入完整 URL，**无 SSRF 面**。内容长度超限直接 fail，不截断（截断会改变日报文案语义）。

- 企微 webhook 限频 20 条/分钟：日报两群低频天然满足；若后续高并发场景复用，需在调用方或服务端加排队/节流，本次不引入。

## 9、Check List

- [ ] Apollo 配置：无新增/变更
- [ ] SQL 变更：无（`statByExample` 及 ext XML 回退保留，汇总全窗口口径不剔除测试数据）
- [ ] 测试数据剔除双跑核对：`excludedOrders`/`excludedRows` 与现网人工核对的测试订单清单一致；totalRecv 与脚本**未剔除版**数字对照（明细侧数字与剔除版对照）
- [ ] 上线顺序：发布本工程（3 拉数端点纯新增只读 + 1 通用推送端点，可提前上线）→ 脚本 `RECHECK_DATA_SOURCE=api` 双跑核对（同日两通道数字逐一相等：明细条数 / totalRecv / 四类计数；断言 sumCheck+nullCount==totalRecv。不写死基线数——totalRecv 日增数百，起草时 3678，2026-12-26 实例已 13404）→ 推送切通用推送接口（errcode=0 判定）→ 数字一致后切默认 → P3 删脚本直连代码
- [ ] 回滚：接口纯新增，回滚发布即下线；脚本侧切回 `RECHECK_DATA_SOURCE=sql` + 直连 webhook 即恢复现状，无需发版

## 10、评审会议纪要

### 参会人员

QA:  
开发:

### Todo List

> 记录评审改进意见。
