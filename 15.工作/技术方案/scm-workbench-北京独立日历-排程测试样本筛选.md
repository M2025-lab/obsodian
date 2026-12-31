# 北京独立日历 - 排程测试样本筛选（张永杰 / 崔征云）

> 2026-12-30 生成 | 承接《scm-workbench - 北京独立日历 - 测试数据准备清单》进入测试阶段的样本选型
> 结论：
>
> **推荐 826102017000003651**
>
> （项目经理张永杰），备选 4 个，全部五项证据核验通过

## 1. 背景与筛选标准

上一轮推荐样本（826030315000004904 等 4 个）的 E2E 阻塞点：



* 3/4 样本在 artisan 库 **没有 construction\_schedule 排程数据**（本次核实）；

* 样本均不在 schedule\_project 白名单、edar-starlord 排程开关未放开。

本轮按新口径筛选：



1. **北京证据**：`indicator_project_order.qvyv='北京'` + `branch_code='V201601528'`，且 super\_order、项目中心 order\_house\_detail 的 `gb_code` 唯一为 110000（新代码按项目 gbCode 判定北京）；

2. **排程且上游有数据**：artisan 库 `delivery_process`（交付流程模板）+ `construction_schedule`（预排 / 正式 / 实际 / 调整多版本节点）均有记录；

3. **项目经理为张永杰或崔征云**（测试账号 26795960 / 2679560，便于前端以 PM 视角验证）。

## 2. 筛选漏斗（测试库实测）



| 步骤                                        | 结果                   |
| ----------------------------------------- | -------------------- |
| scm\_sdm.purchase\_order 中张永杰 + 崔征云的项目    | 591 个                |
| ∩ qvyv=' 北京 ' & branch\_code='V201601528' | 81 个（全部是张永杰；崔征云 0 个） |
| ∩ artisan.delivery\_process 有记录           | 40 个                 |
| ∩ artisan.construction\_schedule 有多版本节点   | 40 个（全部通过）           |
| ∩ super\_order.gb\_code 唯一 = 110000       | 39 个                 |

**崔征云说明**：库里姓名为 "崔征云"，仅 10 个项目、最新 2025-08-09；qvyv 均为宁波 / 重庆，且多数项目 gb\_code 混合（110000+310000），**无符合北京标准的项目**。若必须用她的账号测试，需另行造数。

## 3. 推荐样本：826102017000003651



| 核验项                                       | 结果                                                                                                                    |
| ----------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| 项目经理                                      | 张永杰（18800111554，账号 26795960）                                                                                          |
| 北京证据（workbench）                           | qvyv = 北京，branch\_code=V201601528，考核载体 32 行                                                                           |
| gb\_code（scm\_order.super\_order）         | 唯一 110000（19 张子订单）                                                                                                    |
| 项目中心（shuttle\_order.order\_house\_detail） | gb\_code=110000，北京市北京大区，北京被窝装饰有限公司                                                                                    |
| 上游 delivery\_process                      | template\_id=2112 /snapshot=2351，开工 2026-10-20，status=1，mtime 2026-10-20 17:59                                        |
| 上游 construction\_schedule                 | type 2/3/4/5/6 各 13 节点，实际排期 2026-10-20 → 2027-08-13                                                                   |
| 排程节点（type=3 实际排期）                         | 开工交底、技术交底（2026-10-20）→ 水电验收（2027-04-01）→ 瓦木验收（2027-04-29）→ 基装验收（2027-05-27）→ 竣工验收（2027-08-13）+ 7 个工艺节点，include\_cal=1 |
| 当前状态                                      | 不在 schedule\_project 白名单；indicator\_task\_dispatch\_node 0 条（干净，重算后可直接验证写入）                                           |

**选择理由**：上游数据最新、节点数最多（13 个）、验收节点齐全；干净无历史考核记录，E2E 重算后 diff 明确。

## 4. 备选样本（均通过全部核验）



| project\_order\_id | 采购单数 | 实际排期区间                 | 特点                                 |
| ------------------ | ---- | ---------------------- | ---------------------------------- |
| 826012312000002379 | 11   | 2026-01-23\~2026-06-29 | 跨 2026 春节 (2/3-2/28)+ 清明 + 五一，货单丰富 |
| 826012312000004077 | 11   | 2026-01-23\~2026-06-29 | 同上                                 |
| 826030910000000428 | 9    | 2026-03-09\~2026-08-03 | 跨清明 + 五一 + 端午，2026 年日历数据完整         |
| 826101511000003624 | 1    | 2026-10-15 起           | 与首选同批，开工更早几天                       |

> 若 E2E 重点验证「北京跳过日期 vs 全国」差异，备选 1/2/3 的排程落在 2026 年（节假日数据完整：春节 26 天、清明、五一、端午、中秋国庆），差异表现比首选更充分；首选的优势是数据最新。

## 5. 遗留注意点



1. **排程开关 / 白名单仍未放开**（老阻塞）：40 个候选均不在 schedule\_project 白名单。测试库可直接 `INSERT INTO scm_workbench.schedule_project(project_order_id) VALUES('826102017000003651')` 走 scheduleInit 路径，或推动 edar-starlord 打开 queryProjectInScheduleSwitch。

2. **2027 年日历数据缺口**：artisan.construction\_calendar 的 2027 年只有双休日 (96)+ 春节 (28)，无元旦 / 清明 / 五一 / 端午 / 中秋 / 国庆条目；跨 2027 的考核时间只跳春节和双休。若用首选样本验证节假日跳过，建议先补 2027 日历或改用 2026 年区间的备选。

3. pandi 环境上游 RPC（项目中心 houseDetail.gbCode）需在执行时确认返回 110000（本结论基于库内数据，未走 RPC 验证）。

## 6. 复核 SQL（只读）



```
-- workbench 测试库（10.228.1.254:31249，application-test.properties 的 SCM_MYSQL_MASTER_*）
SELECT DISTINCT qvyv, branch_code FROM scm_workbench.indicator_project_order
 WHERE project_order_id='826102017000003651' AND is_delete=0;
SELECT COUNT(*), GROUP_CONCAT(DISTINCT gb_code) FROM scm_order.super_order
 WHERE project_code='826102017000003651' AND is_delete=0;
SELECT COUNT(*) FROM scm_workbench.schedule_project WHERE project_order_id='826102017000003651';  -- 0=不在白名单
SELECT COUNT(*) FROM scm_workbench.indicator_task_dispatch_node
 WHERE project_order_id='826102017000003651' AND is_delete=0;  -- 0=干净

-- 上游库（m10666.mars.test.mysql.ljnode.com:10666，见 artisan-construction-dao/generatorConfig.xml）
SELECT template_id, template_snapshot_id, start_date, status FROM artisan.delivery_process
 WHERE project_order_id='826102017000003651';
SELECT type, COUNT(*) FROM artisan.construction_schedule
 WHERE order_id='826102017000003651' GROUP BY type;
SELECT gb_code, city_name FROM shuttle_order.order_house_detail
 WHERE project_order_id='826102017000003651';
```

## 7. 中间产物

筛选脚本与全量候选明细（40 个项目完整矩阵）已存会话工作区：

`final_matrix.json` / `upstream_check.json` / `schedule_check.json`（dbq 目录）