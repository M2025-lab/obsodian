"""roomie_msg_issue.status 状态机全景图.

转移来源（代码锚点均为 eden-agenda）：
- insert:        RoomieMsgIssueDaoImpl:30 + toModel:460（出生 resolved false→0 / true→1）
- casStatus:     :113（受控闸门 from 不匹配即 no-op）
- 0→2:           MsgAnalyzeServiceImpl:723 回复抢答
- 2→0:           :731 回复链异常解锁 / :779 推送全败解锁
- 复活/判解:      mergeInto 尾部 :160 cas(快照→refresh.status)，依赖模型显式输出 resolved
- 断链A:         listPendingAutoReply 只有 issue_time 窗——复活行隔天出窗停 0 永不答
"""
import sys
sys.path.insert(0, "/Users/mirror/.claude/skills/drawio-diagram/scripts")
from drawio_builder import Drawio

d = Drawio(grid=10, save_dir="/Users/mirror/wiki/00.需求/roomie/drawio输出/")

TITLE_X = 60
d.title("roomie_msg_issue.status 状态机全景", TITLE_X, 20)
d.subtitle("写入通道仅 3 个：insert / mergeInto(selective 跳过 status) / casStatus —— 其余全是读", TITLE_X, 52)

# ── 顶部：写入通道（动作发起方） ──
top = d.container("写入通道（谁在写 status）", TITLE_X, 90, 1380, 100, color="grey")
xs = Drawio.distribute(3, 240, 60, TITLE_X, 1380)
insert_node = d.box("① insertSelective&#xa;新 issue 归类&#xa;toModel:460", xs[0], 130, 240, 50, color="grey")
merge_node = d.box("② mergeInto&#xa;归并刷新&#xa;status 恒 null 跳过", xs[1], 130, 240, 50, color="grey")
cas_node = d.box("③ casStatus&#xa;受控闸门 from→to&#xa;不中即 no-op", xs[2], 130, 240, 50, color="grey")

# ── 中部：三个状态节点 ──
S0 = d.box("status=0&#xa;待回复", 200, 380, 200, 80, color="blue")
S1 = d.box("status=1&#xa;已解决（终态）", 1000, 540, 220, 80, color="teal")
S2 = d.box("status=2&#xa;已回复（终态）", 1000, 280, 220, 80, color="green")

# 出生即 1 的入口（旁路，从 insert 直接到 1）
# 布局：0 居中偏左，2 右上，1 右下，回环边走外侧

# ── 转移边 ──
# 1) 出生 → 0：resolved=false（缺省即未解决）
d.arrow(insert_node, S0, "① 出生 resolved=false", color="#1565C0")
# 2) 出生 → 1：resolved=true，出生即终态永不回复（设计如此）
d.arrow(insert_node, S1, "① 出生 resolved=true（隔天出窗后无人答，设计如此）", color="#00695C")
# 3) 0→2 回复抢答
d.arrow(S0, S2, "③ 0→2&#xa;回复抢答 casStatus:723&#xa;不中=并发方在答，拒绝重入", color="#2E7D32")
# 4) 2→0 回复链异常
d.arrow(S2, S0, "③ 2→0&#xa;回复链异常解锁 :731&#xa;/ 推送全败解锁 :779（无限重试）", color="#C62828")
# 5) 0→1 归并判解
d.arrow(S0, S1, "③ 0→1 归并判解&#xa;mergeInto:160 cas(0→1)&#xa;需模型显式 resolved=true", color="#00695C")
# 6) 2→0 归并复活（主题断链所在）
d.arrow(S2, S0, "③ 2→0 归并复活 mergeInto:160&#xa;需模型显式 resolved=false&#xa;缺省→不复活（闸门在 prompt 侧）", color="#EF6C00")
# 7) 1→0 归并翻案复活
d.arrow(S1, S0, "③ 1→0 归并翻案复活&#xa;mergeInto:160 cas(1→0)&#xa;resolved 错判自愈通道", color="#EF6C00")
# 8) 2→1 归并判解
d.arrow(S2, S1, "③ 2→1 归并判解&#xa;cas(2→1)", color="#00695C")

# ── 底部：捞取侧断链标注 ──
bottom = d.container("捞取侧（谁在读 status）", TITLE_X, 660, 1380, 170, color="orange")
bx = Drawio.distribute(3, 420, 40, TITLE_X, 1380)
d.hollow_box("listPendingAutoReply&#xa;status=0 ∧ 橱木 ∧ 进度类&#xa;∧ issue_time ≥ 24h 窗&#xa;∧ 白名单群", bx[0], 700, 420, 100, color="red", dashed=True)
d.hollow_box("listRecentUnresolved&#xa;归并候选：不滤 status&#xa;issue_time desc 取前 10&#xa;（1/2 行仍可见带【已解决】标注）", bx[1], 700, 420, 100, color="orange")
d.hollow_box("断链 A：复活行 issue_time=首问时间&#xa;PM 隔天选择 → 出 24h 窗 → 停 0 永不答&#xa;修法：窗列换 gmt_modified（归并即刷新）", bx[2], 700, 420, 100, color="yellow")

d.save("roomie_msg_issue_status_machine.drawio")
print("saved")
