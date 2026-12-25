# 云助理 Skill 任务交接

更新时间：2026-12-24
工作目录：`/Users/mirror/wiki`

## 0. 一句话任务

维护并验证 `~/Desktop/roomie-skills` 下的 5 个 Skill 和 `ORCHESTRATOR_PROMPT.md`：把项目经理群消息依次跑通「问题分析 → 判类型 → 落问题 → 生成回复 → 落回复」，并把用户口径固化到对应的 Skill 里。

当前状态：文档与脚本改动已完成并同步，待继续做端到端复测；存在一个必须先处理的测试分支枚举问题（见 §4.1）。

## 1. 用户口径（硬约束，不要违背）

- **分类只看项目经理原话**：`sender_type=2` 的消息，识别“项目经理想让云助理干什么”；忽略人工回复、处理结果，**意图不等于结果**。
- **分类是模型为主 + 规则校验 + 低置信人工队列**：平台只能调 Skill，所以分类规范写在 `roomie-issue-classify/SKILL.md`，校验脚本是 `classify_guard.py`。
- **8 类枚举**：
  - `MATERIAL_PROGRESS` 进度确认（type=2）
  - `MATERIAL_RECTIFY` 主材问题整改（type=1）
  - `CLOUD_CANCEL` 云助理操作取消（type=3）
  - `INSTALL_COORD` 约安装（type=5）
  - `URGE_EXPEDITE` 催办加急（type=6）
  - `RESCHEDULE` 改约改期（type=7）
  - `QUALITY_AFTERSALE` 质量售后（type=8）
  - `LIABILITY` 定责赔付（type=9）
  - `OTHER`（type=0）禁用。
- **分类决策树优先级**：质量事故 > 定责 > 取消 > 改约 > 催办 > 约安装 > 进度。转述取消判进度，催下单判催办。
- **就近原则**：约束属于哪个 Skill，就写在哪个 Skill 里；`ORCHESTRATOR_PROMPT.md` 只保留流程与编排边界，不重复业务判定规则。
- **最终回复只允许业务话术**：不得出现 Skill 名称/读取过程、工具/脚本调用、`issue_id`、问题落库或回复存档确认、重试/调试信息、环境接口等任何内部过程。
- **必须定位到唯一 project**：`save_reply.py` 的 `projectOrderId` **必填且不可为空**。定位顺序：
  1. 已有明确项目单号 → 直接用；
  2. 先用业主姓名 `homeownerName` 调 `order-search-by-name-address`；
  3. 多单/未命中 → 结合地址 `keyword` 再查；
  4. 没有地址或地址仍不唯一 → 取提问人（发送人昵称，即项目经理姓名），用 `search_orders` 做“业主姓名 + 项目经理姓名”检索/过滤，综合评定；
  5. 仍不唯一 → 列候选（编号 + 业主 + 小区 + 订单号尾号）请对方确认，不编造单号，不带空 `projectOrderId` 存档。
- **环境规则**：**所有查询走线上，只有保存走测试**。
  - 查询：`order-search-by-name-address` → `https://construction-agent-web.ke.com`
  - 保存：`save-problem`、`save-reply` → `http://eden-agenda.pandi.ttb.test.ke.com`
- **平台限制**：平台只能调 Skill，不能改分类/判定的 Prompt 结构；规范必须写进 Skill 文档和脚本。
- **未经用户要求不 git commit / push**（工作区改动先留着）。

## 2. 交付物与路径

### 2.1 最终交付目录（用户上传平台用）

`/Users/mirror/Desktop/roomie-skills/`

| 路径 | 作用 | 当前要点 |
|---|---|---|
| `ORCHESTRATOR_PROMPT.md` | 只描述 5 步流程与编排边界 | 6 条硬约束：新增“最终回复只允许业务话术”；订单须定位到唯一 project、`projectOrderId` 不可为空 |
| `roomie-issue-analyze/SKILL.md` | 读上下文、拆诉求、抽业主/品类/info/来源头 | 来源头含 `[msgId N]`；§5 委托 classify；§7 只抽中文品类词 |
| `roomie-issue-classify/SKILL.md` | 8 类分类规范、决策树、三步法 | 含 precheck/extract → 模型 → validate/queue |
| `roomie-issue-classify/scripts/classify_guard.py` | 分类规则校验、低置信入队 | 支持 precheck/extract/validate/queue 四模式；`--text` 可选 |
| `save-problem/SKILL.md` | 落问题行 schema、品类码表、questionType 枚举 | 品类约束写在本 Skill（不在 analyze）；含 `msgId` 提取规则 |
| `save-problem/scripts/save_problem.py` | 调测试环境 save-problem | 支持 `msgId`、位置 JSON、`jsonParams`、`--dry-run` |
| `roomie-reply/SKILL.md` | 订单定位、取数、回复格式、输出闸门、存档 | §三为四级订单定位；§5.1/§6 禁止内部过程；`projectOrderId` 不可为空 |
| `roomie-reply/scripts/save_reply.py` | 调测试环境 save-reply | 必填校验已包含 `projectOrderId` |
| `order-search-by-name-address/SKILL.md` | 按姓名/地址查订单 | 已补充“结合 `search_orders`”的多级定位说明 |
| `order-search-by-name-address/scripts/search_orders_by_name_address.py` | 线上订单查询脚本 | `DEFAULT_HOST = https://construction-agent-web.ke.com` |

交付目录保持 5 个 Skill + `ORCHESTRATOR_PROMPT.md`，不要往里面加 README 或临时说明文件。

### 2.2 同步源副本

编辑桌面文件后，还要同步到用户下载来源目录（并校验一致）：

| 桌面文件 | 同步目标 |
|---|---|
| `roomie-issue-analyze/SKILL.md` | `/Users/mirror/Downloads/问题分析skill (1)/roomie-issue-analyze/SKILL.md` |
| `save-problem/SKILL.md`、`save-problem/scripts/save_problem.py` | `/Users/mirror/Downloads/问题分析skill (1)/save-problem/...` |
| `roomie-reply/SKILL.md`、`save_reply.py` | `/Users/mirror/Downloads/roomie-reply 2/...` |
| `order-search-by-name-address/SKILL.md`、查询脚本 | `/Users/mirror/Downloads/order-search-by-name-address 2/...` |
| `roomie-issue-classify/SKILL.md`、`classify_guard.py` | `/Users/mirror/wiki/10.工作/自助查询数据/ai_reply_eval/roomie-issue-classify/...` |
| `ORCHESTRATOR_PROMPT.md` | `/Users/mirror/wiki/10.工作/自助查询数据/ai_reply_eval/ORCHESTRATOR_PROMPT.md` |

同步自检：

```bash
python3 /tmp/odin/cmp_desktop.py
```

## 3. 本轮已完成（2026-12-24）

- `roomie-reply/SKILL.md`：
  - §三重写为“已有单号 → 业主姓名 → 地址 → 项目经理姓名 + `search_orders` → 列候选”的四级定位流程；
  - 明确必须命中唯一 project，`projectOrderId` 为空视为未完成定位；
  - §5.1、§6.1、§6.3 新增“最终回复只能是业务话术、不得暴露内部过程”的硬约束与自检项；
  - §7 存档字段与例外同步：未唯一项目不得存档。
- `roomie-reply/scripts/save_reply.py`：`projectOrderId` 改为必填，缺字段返回 `缺少必填字段: projectOrderId`；已用 dry-run 实测。
- `ORCHESTRATOR_PROMPT.md`：新增“最终回复只允许业务话术”，订单定位强调必须唯一 project、`projectOrderId` 非空。
- `order-search-by-name-address`：环境改回线上 `https://construction-agent-web.ke.com`（脚本 `DEFAULT_HOST`、文档同步）；实测查询「邓惠林」成功返回订单 `825090812000004993`。
- 端点审计：当前 Skill 中仅 `save-problem` 和 `save-reply` 走测试域名，所有查询走线上。
- Desktop、Downloads、wiki 副本已同步并校验哈希一致。
- 工作日志已记录（`80.日报周报/工作日志.md`）。

## 4. 测试与运行环境现状

### 4.1 Java 代码分支（重要，先看）

仓库：`/Users/mirror/IdeaProjects/eden-agenda`

当前检出分支：`feat/roomie/ai-auto-reply-test`，HEAD `05167116 [紧急]: save-problem新增msgId`，工作区 clean。

**分支差异与风险：**

- 测试分支 `feat/roomie/ai-auto-reply-test`：
  - 有回放控制器 `MsgAnalyzeReplyReplayController`（仅本地/测试分支有）；
  - 有 `msgId` 相关改动；
  - **没有** 8 类枚举的 4 个新值。当前文件 `eden-agenda-base/.../enumeration/MsgIssueTypeEnum.java` 只有 5 类（OTHER/MATERIAL_RECTIFY/MATERIAL_PROGRESS/CLOUD_CANCEL/INSTALL_COORD）。当前 `target/classes` 编译产物也不含新枚举。
- 线上分支 `feat/roomie/ai-auto-reply-online`，HEAD `096edf4c [紧急]: save-problem新增枚举`：
  - 有 8 类枚举提交 `096edf4c`；
  - 已包含 `msgId` 提交 `94301d66`；
  - 没有测试分支的回放控制器。
- 结论：测试分支在合并 `92c0d32e` 时还没带上 `096edf4c`。**继续在测试分支验证 8 类之前，需要把 `096edf4c` cherry-pick/合并到测试分支并重新编译启动**；否则未知的 `URGE_EXPEDITE`/`RESCHEDULE`/`QUALITY_AFTERSALE`/`LIABILITY` 会走 `fromLlmCode` 兜底成 `OTHER(0)`。最终合并上线时也要确认两分支特性都已带上（枚举 + msgId + 回放）。

### 4.2 本地服务

- `8080`：IntelliJ 调试进程 PID `86126`，启动于 17:37，Spring profile `test`。
- `8081`：进程 PID `81117`，启动于 17:01，**可能是旧分支/旧类，不要作为当前验证服务**。
- 本地回放接口：

```http
POST http://localhost:8080/api/v1/open/roomie/msg-summary/replay/submit
Content-Type: application/json

{
  "msgId": "6656",
  "msgKey": "TEST-XXX",
  "senderId": "WX-被窝交付李龙",
  "senderName": "被窝交付李龙",
  "groupId": "910001000000000002",
  "groupName": "测试群",
  "text": "客户王宸家定制柜补货，帮我催一下，着急竣工"
}
```

- `/tmp/odin/submit_test3.py`、`retry_replay_one.py` 等脚本目前写的是 `localhost:8081`，继续测之前改到 `8080` 或重启正确服务。
- 远程测试环境 `eden-agenda.pandi.ttb.test.ke.com` 的 replay submit 返回 404（没有回放 controller）；远程 save-problem 接口可用。回放测试只能在本地。
- 重启注意：切分支/改枚举后必须重新编译并重启；不要用旧进程验证新类。之前 8081 就有过 `NoSuchMethodError` 的旧类问题。

### 4.3 测试库

- MySQL：`m10666.mars.test.mysql.ljnode.com:10666`
- 库：`agenda`
- 账号：`root` / `60E34F0eDb`（来自项目测试配置）
- Python `pymysql` 已安装。
- 核心表：
  - `roomie_msg_issue`：id, group_message_ids, group_id, sender_id, sender_type, type, question_type_name, material_code, material_name, homeowner_name, detail, status, source, agent_message_id, issue_time, gmt_create, gmt_modified
  - `roomie_msg_answer`：id, issue_id, project_order_id, reply_detail, gmt_create, gmt_modified
- 测试行集中在 id 6770+，继续测试前先 `SELECT IFNULL(MAX(id),0) FROM roomie_msg_issue`。
- 当前测试库观察（2026-12-24 18:xx）：
  - 6792–6799 是最近 8 类测试行，类型 6/8/9/5/3/3/2/2 均出现过；
  - **当前测试库已有类型 6–9 的行，但当前测试分支/编译产物不含新枚举**：这些行可能来自更早的部署/运行状态，不要据此认为当前分支可复现；
  - answer 缺失：`6789`、`6792`、`6798` 没有 answer 行；`6792`/`6798` 历史上是回复泄露内部过程导致未存档；
  - 6790–6799 中只有 `6791` 的 `project_order_id` 非空；`6771`、`6772` 也非空；其余大量为空（旧规则产物）；
  - `6795` 的旧回复是“还没定位到订单，请提供订单号或小区；……安装档期还没查到，建议人工核实”，混合了澄清与业务结论，不符合新的“定位不到就不生成业务结论/不存档”口径；
  - `6791` 的旧回复是列候选，但被存档并带了第一个候选单号，属于旧规则产物；
  - 这些都是测试数据，不要当生产结论。

### 4.4 奥丁与分类评测

- Odin 查询客户端：`10.工作/自助查询数据/ai_reply_eval/odin_client.py`，从本机 Edge 读取登录态，失效时用 CAS TGC 刷新；使用说明见同目录 `README.md`。
- 数据/评测产物都在 `10.工作/自助查询数据/` 下；临时脚本和中间数据在 `/tmp/odin/`（可能被系统清理，重要结论要落 wiki）。
- 分类评测脚本：`llm_classify.py`（8 类决策树 + 调用 WorkBuddy 流式 API）、`classify_guard.py`、`baseline_4type.py` 等。
- WorkBuddy API：`https://copilot.tencent.com/v2/chat/completions`，模型 `deepseek-v4.1-flash`，仅支持 stream，token 在 `~/.dsh/.credentials.yaml`。

## 5. 下一步建议（按优先级）

1. **先处理测试分支枚举缺失**：确认是否把 `096edf4c` cherry-pick 到 `feat/roomie/ai-auto-reply-test`，重新编译并重启 8080；否则 8 类测试结果不可信。
2. **重启后做一轮最小回归**：
   - 用 8 类样例各跑一条：催办→6、质量→8、定责→9、约安装→5、取消→3、改约→7、进度→2、主材整改→1；
   - 核对 `roomie_msg_issue.type/question_type_name`、`roomie_msg_answer` 是否写入、`project_order_id` 是否非空；
   - 检查最终回复是否只有业务话术。
3. **重点复测订单定位新流程**：找有多个同名订单的业主（如“王宸”），消息里不带地址，验证是否会用项目经理姓名 + `search_orders` 过滤；验证唯一命中时 `projectOrderId` 有值，仍不唯一时只输出候选/澄清且不调用 `save_reply`。
4. **补/重测历史缺口**：6789、6792、6798；确认 6795 那种“定位不到但仍然输出业务结论”不再出现；再决定是否回填/清理旧的空 `project_order_id` 测试行。
5. **回复日期准确性回归**：重点测“10 号周四”这类相对日期换算，必须用 calculator/工具返回；历史曾出现把 10 号答成 14 号的日期幻觉（相关 answer 行后来被更新过，仍需覆盖）。
6. 每次改完 Skill：同步 Desktop ↔ Downloads ↔ wiki，跑 `cmp_desktop.py`，并在 `80.日报周报/工作日志.md` 记一条。

## 6. 常用命令

```bash
# 同步校验
python3 /tmp/odin/cmp_desktop.py

# save_reply 必填校验 dry-run（应提示缺 projectOrderId）
cd ~/Desktop/roomie-skills/roomie-reply
python3 scripts/save_reply.py --dry-run '{"issueId":1,"reply":"测试回复"}'

# 带单号 dry-run（应 ok）
python3 scripts/save_reply.py --dry-run '{"issueId":1,"reply":"测试回复","projectOrderId":"123456"}'

# 线上订单查询
cd ~/Desktop/roomie-skills/order-search-by-name-address
python3 scripts/search_orders_by_name_address.py --params '{"homeownerName":"邓惠林"}'

# 看测试库最新问题/回复
python3 - <<'PY'
import pymysql
conn = pymysql.connect(host='m10666.mars.test.mysql.ljnode.com', port=10666, user='root',
                       password='60E34F0eDb', database='agenda', charset='utf8mb4',
                       cursorclass=pymysql.cursors.DictCursor)
with conn.cursor() as cur:
    cur.execute("""SELECT i.id,i.type,i.question_type_name,a.id aid,a.project_order_id,
                          LEFT(a.reply_detail,160) reply
                   FROM roomie_msg_issue i
                   LEFT JOIN roomie_msg_answer a ON a.issue_id=i.id
                   WHERE i.id >= 6789 ORDER BY i.id""")
    for r in cur.fetchall(): print(r)
conn.close()
PY

# 工作日志
python3 '/Users/mirror/wiki/80.日报周报/tools/append_worklog.py' --text '做了什么 → 结果/产出'
```

## 7. 重要文件与临时资料索引

- Skill 交付：`/Users/mirror/Desktop/roomie-skills/`
- 评估与文档：`/Users/mirror/wiki/10.工作/自助查询数据/`
  - 群聊记录/回复/准确率/错配清单/分类体系评估（`roomie_*.{md,csv,json}`）
  - `ai_reply_eval/`：Odin 客户端、评测脚本、8 类评测文档、classify Skill 副本
- 临时目录：`/tmp/odin/`
  - `cmp_desktop.py`：桌面与 Downloads/wiki 副本一致性检查
  - `submit_test3.py`、`retry_replay_one.py`：回放测试辅助脚本（注意端口 8081→8080）
  - `check_answer.py`、`check_6791.py`、`check_po.py`：测试库核对脚本
  - `llm_classification_8type.json`、`final_eval_8type.json`、`pm_classification_input.json`：分类评测中间结果
  - 注意：`/tmp` 可能被清理，关键结论已经或应落 wiki。

## 8. 坑与禁止事项

- 不要把查询接口改成测试环境（包括 `order-search-by-name-address`）；不要把保存接口改成线上。
- 不要只改 Desktop 而漏掉 Downloads/wiki 同步。
- 不要用 8081 的旧进程做当前验证；改代码/切分支后要重启 8080。
- 不要创建 `/tmp/eden-test` worktree（用户明确要求删除过，不要再用）。
- 不要在最终回复里暴露 Skill 读取、工具调用、`issue_id`、落库/存档确认、重试或调试过程。
- 不要在定位不到项目时编造单号或带空 `projectOrderId` 存档；先列候选/请补信息。
- 不要停在“只查了业主姓名”就放弃，必须按四级流程继续。
- 不要把分类判定规则写回 `ORCHESTRATOR_PROMPT.md` 或 `roomie-issue-analyze`（就近原则）。
- 不要用常识/经验补材料日期；没有工具返回就按“无时间”口径回复。
- 调研/查询数据时不要用 Odin 导出的 Excel/CSV（换行会拆行），用接口 JSON 分页拉取。
- 未经用户要求不要 git commit / push。
