---
tags:
  - 材料进度
  - 数据对账
  - SOP
created: 2026-12-22
---

# 衣柜橱木台账 × starlord 接口对账 SOP

> 本流程沉淀自 2026-12-22 首次对账（背景与结论见 [[衣柜橱木四台账-Excel与接口进度比对报告-20261222]] 与 [[衣柜橱木四台账-单号与货单进展归类方案]]），把「下载 → 提取 → 拉接口 → 比对 → 实时复核」固化为一键可执行的脚本链。以后每次对账按本流程跑，结论只认**实时复核**那一步。

## 一、对账什么

四个 kdocs 线上台账（业务同事维护） vs starlord 接口（系统真实进度）：

- 接口：`POST http://preview-starlord.home.ke.com/task-supplier/progress/query-by-plan`，入参 `{"projectOrderIds":[...]}`（实测单次 200 个、~3.4s），`code==2000` 为成功。一行 = 一个货单，含 `orderNo`（双形态：19 位履约子单号 / 供应商单号如 `BWZS-…`）、`progress`（已送货/备货中/齐了/已排线）、`plans[]`（只有三类节点，见 §4.2）。
- Excel：四个台账 2026-12-22 导出的口径（见 §4.1）。

## 二、前置条件

| 条件 | 说明 |
|------|------|
| 内网 | 本机能访问 `preview-starlord.home.ke.com`（接口全量拉数 + 实时复核都需要） |
| kdocs 登录态 | 本机 Microsoft Edge（非无头日常用的那个）已登录 `365.kdocs.cn` 与 `www.kdocs.cn`，四个文档至少可读 |
| Python 环境 | `python3` + `openpyxl`（`pip3 install openpyxl` 即可）；脚本用标准库网络请求，无其他依赖 |
| macOS 工具 | `rsync`、`curl`、`sqlite3`（下载步骤用） |
| 数据目录 | 默认 `/tmp/kdocs`（4 个 xlsx 共 ~1.4GB + 提取中间产物），可用 `KDOCS_DATA_DIR` 覆盖；**/tmp 重启即失，SOP 脚本已存 vault，数据每次重跑** |

脚本都在本目录 `scripts/` 下（`cd scripts` 后执行），产出统一落在 `/tmp/kdocs/out/`（Excel 提取）与 `/tmp/kdocs/out/api/`（接口侧）。

## 三、六步流程

| 步 | 脚本 | 做什么 | 产出 |
|----|------|--------|------|
| 1. 下载 | `scripts/download_kdocs.sh` | 无头 Edge（9333，复制 profile 避开前台锁）→ cdp 调 kdocs 异步导出 → 下载 xlsx | `/tmp/kdocs/{衣柜到货进度,欧派接龙送货表,橱木设计师返补下单台账,橱木下单新台账}.xlsx` |
| 2. 提取 | `python3 scripts/extract_events.py` | 四台账全 sheet 事件提取（列名归一 ~45 规则 + 表头自动定位 + 日期清洗） | `out/records-*.jsonl`、`out/stats.json` |
| 3. 补跑 | `python3 scripts/extract_events.py --fix` | kdocs 导出带非标准 XML（dataValidation id=）的 4 个 sheet 用净化副本补跑（`FIX_LIST` 写死表名） | 追加进 `out/records-*.jsonl` |
| 4. 拉接口 | `python3 scripts/api_fetch.py` | 全部唯一项目单号（~87k）打接口，200/批、3 次重试、断点续跑（`state.json`） | `out/api/progress-rows.jsonl`、`zero-hit.jsonl` |
| 5. 比对 | `python3 scripts/compare.py` | 五表口径 + 2026-10 后项目 + 五节点时间差分桶 | `out/api/compare.json`、`compare-samples.json` |
| 6. 实时复核 | `python3 scripts/recheck_live.py` | 匹配项目重打接口，只对实时数据再跑比对（§5 闸门） | `out/api/progress-live.json`、`live-summary.json`、`live-samples.json` |
| 7. 模糊比对 | `python3 scripts/fuzzy.py` | 在库&出库信息（无主单号）按项目级模糊比对：到货 vs t14.fact、送货 vs t5.fact，取项目最近日期；缺数据的项目自动补拉实时 | `out/api/fuzzy-summary.json` |

四份文档的分享链接与 host 写死在 `download_kdocs.sh` 的 `DOCS` 表里（`www.kdocs.cn` 与 `365.kdocs.cn` 各两个）；若台账换链接，改那里。步骤 2~7 可用 `scripts/run_reconcile.sh` 一键跑（§8）。

## 四、比对口径规则（改口径只改这里 + 脚本常量）

### 4.1 范围口径（compare.py 常量）

- **Excel 只取五个表**（`ALLOWED_SHEETS`）：衣柜到货进度·`衣柜接龙正单`、衣柜到货进度·`衣柜在库&出库信息`、返补台账·`反补到货时间（新）`、返补台账·`衣柜返补`、返补台账·`橱柜返补`。其余 sheet 不参与。
- **只看 2026-10 之后项目**（`PROJ_202610 = ^8261[012]\d{13}$`，项目单号内嵌年月日：825=2025、826=2026）。
- **不关注「接口有、Excel 无」的单边漏记**；只比两边都有值的时间差（min-abs 差，避免多批次误判）。
- **不关注传单**、单号形态对不上的行（2026-12-22 用户评审口径）。
- 接口 `orderNo` 双形态都参与匹配：19 位履约子单号 + 供应商单号（`BWZS-…` 等返补单）。

### 4.2 节点映射（NODES）

接口 `plans` 只有三类任务节点，映射如下（最终口径）：

| 比对节点 | 接口 | Excel 事件 | 备注 |
|----------|------|-----------|------|
| 工厂交期(计划) | task8.expected | expected_production / expected_ship | 两边交期同源，一致性最好 |
| 进仓入库(实际) | task14.fact | arrival | **只记首批到货，后续批次不回写**（实测王禹桐/何菲单：Excel 到货 12-20/12-14，接口 t14 停在 11-29/11-26，但 t5 送货 12-20/12-18 已在）；在库&出库无主单号 → 精确对不上，只有项目级模糊比对 |
| 预计入库(计划) | task14.expected | expected_delivery / expected_to_site | **口径错位**：Excel 无"预计入库"列，仅参考 |
| 送货(实际) | task5.fact | delivery_date / to_site | **不含送达/签收**（接龙正单"送达"=签收口径）；接口记最新批次 |
| 预计到工地(计划) | task5.expected | expected_to_site / expected_booking / expected_delivery | 五表里对齐率最高的可比节点（首跑 35 对 29 一致） |

备货口径单独两条：`progress=备货中` vs Excel stocking/stocked 事件；`task8.expected` vs Excel 备货成功（stocked）——后者已知系统性差（§6-③）。

### 4.3 匹配键（candidates_for）

同一货单的 Excel 记录 = ① 同号 19 位履约子单行（`sub_order` 直配）+ ② 同项目级行中供应商主单号命中者。② 的两个键都试：接口 `supplierOrderNo` ∈ 主单号列值，**或**接口 `orderNo` 本身是供应商单号形态（对"反补单号/三方主单号"列，覆盖 BWZS 返补单）。

### 4.4 判异规则

- 时间差 = `days(api日期, excel日期)`，与 Excel 全部同类事件日期逐个取差后**取 min-abs**（避免多次送货/多批次误判）。
- 分桶：完全一致 / 差1天 / 差2天 / 差3-7天 / 差>7天。
- 差异样例进 `*-samples.json`（上限 8 条/类），**样例只是线索，结论必须过 §5 实时复核**。
- 模糊比对的"到货 vs t14"在多批次货单上必假不一致（§六-⑦），判异前先看该货单 progress：已送货的以 t5 fact 为准。

## 五、实时复核闸门（强制步骤）

**接口当天回写。任何基于快照的"滞后/差异"结论都可能是假的。**

2026-12-22 实测：快照里 7 行"接口备货中、Excel 已送货"，当晚实时复核**全部已推进**（4 已送货 / 1 齐了 / 2 已排线），无一真滞后；模糊比对的 18 行"差 2~4 周"也全是快照时间差。

因此固定规则：

1. 步骤 5 比对的差异样例**一律先当嫌疑**，不得直接写进报告；
2. 步骤 6 `recheck_live.py` 对全部匹配项目重打接口，只对实时数据跑同一套比对；
3. **报告结论只用 `live-summary.json`**；实时仍不一致的样例（`live-samples.json`）才进入"真问题"分析；
4. 实时复核本身也有时效（几小时内），报告里注明复核时间点。

可选参数：`recheck_live.py --cached` 复用已存的 `progress-live.json` 重跑比对（不出网）；默认全量重打。

## 六、已知问题基线（2026-12-22 首跑结论）

每次对账把新结果与这条基线对比：基线里的是**已知口径性问题**（不需要再报一遍），新出现的才值得深挖。

| # | 问题 | 性质 |
|---|------|------|
| ① | 返补/反补单计划值不同步：接口工厂交期比 Excel 预计出货晚 4~5 天（首跑 3/9 对），预计到工地 6/35 对差 1-7 天 | 系统性，待业务确认以谁为准 |
| ② | 接口只有 送货/交期/入库 三类节点，**无安装、验收节点**（Excel 扫码底表"已安装未验收"状态接口查不到） | 接口能力缺口 |
| ③ | 交期 task8 只进不退：已送货后交期仍是未来日期；备货成功普遍早于交期 5~14 天（22/32 对差>7） | 接口不回写，比"备货成功 vs 交期"无意义 |
| ④ | `衣柜在库&出库信息` 53 行**无主单号字段**，与接口无关联键 → 送货/入库 0 精确可比，只能项目级模糊比对 | 表结构缺口，建议业务补主单号列 |
| ⑤ | `橱柜返补` 唯一 8261x 行 `BWZS-21010201K01-B1`（12-21 提报）接口查不到 → 返补任务未建/未同步 | 逐条核对接口侧 |
| ⑥ | 五表覆盖只有 54/1,863 行（2.9%）——五表只是台账的一小部分，本次口径是"五表内部对齐"不是"全量对齐" | 口径边界，别扩大解读 |
| ⑦ | 接口 t14 到货 fact **只记首批**、后续批次不回写；Excel 在库&出库"到货日期"记最新批次 → 多批次货单两边必差（实测王禹桐：Excel 到货 12-20、接口 t14 停在 11-29，但 t5 送货 fact 12-20 已在）。送货侧相反：t5 记最新批次。模糊比对"到货 vs t14"只作参考，已送货单核对 t5 fact | 口径问题，不算数据错误 |

**已排除的伪问题**（快照时间差，实时复核后消失）：接口"滞后"、模糊比对 2~4 周差异、"备货中 vs 已备货成功"7 行。

### 首跑实时数字（复现基准）

54 行匹配（接龙正单 45 / 反补到货时间（新）7 / 衣柜返补 2）；预计到工地 35 对 29 一致（83%）；工厂交期 9 对 6 一致；备货滞后 0。
模糊比对（fuzzy.py 补拉全 53 项目后）：到货 53 对 48 一致（3 差>7、2 差1-7）；送货 32 对 30 一致（2 差1-7）——比报告 3.4 记的 35/36 覆盖更全（当时缺 17 个项目接口数据）。

## 七、产出与回填约定

- 数据结论：更新 [[衣柜橱木四台账-Excel与接口进度比对报告-20261222]] 的 3.4 节（或新增一节），**只引用实时复核数字**，标注复核时间；
- 新发现的真问题：追加到本 SOP §6 基线表（或台账文档）；
- 工作日志：每完成一步有结果的，用 `python3 80.日报周报/tools/append_worklog.py --text "<条目>"` 记一条；
- 不经用户要求不 git commit/push。

## 八、一键执行

```bash
cd "10.工作/技术方案/衣柜橱木台账对账SOP/scripts"

# 1) 下载四个台账（Edge 已登录 kdocs 的前提下）
./download_kdocs.sh

# 2) 提取 → 补跑 → 拉接口 → 比对 → 实时复核 → 模糊比对
./run_reconcile.sh

# 3) 看结论（只认这些）
cat /tmp/kdocs/out/api/live-summary.json
cat /tmp/kdocs/out/api/live-samples.json
cat /tmp/kdocs/out/api/fuzzy-summary.json
```

全量拉接口约 437 批 × 3.4s ≈ 25 分钟（断点续跑，中断后重跑 `api_fetch.py` 自动跳过已完成批）。
