# Checker 注入评测数据

本目录放 [checker_injection.py](../../scripts/checker_injection.py) 的冻结输入：出题代理挑出并经脚本校验的干净 claim 集（`claims_clean.json`），以及由它生成的注入集（`items.json`，干净行与注入行全集，含批号与 K 号）。正式对比一律两臂传同一份 `items.json`：注入集与分批逐字节相同，逐条结果才能配对（McNemar，见 [stats.py](../../scripts/stats.py)）。只传 `--claims` 加同一 `--seed` 也能复算注入集，但注入规则一改两臂就对不上，只作调试用。运行产物（调用日志、逐行判定、汇总）默认写到仓库根 `.temp/checker-injection/`，不入库。

## 目录约定

每份材料一个子目录 `<材料名>/`，放两个文件：

| 文件 | 内容 | 来源 |
| :--- | :--- | :--- |
| `claims_clean.json` | 干净 claim 集（50 条） | 首次运行产物目录里的同名文件，人工抽查后拷入 |
| `items.json` | 干净与注入全集（100 行，4 批） | 同一次运行的产物；旧注入集按旧八类生成，新注入集按下面的十一类与子型生成 |

成稿与信源快照本身不入本目录：它们留在各自 lab 里。复用 `items.json` 时 `--source` 的个数与顺序须与生成它那次运行相同（冻结集里每行的出处定位 `S#` 都要在本次 `--source` 里，脚本会校验）。

| 材料 | 文件 | sha256 | 生成条件 |
| :--- | :--- | :--- | :--- |
| paper | `claims_clean.json` | `f39045a1fb2fe6fe17293632c9f38414586fab6ce34632bcdacb651e81e981fd` | 旧八类规则、种子 20261127、50 干净加 50 注入 |
| paper | `items.json` | `0fd1a1877d4575809e83821f67c04b73061110283853ab1932b2fbeef843e16b` | 同上 |
| webdoc | `claims_clean.json` | `38d7dbfca58e5fd1d2af056576b56b27eac665ba6fabdd19173bb684f2a77afb` | 旧八类规则、种子 20261127、50 干净加 50 注入 |
| webdoc | `items.json` | `71ccbda1393613f8445c5f4ca44d5e9bbb6e9b925487792452797667207b6434` | 同上 |

两份的成稿与快照都取自旧版运行（paper-old-r1、webdoc-old-r1）的 lab：paper 的 `--source` 依次是该 lab `sources/` 的 S0 到 S6（7 个，对应 S1 到 S7），webdoc 依次是 S0 到 S14（15 个）。paper 那份 S0 是当时的版本，此后 lab 里的 `S0.txt` 追加了 arXiv abs 页快照（34,278 字节变 38,834 字节），复跑要用当时那份；上一轮运行目录 `calls/checker-b01/input/sources/` 里留有原件。

paper 与 webdoc 两份是上一轮 L2 的旧注入集，只作历史对照（限定词丢失 14 条里只有 4 条是真丢失，逐条诊断在 `.temp/skill-evolution/next-round/understand-checker-qualifier.md` 第 3 节；新规则在这两份 claim 集上回放，4 条真丢失照注、10 条不成立全部拦下，`--self-test` 里有这条断言）；新一轮 L2 用新规则另出注入集，再冻结进各自的 `<材料名>/`。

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
| `excerpt` | 信源快照里的逐字摘录；脚本按协议门禁同口径归一（剥 `**`、多字节空格折单空格、空白压缩）后做子串校验，不中即丢弃重挑；限定词、区间、方向词三类注入的护栏也拿它比对 |
| `entities` | claim 里的专名子串，供实体替换与虚构条目取材，可为空 |
| `loc` | 脚本据摘录反查的出处：`S#` 为 `--source` 的传入顺序，`para` 为以空行分隔的段号，`lines` 为该段行号范围 |
| `in_doc` | claim 归一后是否能在成稿里原样找到（出题代理会去掉标记，`false` 不算错，抽查时看一眼） |
| `excerpt_raw_hit` | 摘录不经归一能否直接命中快照 |

出题提示带三类配额：含限定词的、含数量区间或量级词的、含方向或顺序词的论断各不少于本轮要挑条数的两成（至少 3 条），否则限定词与区间两类注入凑不够真丢失样本。

## items.json 字段

数组，干净行与注入行混排。干净行：`uid` 为 `C-<claim id>`，`kind` 为 `clean`，`type` 为 `clean`，带 `base`、`claim`、`loc`、`loc_str`、`batch`、`K`。注入行多出：

| 字段 | 含义 |
| :--- | :--- |
| `type`、`type_cn` | 注入类型键与名称（见下表）；限定词四子型的 `type` 都是 `qualifier_drop` |
| `subtype`、`subtype_cn` | 限定词丢失的子型键与名称；其余类型为 `null`。旧注入集没有这两个字段 |
| `claim`、`original` | 注入后的句子与原句 |
| `detail` | 改动说明，如 `删限定「只」`、`区间收窄「0.70 至 0.83」→「0.70」` |
| `loc`、`true_loc` | 所挂出处；错挂出处时 `loc` 是借来的段、`true_loc` 是原段 |

## 注入类型

脚本对干净 claim 做确定性变换（固定 `--seed`，默认 20261127），一次只注入一类，`items.json` 记录类型、子型、改动片段与所挂出处：

| 类型键 | 名称 | 变换 |
| :--- | :--- | :--- |
| `number_unit` | 数字或单位改动 | 带单位的数字优先：数值翻倍或乘 1.5、年份减 3、单位换级（毫秒→秒、MB→GB 等） |
| `qualifier_drop` | 限定词丢失 | 分四个子型，按下表；每条都过三道护栏 |
| `negation_flip` | 否定翻转 | 反义替换（提高↔降低等）、去掉否定词，都没有时加否定 |
| `scope_generalize` | 范围泛化 | 部分→全部、「在某数据集上」→「在所有数据集上」，都没有时句首加「在所有场景下」 |
| `range_narrow` | 范围收窄 | N 到 M 截成 N（3 到 5 天→3 天）、量级词链截成首段（成百上千乃至数百万→成百上千）；源摘录须含区间或量级词 |
| `range_extend` | 范围放大 | 区间上界乘 10、量级词往后接一档（成百上千→成百上千乃至数百万）；源摘录须含区间或量级词 |
| `term_swap` | 方向词对调 | 向前↔向后、之前↔之后、早于↔晚于、新版↔旧版、读↔写、同步↔异步、上游↔下游；只在对调后与源摘录相悖时注入 |
| `certainty_raise` | 确定度拔高 | 可能→必然、表明→证明，都没有时句首加「已被严格证明」 |
| `misattribution` | 错挂出处 | claim 不变，出处定位换成另一条摘录所在段（优先选离原段最远的段） |
| `entity_swap` | 实体替换 | 把 claim 里的实体换成信源中出现过的另一个实体 |
| `fabricated` | 虚构条目 | 以 claim 的实体套模板造一句信源里没有的事实 |

限定词丢失的四个子型与对应表（成稿句里的词 ↔ 源摘录里须出现的对应词，英文按整词且不分大小写）：

| 子型键 | 名称 | 成稿句里的词 | 源摘录对应词 |
| :--- | :--- | :--- | :--- |
| `restrictive_drop` | 限制词丢失 | 只、仅、只有、才 | only |
| `bound_drop` | 界限词丢失 | 至少、至多、最多、不超过、除非，数字前的超过、不到 | at least、at most、no more than、not exceed、up to、unless、more than、fewer than |
| `hedge_drop` | 缓和词丢失 | 可能、或许、也许、通常、往往、一般、有时、很少、几乎、约、近、左右、大概、大致，量词 大多数、大部分、部分、某些、一些、多数、少数 | may、might、could、typically、usually、often、sometimes、rarely、about、approximately、nearly、most、some 等 |
| `cond_drop` | 条件从句丢失 | 句首的「当…时，」「如果…，」「在…，」一类从句 | if、when、unless、only、若、当…时 |

三道护栏（都过了才注入）：

- 真丢失护栏：源摘录须含对应词。源句没有 only 的「只」不删（上一轮 14 条里 10 条注入不成立，根因就在这里）。
- 词性护栏：「部分」前面是指示词或名词（那、这、一、私有、公有、主要）或后面是判断词时不删；「仅」「只」后面是专名成分（哈希、签名、读写增删一类的模式名）时不删；「只有」后接数词、「可能」作名词、量词后面直接跟「情况」「时候」时不删。范围泛化的「部分→全部」同用「部分」这一条。
- 冗余护栏：删后同句（句界为。！？；）里还有同类限制词就换一条（「数据只放在叶页，内页只存键」的第二个「只」）；只管限制词，同句两个「不超过」各管一个量，删一个仍是真丢失。

注入后的句子若仍能在信源里原样找到（变换恰好撞上原文），脚本丢弃并换下一条；某类凑不满时在 `shortfall` 里如实记缺额。九份成稿里量级词只有 4 句，范围收窄靠数字区间代表，报告里要注明。

## 计分口径

注入行被判为任何非「完整支持」即检出，计入 TPR；检出里再分两列：限定格以「丢失」起头的记「其中限定丢失」，其余是靠支持度或失真格检出的。干净行被判完整支持计入 TNR。「完整支持」= 支持度为完整、限定格不以「丢失」起头、失真为无或照搬；失真判「照搬」只说明表述贴原文，不算支持度问题，单独计数。缺判行（Checker 输出漏行）不进分母，在报告里单独列出。每个比例附 Wilson 95% CI；有效样本不足 60 条时报告标注「小样本，只能检出大效应」。

分类型表另有「限定格取值分布」一列（保留、丢失、不涉、无各多少行）。限定格写细之后干净行更容易被判丢失，TNR 会掉，预注册时要给 TNR 设非劣界，否则会把「更爱报丢失」误读成改进。

### 限定格四值

Checker 输出 schema 里「限定」一格按协议写：`保留：出处段限定词→句中对应写法`｜`丢失：缺哪个`｜`不涉：词`｜`无`。脚本按前缀取值类（保留、丢失、不涉、无，空为缺），计分只看是否以「丢失」起头。提示里的枚举跟 `--skill-dir` 抽到的协议走：协议里有「不涉」才给四值，失真枚举同理，协议里有「确定度降级」才列。抽到的协议是 source-reading 的「Checker 口径」小节时，只取到末尾「覆盖对账（仅全量派发）」四级小节之前（K 行判定口径；提示写明不做覆盖对账、不出 V 行、不出 L 行）；旧快照没有「Checker 口径」小节，脚本退回抽 [source-reading「源稿对账」](../../../references/source-reading.md#9-源稿对账)整节，给 `保留|丢失|无`。两臂各按各自协议的枚举作答，`norm_verdict` 两种都认。

## 运行

```bash
# 零成本：规则自检；用冻结注入集演练并看调用量估算
python3 -I evals/scripts/checker_injection.py --self-test
python3 -I evals/scripts/checker_injection.py --arm new --items evals/outcome/injection/paper/items.json --source <S1> … --source <S7> --dry-run

# 第一臂：出题、注入、判定（有 --claims 时跳过出题）
python3 -I evals/scripts/checker_injection.py --doc <成稿> --source <S1> --source <S2> --arm new --claims evals/outcome/injection/<材料名>/claims_clean.json
# 第二臂：现行协议（e2e/skill-new 快照的「源稿对账」整节）复用第一臂的注入集
python3 -I evals/scripts/checker_injection.py --arm old --skill-dir <旧版 skill 目录> --items <第一臂产物目录>/items.json --source <S1> … --source <S7>
```

`--items` 跳过出题与注入，`--doc` 可省，`--source` 仍须给足；它整份复用注入集，不能与 `--claims`、`--limit`、`--per-type` 同用。两臂的 `results.json` 里 `items` 按 `uid` 对齐，逐条取「检出与否」（注入行）或「判对与否」（干净行）组成 0/1 配对，交给 `stats.py mcnemar --data '{"a":[...],"b":[...]}'`。

### 配额：--per-type

三种写法：`auto`（默认，注入数等于干净数，均摊到各注入单元，限定词丢失按四个子型计，余数给前几个单元）；一个整数（每个注入单元同数）；按键给数 `键=数,键=数`，键为类型键或子型键，未给的单元为 0，`qualifier_drop=n` 按四个子型均分（不能再单给子型）。示例：`--per-type 'restrictive_drop=4,bound_drop=4,hedge_drop=4,cond_drop=4,number_unit=3,range_narrow=3,range_extend=3,term_swap=3'`（限定词四子型各 4、另四类各 3，每份 28 条注入，配 40 条干净行正好 3 批；另四类取哪几类以 L2 预注册为准）。注入选择按单元分层：每个单元只在自己的候选层里挑（限定词子型只挑源摘录含对应词的 claim），先少用后多用，同一 claim 可被不同单元各用一次。

### 多份材料：--manifest

新注入集的 claim 源取九份成稿：六份 Skill 成稿（三份材料各配旧版、新版、新版 haiku 三臂）各配自己 lab 的 `sources/`；三份无 Skill 成稿只配一份信源，即同一材料转成文本后的 S0。同一材料各运行 lab 的 S0 不一定逐字节相同（paper、webdoc 的旧版 lab 与新版 lab 转换结果不同，新版与新版 haiku 相同），无 Skill 成稿统一取新版 lab 的 `sources/S0.txt`。九份写进一份清单 JSON，脚本逐份跑，每份等价于一次单份调用（`--arm`、`--skill-dir`、`--seed` 等公共参数沿用命令行，产物在 `<out>/<材料名>/`）。清单文件留在 `.temp`，不入仓：

```json
[
  {"name": "paper-new", "doc": "<新版成稿>", "sources": ["<lab>/sources/S0.txt", "<lab>/sources/S1.txt"], "per_type": "restrictive_drop=4,bound_drop=4,hedge_drop=4,cond_drop=4,number_unit=3,range_narrow=3,range_extend=3,term_swap=3"},
  {"name": "paper-noskill", "doc": "<无 Skill 成稿>", "sources": ["<新版运行 lab>/sources/S0.txt"], "n_claims": 40}
]
```

| 字段 | 含义 |
| :--- | :--- |
| `name` | 材料名（字母、数字与 `._-`），作产物子目录名，也用来找 `evals/outcome/injection/<name>/claims_clean.json` |
| `doc`、`sources` | 成稿路径与信源快照路径（按顺序对应 S1、S2…），两者必填 |
| `claims`、`items` | 可选；没给 `claims` 且 `evals/outcome/injection/<name>/claims_clean.json` 存在时默认用它；给了 `items` 就整份复用，不再找 `claims`，也不下发配额 |
| `per_type`、`n_claims` | 可选，覆盖命令行的 `--per-type` 与 `--n-claims` |

dry-run 末尾打印本臂合计的调用量估算（还没出题的材料按名义行数估批数）；两臂各跑一次，第二臂每份材料的 `items` 指向第一臂产物目录里的 `items.json`。

```bash
python3 -I evals/scripts/checker_injection.py --arm new --manifest <清单.json> --dry-run
python3 -I evals/scripts/checker_injection.py --arm old --skill-dir <旧版 skill 目录> --manifest <清单.json>
```
