---
name: roomie-msg-issue-classify
description: 群消息归类结果的输出结构约束——只规定 issues + noiseMsgIds 的 JSON 形状、字段类型、枚举取值与"只吐 JSON 本体"的硬约束，不涉及怎么判。当需要按固定 schema 输出群消息问题清单时使用。
---

# 输出结构约束

**判定口径一律以 prompt 为准**（业务问题定义、合并与拆分、questionType×category 的判法都在 prompt 里）。本 skill 只管一件事：**结果长什么样**。

## 一、只输出 JSON 本体

- 禁止 ```json 围栏，禁止任何解释文字，禁止思考过程
- 输出必须能被 `JSON.parseObject` 直接解析
- 所有字段名带双引号
- 顶层只有 `issues` 和 `noiseMsgIds` 两个键，不加别的

## 二、schema

```json
{
  "issues": [
    {
      "detail": "一句话写清业主、地址、供应商、品类、任务类型、诉求与当前进展",
      "homeownerName": "张三",
      "category": "WOOD_CABINET",
      "questionType": "MATERIAL_PROGRESS",
      "mergeIntoId": null,
      "involvedMsgIds": [18, 24, 25],
      "firstAskMsgId": 18,
      "resolved": true
    }
  ],
  "noiseMsgIds": [30, 31]
}
```

## 三、字段类型

| 字段 | 类型 | 约束 |
|---|---|---|
| `detail` | string | 非空；原文出现"地址X号楼X单元X"时原样带入 |
| `homeownerName` | string | 原文没出现业主姓名时填 `""`（空串，不是 null、不是省略） |
| `category` | string | 枚举码，见下 |
| `questionType` | string | 枚举码，见下 |
| `mergeIntoId` | int \| null | 只填【归并候选】里的 dbId；没有则 `null` |
| `involvedMsgIds` | int[] | 纯整数，**不带 `msg` 前缀、不带引号** |
| `firstAskMsgId` | int \| null | 纯整数，且必须是该 issue 的某个 involvedMsgIds |
| `resolved` | bool | `true`/`false`，不是字符串 `"true"` |
| `noiseMsgIds` | int[] | 纯整数数组 |

## 四、枚举

- `questionType` 只能取：`MATERIAL_RECTIFY` / `MATERIAL_PROGRESS` / `CLOUD_CANCEL` / `INSTALL_COORD` / `OTHER`
- `category` 只能取：`WOOD_CABINET` / `OTHER`
- 填英文枚举码，不填中文，不自造值

## 五、编号规矩

- 消息行行首的 `msgN` 中，N 就是编号本身；输出只填 N，不填 `msgN`
- 拆并前后编号不重不漏
- 同一条消息**必须且只能**落在 issue 或 noise 之一，不得两边都出现，也不得两边都没有

## 六、自检

```
python3 .agents/skills/roomie-msg-issue-classify/scripts/check_output.py \
  --messages <本批消息文件> --output <输出 JSON 文件>
```

退出码 0 才算结构合格。脚本只校验结构（解析、枚举、字段类型、编号不重不漏），不评判判定对错。
