# eden-agenda-群消息事件驱动触发改造-技术方案

> 飞书文档：（占位，同步飞书时填）

## 1、背景[必选]

- 需求来源：[[00.需求/roomie/群消息汇总/群消息汇总-设计与实现评审报告]] §2 全链路——「群消息汇总+自动回答」当前由两个定时任务驱动（`roomieMsgAnalyzeSweep` 分析 / `roomieMsgAutoReply` 回复，节拍 5~10min），端到端延迟 5~12min。
- 本方案要解决的问题：**把「时钟驱动」换成「对话驱动」**——PM 在群里提问后，消息落库即触发分析、落库的新问题即触发回答，端到端压缩到 **~1min**（防抖 3s + 分析 ~30-60s + 答题中位 22s）；触发是秒级、闭环是分钟级。
- 工程范围：**仅 eden-agenda**，小师父平台 / Leonis 推送链路零改动。
- 改造形态：**换触发器 + 分析输入侧瘦身**——秒级触发下「等块静默关闭再分析」「轮内重试兜格式」等长周期设计失效，故除触发层（落库钩子 + 群级防抖计时器 + 分析→回答信号线）外，analyzeOnce 输入侧同步瘦身：**去分块直上下文 + prompt/时延参数收紧**；答题、推群、落表、全部并发闸门零改动。详细论证过程见对话评审记录（触发/防抖/并行/CAS 竞争逐环推导 + 秒级适配瘦身清单），本方案只写结论与落地设计。

## 2、需求理解[必选]

| # | 需求点 | 口径 |
|-|-|-|
| 1 | 触发方式 | 白名单群**有新的人消息**（防抖到期后）→ 对该群单独触发一轮分析；不再纯等时钟 |
| 2 | 防抖语义 | 同群连发 N 条消息**只触发一次**（静默 **3s** 到期才触发，新消息重置倒计时）；触发次数=停顿段数，不随条数涨 |
| 3 | 回复时效 | 分析落库「待回复」新问题 → **当场唤醒**回答 job，不等下一个时钟 tick |
| 4 | 兜底保留 | 两个定时任务**降频不删**（5~10min → 15~30min），职责收窄为：事件链断时的 DB 重放 + 收口对账 |
| 5 | 瘦身边界 | 答题、推群、落表、全部并发闸门（CAS/租约/唯一键/幻觉拦截/归属标注）**零改动**；瘦身只动**分析输入侧**：去分块（BlockSplitter 退役）+ 窗口/轮询/重试/超时参数收紧 |
| 6 | 幂等 | 重复触发无害（已分析标记 + CAS 抢锁天然挡双跑）；kafka 重投由 msgKey 唯一键天然吸收 |

## 3、现状

### 3.1 触发链路（时钟驱动）

```
roomieMsgAnalyzeSweep（MsgAnalyzeSchedule.java:53，节拍 5~10min）
   → analyzeSweep(blocks, groupIds)（MsgAnalyzeServiceImpl.java:150）
      → 白名单群逐个 analyzeOnce(groupId, blocks, false)（:169）
         拉窗 2h（flow-hours）→ 切块 30min 停顿 → 喂 LLM → 落 roomie_msg_issue → 收口对账
roomieMsgAutoReply（MsgAnalyzeSchedule.java:81）
   → autoReplySweep(groupIds)（MsgAnalyzeServiceImpl.java:790）
      → listPendingAutoReply（橱木∧进度∧24h∧白名单，DAO 硬闸 RoomieMsgIssueDaoImpl.java:100-109）
      → 逐条 replyAndPush：CAS 0→2 抢锁 → 小师父答题 → Leonis 推回原群 → 终态 2
```

### 3.2 消息落库链路（钩子挂点已存在先例）

```
kafka → RoomieMessageListener → RoomieGroupChatHandler.handle（RoomieGroupChatHandler.java:51）
   → insertIgnore(message)（:130，msgKey 唯一键防重投）
   → inserted==true 分支内：roomieLedgerTrigger.onChatMessage(data, msgType, msgContent)（:137）
     ↑ 台账触发先例：try-catch 包裹，触发失败绝不影响落库（:138-141）
```

**`RoomieLedgerTrigger` 就是本方案钩子的同款先例**——同位置、同 try-catch 隔离、同「inserted 才触发」幂等语义。新增的消息分析触发器照抄这个形态。

### 3.3 既有并发闸门（事件化直接继承，零新做）

| 闸 | 位置 | 挡什么 |
|-|-|-|
| CAS 抢锁 | `replyAndPush` 入口 `casStatus(0→2)`（MsgAnalyzeServiceImpl.java:719） | 手动/自动/事件三入口重复答 |
| 值域分离 | 回复 CAS from=0 / 归并 CAS from=1,2 | 分析 job vs 回答 job 真并发 |
| msgKey 唯一键 | `insertIgnore` | kafka at-least-once 重投 |
| 已分析标记 | 消息表 analyze_status 0/1/9 | 重复喂模型 / 影子问题 |

### 3.4 已知债（本方案不修，但事件化会放大的两条）

- **A3/A6 老债**：空答案停终态 2 无重试（`doReplyAndPush:750-753` 注释自认）；`mergeInto` 的 msgIds 追加是「读-合并-覆盖写」无版本号（`RoomieMsgIssueDaoImpl.java:136-141`），靠单分析 job 串行挡住——**事件化后触发变密，必须按群串行触发才守得住这个假设（§4.2 硬约束）**。

## 4、详细设计

### 4.1 总链路（事件版）与部件清单

```
kafka 群消息事件（现有）
   → RoomieGroupChatHandler.handle（现有，零改动）
      ├─ insertIgnore 落库（现有）
      └─ ★新增钩子（:130 inserted 分支内，与 RoomieLedgerTrigger 并列）
           msgAnalyzeTrigger.onChatMessage(message)   ← 新增点①
            ├─ 判断：senderType ∈ {1,2,3}（人）∧ groupId ∈ 白名单 → arm 群计时器
            └─ 否则（机器人 100/101，含自己推回的答案）→ 无事发生

防抖计时器静默到期（3s 无新人消息）
   → ★对该群单独触发 analyzeOnce(groupId, false)   ← 新增点②
      （分析链瘦身版：拉窗 1h→★去分块整窗单批→喂LLM→落表→对账）
      └─ 本轮落了 status=0 新问题？
           是 → ★唤醒回答 job：autoReplySweep(该群)          ← 新增点③（信号线）
           否 → 什么都不做

回答 job（现有 autoReplySweep 复调用，行为零改动）
   捞待回复（DAO 硬闸）→ CAS 0→2 → 小师父答题 → Leonis 推回原群 → 终态 2
```

**新增部件清单**（全部在 eden-agenda-service，无新中间件）：

| # | 部件 | 一句话 |
|-|-|-|
| 1 | `MsgAnalyzeTrigger`（新组件） | 落库钩子的消费端：过滤（人∧白名单）→ arm 群级防抖计时器 |
| 2 | 群级防抖计时器（Trigger 内部） | `Map<groupId, TimerState>` + 单线程调度；3s 静默窗 + 60s maxWait；到期回调 |
| 3 | 分析执行器（Trigger 内部） | **按群串行**队列；到期任务入队，逐群执行 analyzeOnce；成功后发信号 |
| 4 | 信号线（进程内方法调用） | 分析落了新待回复问题 → 直接调 `autoReplySweep(单群列表)`；try-catch 隔离 |
| 5 | analyzeOnce 输入侧瘦身（改既有方法） | 去分块直上下文 + 窗口/轮询/重试/超时收紧（见 §4.6 瘦身清单，答题推群落表全不动） |

对照 ledger 先例的对应关系：`RoomieLedgerTrigger`（钩子消费端+过滤）≈ 部件 1；`LedgerParseService` 的单线程 executor（异步执行+串行）≈ 部件 2+3——**本方案就是把 ledger 的「文件消息触发解析」模式复制到「人消息触发分析」**。

### 4.2 触发层：落库钩子 + 防抖计时器

**钩子挂点**（`RoomieGroupChatHandler.java:130-141`，与 ledger 触发器并列追加）：

```java
boolean inserted = roomieGroupMessageDao.insertIgnore(message);
if (inserted) {
    log.info(...);  // 现有落库日志
    try {
        roomieLedgerTrigger.onChatMessage(data, msgType, msgContent);  // 现有
        msgAnalyzeTrigger.onChatMessage(message);                     // ★新增（传落库后的实体，含 senderType/groupId）
    } catch (Exception e) {
        log.error("{} 消息分析触发异常 msgKey={}", TAG, msgKey, e);     // 同 ledger：触发失败绝不影响落库
    }
}
```

设计纪律三条：

1. **handler 保持哑**——钩子只把落库实体递给 Trigger，白名单/人类判断全在 Trigger 侧（守住分工表「消息采集不做任何判断」约定）；
2. **inserted 才触发**——与 ledger 同款幂等：msgKey 唯一键 + insertIgnore 返回值，kafka 重投天然二次不触发；
3. **白名单同源**——Trigger 注入同一 `@Value("${roomie.msg-analyze.group-ids:...}")`（`MsgAnalyzeSchedule.java:50` 同款），事件链与定时链圈范围一致，不出现第二份白名单。

**防抖计时器**（Trigger 内部，纯进程内实现，不引 Redis）：

```
状态：Map<String groupId, GroupTimer>，GroupTimer = {lastArmTime, firstArmTime}
onChatMessage(人的消息 ∧ 白名单群)：
    lastArmTime = now
    firstArmTime = min(firstArmTime, now)   // 首次起表时间
调度线程（1s tick 扫描 Map）：
    now - lastArmTime ≥ 3s（静默到期）→ fire(groupId)，移除计时器
    now - firstArmTime ≥ 60s（maxWait 饿死保护）→ fire(groupId)，移除计时器
fire(groupId)：
    计时器移除后（先移除再入队，重入安全）
    → 分析执行器队列 submit(groupId)（按群串行，见下）
    → 群内新到人消息重新起表（新计时器）
```

- **3s 窗语义**：连发 N 条只触发一次（每次新消息重置 lastArmTime）；触发次数=停顿段数，不随条数涨——秒级时效下窗取到最小档，人打字的自然停顿即触发；
- **maxWait 60s**：刷屏场景（消息间隔持续 <3s）静默永不到期，靠首条消息起表满 60s 强制放行——防饿死；
- **计时器丢光可重放**：进程重启 Map 清空，损失的是「该群最多等兜底定时 15~30min」，不丢消息（消息在 DB，兜底扫得到）——**正确性不依赖计时器状态**，这是不引持久化中间件的依据；
- **arm 幂等**：重投/重复 arm 只是重置计时器，无后果。

**分析执行器（按群串行——硬约束，不是优化项）**：

```
单线程 executor（沿 LedgerParseService.java:46 先例：daemon 单线程 + 命名）
submit(groupId) → 队列去重（同群 pending 任务只挂一个：Map<groupId, pendingFlag>）
执行：analyzeOnce(groupId, reset=false)   ← blocks 参数随分块退役变死参数，接口同步清理
     ├─ 瘦身版分析链（拉窗 1h→整窗单批直出→喂LLM→落表→对账，见 §4.2.1）
     ├─ 单群失败记日志不轮内重试（下一条人消息 3s 后再触发=天然轮间重试，见 §4.6 重试项）
     └─ 返回本轮新增 status=0 issue 数 >0 → 信号线（4.3）
```

**为什么按群串行是硬约束**：`mergeInto` 的 msgIds 追加是「读-合并-覆盖写」无版本号（`RoomieMsgIssueDaoImpl.java:136-141`，A6 老债），现状靠「单分析 job 单机串行」挡住并发归并互相覆盖。事件化后触发变密，若同群两次触发并发执行，两轮 mergeInto 交叉 = 后写覆盖先写、**追问消息从证据链静默消失且对账看不见**（收口对账数的是消息 analyze_status，两轮各自都会标记）。

**跨机互斥下沉 DB 租约锁（`roomie_group_analyze_lock`）**：进程内 `runningGroups`（analyzeOnce 入口的原互斥）与 `pendingGroups`（Trigger 侧去重）都是本机集合——kafka 消费实例与 powerjob 调度实例不同机时互相看不见，跨机同群并发分析正是 A6 覆盖写事故场景。故 analyzeOnce 入口的原进程内锁替换为 DB 租约：**抢锁两步**（空位 INSERT → 冲突则过期 CAS 抢占 `lock_until < now`，再不成放弃本轮——毫秒级释放竞态窗口自愈，不为其加分支）；token（每次 acquire 新 UUID）CAS 释放/续租，防误删他人抢到的租约；TTL **1800s**（Apollo `roomie.msg-analyze.lock-ttl-seconds`——病理轮 LLM 慢可拉到 ~10min，600s 会被中途过期抢占，1800s 留足；代价仅 kill -9 僵死恢复 ≤30min，与降频定时兜底同拍）。抢不到锁抛 `IllegalStateException`，事件链 catch 记日志等下一次触发，定时链记 failedGroups 留给下轮——与原 runningGroups 语义完全同形。跨机之后进程内单线程 executor 仍保留（序化本机触发、降锁竞争频次），双层都是既有形态，无新范式。

### 4.2.1 analyzeOnce 去分块直上下文（秒级适配核心改动）

**为什么分块必须退役**：分块的全部价值建立在「等对话说完再分析」——块关闭判据是 30min 静默（GAP），消费闸是块内含未分析人消息。秒级触发下 fire 时对话必然**没说完**（防抖 3s ≪ GAP 30min），每次分析的都是未关闭活跃块，GAP 从「对话完整性判据」退化成纯边界标记，不再有任何决策作用。而这套链路的幂等协议**本就不住在块里，住在归属标注里**——prompt 段头已声明「带[已归入dbId:X]/[已判噪音]标注的消息是历史素材，禁止再输出 involved 或 noise」（PromptAssembler 现有文案），模型自己认得哪些是旧账：已分析的进上下文、status=0 的才是消费对象。分块退场后这协议原样成立。

**瘦身前 → 瘦身后对照**：

```
旧（分块版）：
  拉窗 2h → BlockSplitter 按 30min 停顿切块 → 逐块判断 hasPendingHuman
  → 逐块（带 prevBlock 衔接）拼 prompt → 逐块喂 LLM → 逐块落库 → 对账

新（直上下文版）：
  拉窗 1h（flow-hours 2→1，token 主旋钮收紧）
  → 消费闸一行：窗内无 status=0 人消息 → 空转返回（替代 hasPendingHuman 块判断）
  → 整窗单批直出 prompt（归并候选表不变——跨轮追问本来靠它，不靠块）
  → 喂 LLM 一次 → persistReport(batch=整窗) → 对账（口径不变：窗内人消息）
```

**删/留清单**：

| 删 | 保 |
|---|---|
| `BlockSplitter` 组件 + GAP 语义 + Apollo `block-gap-minutes` 配置项 | 归属标注渲染（PromptAssembler 现有，幂等协议本体） |
| 块循环 + prevBlock/prevSegment 跨块衔接整套（含 prompt「上一段衔接」段） | 归并候选 `listRecentUnresolved`（跨轮追问锚） |
| `blocks` 形参（接口/Controller/Schedule 三处同步清理） | `splitSegment` 200 条硬切分段（context 溢出保险，与块无关，刷屏群单窗超长时照用） |
| `previewBlocks` 观测口 → 改「近窗消息+analyze_status」视图 | knownMsgIds 校验 / `validIds` 幻觉拦截 / `markVoStatus` 轮内防影子 / CAS / 租约锁（全部与块无关） |

**代价两条（评审必须摆上台面）**：

1. **窗口成为唯一 token 旋钮**——每轮重喂窗内已标注历史素材，肥肉随窗线性涨；故 flow-hours 2→1 是配套动作而非可选项（对账窗同界跟随）。多话题同窗由归并候选表 + 归属标注消化——旧话题带标注、新话题 status=0，模型按段头规则分流；这是 55 问基线抽测要覆盖的新行为面。
2. **「上一段衔接」段删除**——它服务于跨块追问（隔 30min 停顿后的回「选2」）；秒级触发下追问必在防抖窗内（与首问同窗同批），跨块衔接场景结构性消失。若实测出现窗边缘追问丢失归并，再回补「窗尾 N 条只读衔接」（二期，先不加）。

### 4.3 分析→回答信号线

```java
// 分析执行器跑完 analyzeOnce 后：
if (newPendingIssueCount > 0) {          // 本轮落了 status=0 新问题
    try {
        msgAnalyzeService.autoReplySweep(Collections.singletonList(groupId));
    } catch (Exception e) {
        log.warn("[MsgAnalyzeTrigger] 回复信号失败 groupId={}", groupId, e);  // 丢了等兜底
    }
}
```

- **信号是触发不是数据**——不带问题清单，回答 job 自己扫 DB（`listPendingAutoReply` 现有口径：橱木∧进度∧24h∧白名单∧时间排序∧限速）；
- **丢信号无害**：autoReplySweep 空转（无 status=0 行）直接返回 0；真正的兜底是降频定时 replySweep（15~30min）——丢信号最多损失时效，不损失「最终答上」；
- **并发安全零新做**：信号触发的 autoReplySweep 与定时 replySweep 可能真并发，但 `replyAndPush` 入口 CAS(0→2) 是唯一抢锁闸（`MsgAnalyzeServiceImpl.java:719`，11-30 已把锁权收口在此）——两边谁抢到谁答，抢不到的抛「拒绝重入」被 catch 跳过，**天然一题一答**；
- **推荐形态**：直接调 `autoReplySweep(单群)` 而不是裸 `notify`——省一个「唤醒-再扫」的间接层，语义就是「这个群有新问题，现在扫一遍这个群」。缺点是信号线执行时长贴着答题时长（3 条 × 1~2min），故调用方（分析执行器线程）**fire-and-forget 到独立线程池**，不阻塞分析执行器处理下一个群。

### 4.4 定时任务降频（兜底链，不删）

| 任务 | 现节拍 | 新节拍 | 职责变化 |
|-|-|-|-|
| `roomieMsgAnalyzeSweep` | 5~10min | **15~30min**（管理台改，不发版） | 事件链断时 DB 重放（消息在库、analyze_status=0 可扫）+ 收口对账告警不变 |
| `roomieMsgAutoReply` | 5~10min | **15~30min** | 信号线丢/回答 job 挂时的必然通道 |

调度周期在管理台侧配置（`MsgAnalyzeSchedule` 注释明确「调度周期在管理台侧配置」）——**降频是配置动作，零代码改动**。

双链分工定性：**事件链管快（~1min），定时链管必然（15~30min 内必被处理）**。事件链挂掉的全部失败形态：

| 失败 | 后果 | 兜底 |
|-|-|-|
| 钩子抛异常 | 消息在库、计时器没起 | 定时 sweep 从 DB 重放 |
| 计时器丢（重启） | 同上 | 同上 |
| 分析执行器线程死 | 计时器 fire 后任务积压 | 定时 sweep 并行兜底 + 观测（队列深度日志） |
| 信号线失败 | 问题落库、回答等 tick | 定时 replySweep |

每一行都退化回「现状定时批行为」——最坏等于今天，只损失时效不损失正确性。

### 4.5 幂等与并发矩阵

| 场景 | 挡住它的闸 | 备注 |
|-|-|-|-|
| kafka 重投同条消息 | msgKey 唯一键 insertIgnore → inserted=false → 钩子不触发 | 现有 |
| 防抖期间重复 arm | 计时器重置幂等 | 新增，无后果 |
| 同群连发触发两次分析重叠 | 单线程 executor 按群串行 + pendingFlag 去重 | 新增，硬约束（保 A6 msgIds 假设） |
| **跨机同群并发分析**（kafka 实例 vs powerjob 实例） | **DB 租约锁：INSERT 空位 → 过期 CAS 抢占 → 抢不到抛 IllegalStateException 放弃本轮** | 新增（替换原进程内 runningGroups），TTL 10min 兜 kill -9 |
| 持有者 unlock 时租约已易主 | token CAS 删除（token 不匹配删 0 行，只记 warn） | 新增，租约锁标准竞态处理 |
| 事件触发 vs 定时 sweep 并发分析 | DB 租约锁（抢不到就跳过）+ 消息 analyze_status 标记 | 租约锁前值域分析也双触发无害，现为硬闸 |
| 信号 autoReplySweep vs 定时 replySweep 并发答 | `replyAndPush` CAS(0→2) 唯一抢锁口 | 现有（11-30 收口），一题一答 |
| 机器人推回的答案消息再触发 | senderType 100/101 过滤，不 arm | 新增，链路自洽闭环 |
| 分析落库 vs 回答答题交叉 | 值域分离：归并 CAS from=1/2、回复 CAS from=0 | 现有 |
| 复活撞进答题长尾（追问到达时 answer 在飞） | 复活 CAS(2→0) 成功 → 下轮重答 | 现有复活语义，推演为良性窗（双答≈顺序时序的正常复活，无新增动作） |

### 4.6 参数与配置（秒级适配瘦身清单）

| 参数 | 旧值 | 新值 | 位置 | 说明 |
|-|-|-|-|-|
| 防抖静默窗 | 60s | **3s**（常量） | MsgAnalyzeTrigger | 秒级时效核心；触发次数=停顿段数 |
| maxWait 饿死保护 | 5min | **60s**（常量） | MsgAnalyzeTrigger | 刷屏放行；与 3s 窗成比例 |
| Agent 轮询间隔 | 3s | **1s** | MsgAnalyzeServiceImpl `AGENT_POLL_SECONDS` | 轮询间隔是答案返回延迟的硬下限，纯白等 |
| 分析重试次数 | 2（每批最多 3 次 Agent 调用） | **0**（单次） | `ANALYZE_MAX_RETRY` | 秒级触发下「下一条消息再触发一轮」=天然轮间重试，轮内重试纯烧延迟；失败留空（消息 status=0 停留，3s 后自然重拼） |
| Agent 超时 | 5min | **90s** | `AGENT_TIMEOUT_MINUTES` → 常量分钟改秒粒度 | 超时=放弃本轮；失败语义已被轮间重试接住 |
| 归并候选窗/条数 | 24h / 20 条 | **无窗 / 10 条** | `listRecentUnresolved` 去 hours 形参，`ISSUE_CONTEXT_LIMIT=10` | 秒级下归并目标=最近的几条，条数即时间维度代理——窗过滤是冗余闸，直接删 |
| 候选摘要字数 | 200 | **100** | PromptAssembler `CANDIDATE_SUMMARY_LEN` | 同上压缩 |
| 消息流窗 | 2h | **1h** | Apollo `roomie.msg-analyze.flow-hours`（对账窗同界跟随） | 去分块后窗口=唯一 token 旋钮；重喂量随触发频次线性涨，必须收紧 |
| 收口对账 count | 每轮必跑 | **失败块>0 才跑**（常态跳过） | doAnalyze 收口段 | 触发频次翻几十倍后白查；对账语义留给降频定时链兜底 |
| ticker 日志 | 每 1s 一条 info | **debug 级** | MsgAnalyzeTrigger.tick | 一天 8.6 万条纯噪音 |
| `roomie.msg-analyze.group-ids` | 现值不动 | 现值不动 | Apollo（现有） | **同源复用**——事件链/定时链/回复链三处同一份白名单 |
| 定时 sweep/reply 节拍 | 5~10min | **15~30min** | 管理台配置改（不发版） | 兜底+对账职责 |
| ~~分析 blocks 上限~~ | DEFAULT_BLOCKS 10 | **随分块退役删除** | — | blocks 形参从接口清掉 |

**明确不瘦的（防过度瘦身）**：CAS(0→2) 回复抢锁、DB 租约锁、msgKey 唯一键、`validIds` 幻觉拦截、`markVoStatus` 轮内防影子、归属标注渲染——全是正确性闸不是肥肉；`BLOCK_MSG_LIMIT=200` 硬切保留（context 溢出保险）。

新增 Apollo 项仍只有 1 个（lock-ttl）；flow-hours 是既有项改值，防抖/轮询/重试/超时/归并窗全常量起步（实测有需要再升配置）。

**回答侧预告（本方案不动作）**：`replyWorker` 单线程 + `autoReplyLimit=3` 串行（每条答题 1~2min）→ 第 3 条新问题回答要排队 3~6min。秒级分析落地后瓶颈必然移到这，届时提 limit 或并行化单独立项。

## 5、接口改动

**无新增对外 HTTP 接口**（与异步闭环方案不同：本方案纯内部触发改造）。改动面：

| # | 类型 | 位置 | 改动 |
|-|-|-|-|
| 1 | 新增组件 | `service/roomie/trigger/MsgAnalyzeTrigger.java` | 钩子消费端 + 防抖计时器 + 按群串行执行器 + 信号线，~150 行 |
| 2 | 修改一行 | `RoomieGroupChatHandler.handle`（:137 附近） | inserted 分支追加 `msgAnalyzeTrigger.onChatMessage(message)`（与 ledger 触发并列，同 try-catch） |
| 3 | 瘦身重构 | `MsgAnalyzeServiceImpl.doAnalyze` + `PromptAssembler` + `BlockSplitter` | 去分块直上下文（§4.2.1）：删 BlockSplitter/块循环/衔接段/blocks 形参；窗/重试/超时/归并参数按 §4.6 收紧 |
| 4 | 配置 | 管理台 + Apollo | 两个任务节拍 5~10min → 15~30min；`flow-hours` 2→1 |
| 5 | 不动 | `replyAndPush` / `autoReplySweep` / `listPendingAutoReply` 闸门 / DAO / 表 / 推送 | 答题推群落表零改动 |

## 6、上游依赖

| # | 依赖方 | 依赖内容 | 是否卡上线 |
|-|-|-|-|
| 1 | kafka 消息事件 | 现有链路已全量落库（钩子挂 insertIgnore 后）——零新增依赖 | 否 |
| 2 | 小师父平台 | `chatDirectAsyncByAgent` 现有调用方式，触发频率略升（5~15 次/群/天） | 否 |
| 3 | Leonis 推送 | 现有 pushToGroups | 否 |
| 4 | 调度平台 | 管理台改两个任务节拍（配置动作） | 否 |

## 7、表结构改动

**一张新表 `roomie_group_analyze_lock`（DB 租约锁，跨机互斥）**：

```sql
CREATE TABLE `roomie_group_analyze_lock` (
  `group_id` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '群ID（租约主体，一群一行）',
  `token` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '本次租约令牌（acquire 时新生成 UUID，unlock/renew CAS 于此）',
  `owner` VARCHAR(128) NOT NULL DEFAULT '' COMMENT '持有者标识（机器+线程，排障展示用，不做归属校验）',
  `lock_until` DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00' COMMENT '租约到期时间（过了即可被抢占）',
  `gmt_create` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `gmt_modified` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '修改时间',
  PRIMARY KEY (`group_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='群消息分析租约锁';
```

> ⚠️ **已下线（2026-12）**：2026-12-15 上线分支随旧事项链整体删除（MsgAnalyzeServiceImpl/MsgAnalyzeTrigger/RoomieAnalyzeLockDao 全删），换为会话化 analyzereply 链（互斥走 insertIgnore + 进程内 executor）；2026-12-16 删测试库表、DDL 移出 docs/project_tables.sql。本方案仅留档。

- 为什么不是 Redis：本库本事务域即可完成跨机互斥（与归并/回复的 CAS 同介质），无新中间件、无实例申请流程；jimdb 一服务一实例是体系惯例，为一把锁申请一个 prod 实例不成比例。代价是租约无看门狗自动续——TTL（默认 1800s，Apollo `roomie.msg-analyze.lock-ttl-seconds` 可调）须远大于病理轮耗时（~10min）才不会中途过期被抢占。
- 常驻行数 = 白名单群数（抢到 INSERT、跑完 DELETE），常态近似空表；过期抢占用 UPDATE 行锁天然串行化，无 version 列需求。
- 业务表（消息表/问题表）**零改动**——事实源与触发状态仍在现有列。

## 8、风险评估及对其它系统影响

| # | 风险 | 评估 |
|-|-|-|
| 1 | LLM 调用频次变化 | 触发频次升（停顿段数≈对话轮数），但单轮 token 降（窗 2h→1h、归并候选 20×200字→5×100字、无轮内重试）：**频次×单价的乘积与现状同量级**。最坏模式（稀疏拉扯每条一停顿）重喂≈每条一次窗喂，绝对量小（每群每天十几~二十条人消息）；再压可调大防抖窗，但会直接伤秒级时效——先不动 |
| 2 | 分析执行器单线程积压 | 3 群 × 每天几十次触发 × 每次 ~30-60s，单线程吞吐足够；队列深度日志观测，异常时降级为只走定时链（拔掉钩子调用即回退） |
| 3 | 去分块的行为回归面 | 幂等协议没变（归属标注在校验/拦截层原样），变的是输入形态：多话题同窗、无跨块衔接。**55 问基线必须抽测**：①追问归并进 dbId（mergeInto 无 msgIds 丢失）；②已标注历史不被重消费（无影子 issue）；③窗边缘追问不丢归并。回归通过前灰度只挂一个群 |
| 4 | msgIds 覆盖写老债（A6） | 按群串行守住现状假设；升级版本号列归二期（与 Q4 空答案重试、Q6 表结构债一并评审） |
| 5 | 事件/定时双链同时跑 | 全部碰面点由现有闸门覆盖（4.5 矩阵），无新做闸 |
| 6 | 回滚 | 拔钩子（一行 revert）/ 关闭 Trigger `@ConditionalOnProperty` 开关 → 回到定时批驱动；但**分块删除后 analyzeOnce 不可逆回到「切块版」**——回滚粒度是「触发方式」不是「分析形态」。切块代码删前先打 git tag，真要回切块走 revert 合码（低概率：幂等闸在标注层不在块层，理论可退化） |

## 9、Check List

- [x] **Apollo 配置**：新增 1 项 `roomie.msg-analyze.lock-ttl-seconds:1800`（带默认值，不配即 1800s）；`flow-hours` 2→1 改值；删 `block-gap-minutes`（随分块退役）；白名单同源复用现有项；防抖/轮询/重试/超时参数常量起步
- [x] **SQL 变更**：新建 `roomie_group_analyze_lock` 租约锁表（DDL 见 §7，已追加至 docs/project_tables.sql）——⚠️ 2026-12-15 随旧事项链下线，2026-12-16 已删表、DDL 移出
- [x] **新增开关**：`roomie.msg-analyze.trigger-enabled:true`（@ConditionalOnProperty 或 settings.isEnabled() 沿 ledger 先例 `agenda.ledger.enabled`）——灰度/回滚一键
- [x] **删代码打 tag**：BlockSplitter/blocks 形参/衔接段删除前 git tag `pre-unblock`（回滚锚点，§8 风险6）
- [ ] 上线顺序：合码（新组件 + handler 一行 + 瘦身版 analyzeOnce + 开关默认 true）→ 管理台降频两任务到 15~30min → 观测（触发日志 + 端到端延迟 + 55 问基线抽测）→ 稳定后摘除管理台旧节拍
- [ ] 验证清单：① 事件触发端到端延迟（目标 **<90s**：防抖 3s + 轮询 1s + 分析 30-60s）；② 连发 N 条只触发一次（日志数 fire 次数）；③ 机器人答案不 arm（观察 Leonis 推回后无新 fire）；④ 信号线丢（关 replySweep）时兜底 tick 接住；⑤ 重启后计时器丢、兜底扫走残留（模拟 kill -9 后等 30min）；⑥ 同群追问归类落 mergeInto 无 msgIds 丢失（对账+抽检）；⑦ **去分块回归**：多话题同窗分流正确（旧话题带标注不重消费、新话题落新 issue）、窗边缘追问归并不丢
- [ ] 回滚：开关 false → 回定时批驱动（分析为瘦身版形态）；真回切块形态走 `pre-unblock` tag revert；节拍恢复 5~10min

## 10、评审会议纪要

### 参会人员

QA:
开发:

### Todo List

（评审时填）
