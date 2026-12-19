---
name: work-log
description: 工作日志记录与周报素材提取。当完成一项工作需要记进工作日志、用户说「记一下」「记个日志」「整理今天干了什么」「生成周报素材」「本周做了什么」，或写周报/述职需要按日期范围捞取工作条目时使用。目标文件 80.日报周报/工作日志.md。
---

# work-log — 工作日志记录机制

工作日志是周会/周报/述职的素材源：`/Users/mirror/wiki/80.日报周报/工作日志.md`（vault 根的 `80.日报周报/` 目录）。

**核心原则：实时记。** 一项有结果的工作刚完成就写，不等用户提醒、不攒到会话结束。纯问答/探索/中间步骤不记。

## 什么时候记

- ✅ 排查并得出明确结论
- ✅ 改完/落码一组代码（含编译/测试结果）
- ✅ 写完/定稿/大改一份文档或方案
- ✅ 评测出指标、实查确认事实、拍板一个决定
- ✅ 产出可复用的 SOP、脚本、工具
- ❌ 纯问答、闲聊、用户还没让做的事、没有结论的中间探索

## 怎么写

一条 bullet，一件事，格式：`- 做了什么 → 结果/产出`

- 记事实不记感受，不用修饰词
- 产出物写清名字（文档名、类名、指标数字、结论）
- 有用户拍板/纠偏的要写进去（这是决策记录）
- 同类话题的多条可以合成一条

示例（现有日志风格）：

```
- 写《scm-workbench-北京独立日历-技术方案》（`10.工作/技术方案/`）：上游 construction_calendar 加 city_code + 北京增量覆盖行 + queryCalendarDay 加 city 参数 merge（北京优先）；12 项改动清单 + 6 项风险 + 4 个待确认问题
- 实现猜你想搜缓存联动保存回复（eden-agenda）：GuessSearchService 新增 addQuestionReply 按单号读改写缓存；MsgAnalyzeReplySaveService.saveReply 落库后 try-catch 联动（失败只 warn）；GuessSearchServiceTest 9 用例全绿
```

## 怎么写入（用脚本，不要手改）

脚本：`/Users/mirror/wiki/80.日报周报/tools/append_worklog.py`

```bash
# 追加到今天的日期小节（自动新建小节、保持按日期倒序、同小节内自动去重）
python3 /Users/mirror/wiki/80.日报周报/tools/append_worklog.py --text "做了什么 → 结果/产出"

# 一次加多条（--text 可重复）
python3 /Users/mirror/wiki/80.日报周报/tools/append_worklog.py --text "条目一" --text "条目二"

# 补记到指定日期
python3 /Users/mirror/wiki/80.日报周报/tools/append_worklog.py --date 2026-12-18 --text "条目"

# 从 stdin 批量（每行一条）
echo "条目一
条目二" | python3 /Users/mirror/wiki/80.日报周报/tools/append_worklog.py --stdin

# 按日期范围提取素材（周报/述职用；含端点、按日期升序）
python3 /Users/mirror/wiki/80.日报周报/tools/append_worklog.py range --from 2026-12-14 --to 2026-12-20
```

脚本保证：

- 一天一个小节，标题 `## YYYY-MM-DD（周X）`，按日期倒序（最新在最上面）
- 当天小节不存在时自动插入到正确位置（「记录规则」等非日期小节不参与排序）
- 同一小节内完全相同的条目不会重复写入（幂等）
- 文件用 flock 加锁读写，避免并发写坏

只在脚本不可用时才手工 Edit：定位当天小节（没有就新建在最新日期小节之前），追加 `- ` 开头的行。

## 用户提问时怎么用

| 用户说 | 做什么 |
| --- | --- |
| 「记一下」/「记录这次」 | 把刚完成的事提炼 1-N 条 bullet，用脚本写入今天 |
| 「整理今天干了什么」/「生成周报素材」 | 用 `range --from 今天 --to 今天`（或本周一~周日）捞出条目，合并同类项成段落，不要自己编 |
| 写周报/述职 | 用 `range` 取对应日期范围的条目作为「本周工作及成果」素材 |

## 相关约定

- 周报在 `80.日报周报/周报/周报-YYYYMMDD-YYYYMMDD.md`；OKR 在 `80.日报周报/季度OKR-2026Q4.md`（更新保持原档形态）
- 深度沉淀走 `20.知识沉淀/` 7 段模板，别把日志当沉淀
- 不擅自 git commit/push
