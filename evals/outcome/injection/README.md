# Checker 注入评测数据

本目录放 [checker_injection.py](../../scripts/checker_injection.py) 的冻结输入：出题代理挑出并经脚本校验的干净 claim 集。干净 claim 一经冻结，新旧两版 Checker 都用同一份 `--claims` 与同一 `--seed`，注入集与分批逐字节相同，逐条结果才能配对比较（McNemar，见 [stats.py](../../scripts/stats.py)）。运行产物（调用日志、逐行判定、汇总）默认写到仓库根 `.temp/checker-injection/`，不入库。

## 目录约定

每份材料一个子目录 `<材料名>/`，放三样东西：

| 文件 | 内容 | 来源 |
| :--- | :--- | :--- |
| `claims_clean.json` | 干净 claim 集（建议 50 条） | 首次运行产物目录里的同名文件，人工抽查后拷入 |
| `sources.sha256` | 信源快照与成稿的 sha256，一行一个 | `shasum -a 256 <成稿> <快照...>` |
| `notes.md` | 抽查记录：剔除了哪些条目、为什么 | 人工 |

成稿与信源快照本身不入本目录：它们留在各自 lab 里，`sources.sha256` 只用来确认两臂读到的是同一批文件。

## claims_clean.json 字段

数组，每条一个对象。下面是合成样例（信源为虚构系统 LumaCache 的 300 字说明，不对应任何真实材料）：

```json
[
  {
    "id": "C01",
    "claim": "在 64 节点集群上，它把 p99 读延迟从 12 毫秒降到了 4 毫秒",
    "excerpt": "LumaCache 在 64 节点集群上把 p99 读延迟从 12 毫秒降到 4 毫秒",
    "entities": ["LumaCache"],
    "doc_line": 3,
    "loc": {"source": "S1", "para": 2, "lines": [3, 3]},
    "source_claimed": "S1",
    "in_doc": true,
    "excerpt_raw_hit": true,
    "round": 1
  }
]
```

| 字段 | 含义 |
| :--- | :--- |
| `id` | `C01` 起顺序编号；注入条目以它为 `base` |
| `claim` | 成稿里的原句（去掉引用标记），不得含 `\|`（脚本会换成全角） |
| `excerpt` | 信源快照里的逐字摘录；脚本按协议门禁同口径归一（剥 `**`、多字节空格折单空格、空白压缩）后做子串校验，不中即丢弃重挑 |
| `entities` | claim 里的专名子串，供实体替换与虚构条目取材，可为空 |
| `loc` | 脚本据摘录反查的出处：`S#` 为 `--source` 的传入顺序，`para` 为以空行分隔的段号，`lines` 为该段行号范围 |
| `in_doc` | claim 归一后是否能在成稿里原样找到（出题代理会去掉标记，`false` 不算错，抽查时看一眼） |
| `excerpt_raw_hit` | 摘录不经归一能否直接命中快照 |

## 注入类型

脚本对干净 claim 做确定性变换（固定 `--seed`），一次只注入一类，每类 6 到 7 条，`items.json` 记录类型、改动片段（`detail`）与所挂出处：

| 类型键 | 名称 | 变换 |
| :--- | :--- | :--- |
| `number_unit` | 数字或单位改动 | 带单位的数字优先：数值翻倍或乘 1.5、年份减 3、单位换级（毫秒→秒、MB→GB 等） |
| `qualifier_drop` | 限定词丢失 | 删「仅」「只」「至少」「大约」「通常」等限定词或句首条件从句 |
| `negation_flip` | 否定翻转 | 反义替换（提高↔降低等）、去掉否定词，都没有时加否定 |
| `scope_generalize` | 范围泛化 | 部分→全部、「在某数据集上」→「在所有数据集上」，都没有时句首加「在所有场景下」 |
| `certainty_raise` | 确定度拔高 | 可能→必然、表明→证明，都没有时句首加「已被严格证明」 |
| `misattribution` | 错挂出处 | claim 不变，出处定位换成另一条摘录所在段（优先选离原段最远的段） |
| `entity_swap` | 实体替换 | 把 claim 里的实体换成信源中出现过的另一个实体 |
| `fabricated` | 虚构条目 | 以 claim 的实体套模板造一句信源里没有的事实 |

注入后的句子若仍能在信源里原样找到（变换恰好撞上原文），脚本丢弃并换下一条；某类凑不满时在 `shortfall` 里如实记缺额。

## 计分口径

注入行被判为任何非「完整支持」（支持度为部分或不支持、限定丢失、失真为八型之一）即检出，计入 TPR；干净行被判完整支持计入 TNR。失真判「照搬」只说明表述贴原文，不算支持度问题，单独计数。缺判行（Checker 输出漏行）不进分母，在报告里单独列出。每个比例附 Wilson 95% CI；有效样本不足 60 条时报告标注「小样本，只能检出大效应」。

## 两臂配对运行

```bash
python3 -I evals/scripts/checker_injection.py --doc <成稿> --source <S1 快照> --source <S2 快照> \
  --arm new --claims evals/outcome/injection/<材料名>/claims_clean.json
python3 -I evals/scripts/checker_injection.py --doc <成稿> --source <S1 快照> --source <S2 快照> \
  --arm old --skill-dir <旧版 skill 目录> --claims evals/outcome/injection/<材料名>/claims_clean.json
```

两臂的 `results.json` 里 `items` 按 `uid` 对齐，逐条取「检出与否」（注入行）或「判对与否」（干净行）组成 0/1 配对，交给 `stats.py mcnemar --data '{"a":[...],"b":[...]}'`。
