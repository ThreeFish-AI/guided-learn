# 读者探针题库（test-banks）

本目录放 [reader_probe.py](../../scripts/reader_probe.py) 用的预注册题库：每份材料一个 JSON 文件，写着这份材料的四测题与答案键。题库独立于被测运行，在生成任何被测成稿之前定稿并冻结；冻结后只许改 Skill 与成稿，不许按成稿改题或改答案键，否则量到的是文档拟合题库的程度（协议依据见 [调研文档 §7](../../../docs/research/skill-theory-and-practice-survey.md#7-评测方法论与统计规范)）。脚本把题库的 sha256 记进每次结果，新旧版本只在同一 sha256 的题库上配对比较。

## 格式

```json
{
  "material": "材料的可核对标识（如 arXiv 号加版本号）",
  "items": [
    {
      "id": "R1",
      "test": "read",
      "question": "题面",
      "key": ["要点 1", "要点 2"],
      "transfer_distance": null,
      "mode": "recall"
    }
  ]
}
```

| 字段 | 取值 | 含义 |
| :--- | :--- | :--- |
| `material` | 非空字符串 | 材料标识，写进结果文件，便于跨运行对账 |
| `items[].id` | 字母、数字、`_`、`.`、`-`，至多 32 字符，题库内唯一 | 题号，也用于产物文件名 |
| `items[].test` | `read`、`apply`、`listen`、`transfer` | 测项：读懂、看会、听知、学通（定义见 [lecture-format §4.2](../../../references/lecture-format.md#42-外行四测题型与命题准则-layperson-four-tests)） |
| `items[].question` | 非空字符串 | 题面，原样发给读者代理与判分代理 |
| `items[].key` | 非空字符串数组 | 答案键，每条是一个可二值判定的要点；判分代理逐条给 0 或 1，全部为 1 才算该次通过 |
| `items[].transfer_distance` | `surface`、`structure`、`boundary` 或 `null` | 迁移距离：只换表层细节、换掉场景只保深层结构、落在使用边界上；不是迁移题的写 `null` |
| `items[].mode` | `recall`、`recognition` | 作答方式：自己写出答案、从给定选项里认出答案；`recognition` 题把选项写进题面 |

## 施测规则

- 闭卷：每题只发题面与 [lecture-format §4.3](../../../references/lecture-format.md#43-外行读者代理作答准则-learner-subagent-protocol) 的固定作答准则，不给文档，量先验可答率；与被测文档无关，每个题库只跑一遍。
- 开卷：`read`、`apply`、`transfer` 题发开卷稿（成稿删去 `<details>` 块），`listen` 题发听稿（开卷稿再去代码、去图片、表格去结构、链接只留文字），规则对应 [final-polish §5.2](../../../references/final-polish.md#52-外行四测施测)，由脚本内置实现。
- 一题一调用：题与题之间互不可见，不会出现同卷题面互推答案的污染。
- 命题沿用 lecture-format §4.2 的命题准则：题面不内嵌答案依赖的机制前提，新输入与场景关键词不在被测成稿里出现。复述题（teach-back）的答案键写主线命题，一条一个要点。

## 最小样例

下面是一份两题题库，主题是通用常识，只用于 `--dry-run` 与零成本冒烟，不作评测数据。复制到 `.temp/` 下存成 JSON 文件即可使用。

```json
{
  "material": "示例材料：家用热水器的恒温控制（冒烟用）",
  "items": [
    {
      "id": "R1",
      "test": "read",
      "question": "为什么恒温控制要在水温到达设定值之前就减小加热功率？",
      "key": ["加热停止后，加热元件的余热还会继续让水温上升", "提前减小功率可以避免水温冲过设定值"],
      "transfer_distance": null,
      "mode": "recall"
    },
    {
      "id": "T1",
      "test": "transfer",
      "question": "能不能据此说这套控制方法也适用于没有温度传感器的老式热水壶？为什么？",
      "key": ["不能", "这套方法依赖持续读取当前水温，没有传感器就拿不到这个输入"],
      "transfer_distance": "boundary",
      "mode": "recall"
    }
  ]
}
```

运行示例：

```bash
python3 -I evals/scripts/reader_probe.py --doc docs/<成稿>.md --label new --bank .temp/bank.json --reader-model haiku --dry-run
python3 -I evals/scripts/reader_probe.py --doc docs/<成稿>.md --label new --bank .temp/bank.json --reader-model haiku --runs 3
```
