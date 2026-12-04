# guided-learn 评测协议

这份文档写给以后维护本 Skill 的人：改了 SKILL.md 或 references 之后，用什么量、量多少、怎样算过。结论先行：评测分 L0 到 L5 六层，每层各自报指标、不合成单一分数；比例一律附 Wilson 95% CI，新旧版本在同一批输入上配对比较；调参用的数据与下结论的数据严格分开。改版后的实测数字写在评测报告 [skill-effectiveness-evaluation.md](../docs/research/skill-effectiveness-evaluation.md)，本文只记协议、用法与改版前基线。

## 1. 评测分层

| 层 | 回答什么问题 | 脚本或评测集 | 指标 | 样本量 | 判据 | 成本量级 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| L0 触发 | 该用本 Skill 的请求会不会触发，不该用的会不会误触 | [run_trigger_eval.py](scripts/run_trigger_eval.py)；[trigger-evals.json](trigger-evals.json)、[heldout-trigger-evals.json](heldout-trigger-evals.json)、[trigger-evals-v2-heldout.json](trigger-evals-v2-heldout.json) | 应触发召回率、不应触发误触率，分开报 | 现有三集 24、20、34 条，每条 3 次；协议设计值为正负例各至少 100 | 新版误触率上界不高于旧版加 5 个点，召回率下界不低于旧版减 5 个点 | 每条每次一次无头调用，启动到首个工具调用约 110 到 215 秒；单臂三集全跑约 240 次调用（含 3 条正向对照） |
| L1 门禁回归 | references 内嵌的门禁脚本拦不拦得住已知错误形态、会不会误报干净稿 | [gate_regression.py](scripts/gate_regression.py)；夹具与 mutation 在 [outcome/gates/](outcome/gates/) | mutation 检出率、干净变体误报率、入参误用 ABORT 率 | 424 个 mutation、14 次干净运行 | 静默通过 0、误报 0、干净夹具全绿 | 不调模型，全量约 10 分钟 |
| L2 Checker 错误注入 | 源稿对账的 Checker 能否判出注入的事实错误，又不冤枉干净论断 | [checker_injection.py](scripts/checker_injection.py)；冻结的 claim 集与注入集在 [outcome/injection/](outcome/injection/README.md) | 注入检出率（TPR，分「限定格判丢失」与「别处检出」两列）、干净判完整支持率（TNR），按十一类注入分列、限定词丢失再分四个子型，附限定格四值的取值分布 | 每份材料干净 50 条加注入 50 条；协议设计值为两类各 100 以上 | TPR 下界不低于 0.80，TNR 下界不低于 0.90；改后对现行的两臂对比另按预注册：限定词家族 TPR 配对差方向为升，TNR 按同一批干净行配对、下界不低于现行臂减 5 个点，其余四类（`--per-type` 示例里的 number_unit、range_narrow、range_extend、term_swap）TPR 不低于现行臂 | 每份材料出题与 Checker 合计 5 到 10 次调用，Checker 带只读工具、单次至多 900 秒 |
| L3 读者学习增益 | 只凭成稿，拿不到其他输入的读者代理能不能答对预注册题 | [reader_probe.py](scripts/reader_probe.py)；题库在 [outcome/test-banks/](outcome/test-banks/README.md)，现有六份：三份旧材料（Hybrid Clock、arXiv:2611.34662v1、SQLite 架构文档）加三份新的 held-out 材料（arXiv:2611.34615v1、colibri README、Cloudflare QuePaxa） | pass¹、pass³、闭卷先验可答率、normalized gain，按测项与迁移距离分层 | 每份材料 8 到 12 题，开卷每题 3 次，闭卷每个题库 1 遍 | 新版对旧版非劣：配对差的 95% CI 下界不低于事先定的非劣幅度 | 每份文档约「题数 × 次数 × 2」次调用（读者与判分各一），闭卷另计一遍 |
| L4 可读性盲评 | 同一信源的两份成稿哪份更好读 | [judge_pairwise.py](scripts/judge_pairwise.py) | 去平局的决定性胜率与含平局胜率、12 项检查表逐项通过率、机械字数比 | 每对 3 位判官、奇偶换序；pilot 30 对，确认性 200 个决定性比较 | pilot 胜率不低于 0.70，确认性胜率 CI 下界高于 0.50 | 每对「判官数」次调用 |
| L5 端到端 | 整条流水线跑完，交付的文档是否干净出闸、首测就过的比例多高、花了多少 | [evals.json](evals.json) 6 例；六份题库材料各跑一次完整流程，配 L3 与 L4 复测成稿 | 干净出闸率、首测通过率、已知局限率、每份通过文档的派发数与成本 | 6 例加 6 份材料，每臂每份材料至少 1 次；协议设计值 30 篇起步 | 干净出闸率非劣，成本不超预算；通过率到 100% 时加难 | 每次是一次完整六阶段执行，读者与 Checker 派发至多 12 次、验收前移与命题另记、判分另计，成本最高 |

L5 的数字直接取自每次运行写下的运行回执 `run-receipt.json`（字段见 [final-polish §6.1](../references/final-polish.md#61-运行回执)）：首测通过率取 `four_tests.first_pass`，干净出闸率取 `four_tests.clean_exit`，已知局限率取 `four_tests.known_limitations` 非空的运行占比，三者并列报告，不把有界闭合后的终态当成首测成绩。派发前预检修掉的可懂性缺陷取 `dispatches.pre_check_fixes`（预检候选数见 [final-polish §5.2](../references/final-polish.md#52-外行四测施测) 第 2a 步的 `PRE-CHECK:` 汇总行），与首测通过率对照看：预检把缺陷挡在派发前时，应看到首测通过率上升、`dispatches.total` 下降。

端到端评测分两段跑，材料、判据与预算事先定死。Stage 1：改后臂在四份材料（三份旧材料加一份新的 held-out 论文）上各跑 1 场，无 Skill 臂用上一轮与本轮的两份成稿、新的 held-out 论文补跑 1 场，改前臂用上一轮的成稿，配 L3（两个读者）与 L4（改后对无 Skill、改后对改前，另附 haiku 判官敏感性表），约 480 到 560 美元，跑完按预注册的四项判定：G1 字数（四场全过才算过：成稿减已登记补阙（最多按 800 计）不超过该场上限，上限等于用户给定值或按材料类型的默认档即论文类 10000、其余 6000，没有 `TIER MISMATCH`，`overflow_kind` 没有 `declared`，`words.draft_first` 非空，`WORDS OVER` 行与回执一致）、G2 盲评（只看改后对全部无 Skill 成稿：每项 21 次判定，决定性胜不少于 5 次，第 3、5、6、10 项各不少于 10 次；对改前臂的 12 次判定作副对照，不进门；第 5、10 项不过时先按判官理由分因）、G3 读者（SQLite 用去剔除口径，haiku pass¹ 不低于 0.55；论文 haiku 要点级不低于 136/150、opus 不低于 132/150；其余材料各格不低于上一轮改后臂）、G4 运行（四场成本合计与主会话事件数都不超过上一轮改后臂的 1.25 倍，四测派发触顶且留有未做项的不超过 1 份），G2 必过且其余至少过 2 项才进 Stage 2。另设只生成下一轮假设、不触发回退的哨兵：论文类任一读者要点级低于上一轮改后臂（分档仍不足）、任一材料听知 pass¹ 比上一轮少 1 次作答（删预告句有代价）、盲评第 12 项在 21 次里低于 14 次、第 2、7 项任一低于 10 次、两场以上出现 `MECH SHRUNK`。Stage 2：无 Skill、改前、改后三臂在三份旧材料和三份新的 held-out 材料上各跑 1 次，共 18 场，L3、L4 同步，约 1,330 美元，结论按材料类型的固定效应表述。

## 2. 判据与统计口径

统计口径以 [调研文档 §7.2](../docs/research/skill-theory-and-practice-survey.md#72-统计规范) 为准，各层的设计值见 [调研文档 §7.9](../docs/research/skill-theory-and-practice-survey.md#79-六层评估协议骨架)。

- **比例附区间**：一切比例都附 Wilson 95% CI，零失败或全过时另给 Clopper-Pearson 精确区间作对照；同一篇文档的多道题是一个 cluster，按题计的区间偏窄，报告里注明。
- **新旧配对**：新旧两版跑同一批输入，二元结果用 McNemar（不一致对数少于 25 时用精确二项），小样本连续差值用精确置换检验，差值区间用 paired bootstrap；每层预设一个主指标，其余指标用 Holm 校正。
- **不合成单一分数**：六层各报各的，触发、门禁、保真、学习增益、可读性、成本之间不加权求和；一层退化就是退化，不能拿另一层的进步抵消。
- **小样本只能检出大效应**：n 小于 60 时 [stats.py](scripts/stats.py) 会在输出里标注，并给出 80% 功效下可检出的最小效应；例如 30 对盲评只能检出不低于 0.75 的胜率。小样本上「没有显著差异」不等于「没有退化」，报告照写区间。

## 3. in-sample 与 held-out 纪律

- **触发集**：[trigger-evals.json](trigger-evals.json) 与 [heldout-trigger-evals.json](heldout-trigger-evals.json) 都参与过 description 调参，视为 in-sample，只用来查回归；[trigger-evals-v2-heldout.json](trigger-evals-v2-heldout.json) 是 held-out，评完之前不得拿来调 description。评完之后它也转为 in-sample，下一轮调参要另建新集。
- **端到端材料**：Hybrid Clock、arXiv:2611.34662v1 与 SQLite 架构文档是三份旧材料，成稿与 lab 已用来审规约、定改法，视为 in-sample（Hybrid Clock 另与 [evals.json](evals.json) 第 2、4 条同源），只作回归参照；arXiv:2611.34615v1、colibri README 与 Cloudflare QuePaxa 是三份新的 held-out 材料，题库先冻结、后出成稿，结论以这三份为主。
- **预注册题库**：题库在生成任何被测成稿之前定稿并冻结，冻结后不得按成稿改题或改答案键（规则见 [test-banks/README.md](outcome/test-banks/README.md)）；新旧版本只在同一 sha256 的题库上配对。
- **先闭卷后开卷**：看任何开卷结果之前，先把闭卷基线跑完，并按闭卷结果定下剔除清单（先验可答的题不计入开卷结论）；开卷结果出来之后不再改剔除清单。
- **量具冻结**：作答准则与 12 项检查表这类量具，所有臂取自同一份冻结快照（见第 5 节），被测的只有成稿或 Skill 本身。

## 4. evals.json 的断言约定

每例有两个断言数组：`expectations` 只放结果类断言，描述交付物与运行回执是什么状态（四测终态、未过项是否在首段列明、对账计数、保真核对输出、浏览器终扫结果等）；`diagnostics` 放过程合规类断言，描述 Agent 怎么做（lab 产物在场、派发输入面、预检跑过等），只作诊断信号，不计入通过率。标准评测运行器（skill-creator 的 grader）只读 `expectations`，多出的 `diagnostics` 字段不影响运行；需要诊断时，由维护者对照 transcript 与 lab 目录另读。

- **为什么分开**：过程做到了不等于读者读懂了；把过程断言计入通过率，会让「步骤齐全但四测全败」的运行拿高分。结果断言里最关键的一条是四测终态全为 pass（`four_tests.clean_exit` 为 true），以已知局限闭合的测项不算通过。
- **断言对照现行条文写**：每条断言点名所依据的 references 小节（如 final-polish §5.3、browser-hygiene §11），节号以现行文件为准；references 改了口径或节号，同步改断言，lint 不比对断言内容。
- **例数**：任务评测集 6 例，id、prompt、files 冻结，仓库根 README 写明例数，lint 会对账。
- **已知局限**：6 例的 `files` 都为空，依赖在线材料；第 1 例的「当前仓库」取决于运行目录，第 6 例的降级路径要求运行环境没有 pdftotext。重复运行之间的差异分不清是 Skill 变了还是材料变了时，以 L3 到 L5 用冻结快照的结果为准。

## 5. 嵌套会话与量具的统一约定

所有经 `claude -p` 起嵌套会话的脚本都按下面这组约定运行，新写的评测脚本照此实现：

- **环境**：子进程去掉 `CLAUDECODE` 与 `CLAUDE_CODE_ENTRYPOINT`，设 `API_TIMEOUT_MS=1200000`；读者、判官、Checker 代理另设 `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` 与 `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1`，不加载任何 CLAUDE.md；settings 一律带 `disableAllHooks`，cwd 是只放该代理所需文件的空目录。
- **技能名**：触发评测把候选装成独立技能名（`--skill-name`），并用 `skillOverrides` 关掉原名，避开用户级同名技能遮蔽；安装名本身是触发信号的一部分，新旧两臂用同一个安装名，靠 `--skill-dir` 与 `--label` 区分。
- **模型与推理档位显式钉住**：读者探针的判分代理与 Checker 默认 sonnet，盲评判官默认 opus，effort 默认 high，读者模型必须显式传 `--reader-model`；三者都在脚本里写死默认值，不随宿主设置漂移，新旧两臂必须用同一组模型。所用模型名写进各脚本的结果文件。
- **量具钉到同一快照**：[reader_probe.py](scripts/reader_probe.py) 的作答准则取自 [lecture-format §4.3](../references/lecture-format.md#43-外行读者代理作答准则-learner-subagent-protocol)，[judge_pairwise.py](scripts/judge_pairwise.py) 的 12 项检查表取自 [final-polish §5.1](../references/final-polish.md#51-盲评)；两者都用 `--skill-dir` 指到同一份冻结快照，所有臂一致，结果里记量具 sha256。[checker_injection.py](scripts/checker_injection.py) 的 `--skill-dir` 是被测的协议版本，两臂各给各的，这是被测对象而不是量具。
- **并发与续跑**：并发不超过 3（[run_trigger_eval.py](scripts/run_trigger_eval.py) 默认 4，评测时显式传 `--workers 3`）。网关报错、超时这类瞬时失败只重跑失败的部分：checker_injection 在同一 `--out` 下不加 `--fresh` 即复用已成功的调用（只在 prompt 逐字相同时复用，注入集或协议改过的批次会重跑）；run_trigger_eval 可在同一 `--out` 下分 `--controls-only` 与 `--samples-only` 两段跑，`--reparse` 不调模型重算；measure_tokens 每量完一个采样就落盘。reader_probe 与 judge_pairwise 不支持断点续跑，作废样本记在 results.json，作废多时换一个 `--out` 整轮重跑。
- **后台运行**：需要真实模型调用的评测用 `nohup … &` 放后台并落日志，分次查看。

## 6. 各脚本用法

每个脚本的完整参数、输出与退出码写在脚本开头的 docstring 里，下面只给一条可照抄的命令（在仓库根执行；`python3 -I` 可换成 `uv run --no-project python -I`）。

| 脚本 | 一句话说明 | 命令 |
| :--- | :--- | :--- |
| [gate_regression.py](scripts/gate_regression.py) | L1：抽出 references 内嵌的门禁脚本，在合成夹具上逐个 mutation 实跑；`--awk` 换一种 awk 整轮重跑，`--compare` 与默认 awk 的结果逐条对比 | `python3 -I evals/scripts/gate_regression.py all --out .temp/guided-learn-eval/gates` |
| [lint_skill.py](scripts/lint_skill.py) | 仓内静态检查：站内链接与锚点、§ 指针、frontmatter、一段一行、evals 计数对账 | `python3 -I evals/scripts/lint_skill.py --repo .` |
| [run_trigger_eval.py](scripts/run_trigger_eval.py) | L0：触发召回率与误触率，先跑 3 条正向对照 | `python3 -I evals/scripts/run_trigger_eval.py --eval-file evals/trigger-evals-v2-heldout.json --skill-dir <候选目录> --skill-name gl-cand --label new --runs 3 --workers 3 --model sonnet` |
| [measure_tokens.py](scripts/measure_tokens.py) | SKILL.md 正文的 Token 实测，配对基线差值法，禁用工具与钩子 | `python3 -I evals/scripts/measure_tokens.py .temp/tokens.json <不含 CLAUDE.md 的空目录> SKILL.md` |
| [reader_probe.py](scripts/reader_probe.py) | L3：读者代理闭卷与开卷作答，grading 代理逐要点判分 | `python3 -I evals/scripts/reader_probe.py --doc <成稿> --label new --bank evals/outcome/test-banks/<材料>.json --reader-model haiku --skill-dir <冻结快照> --runs 3` |
| [judge_pairwise.py](scripts/judge_pairwise.py) | L4：同信源两份成稿的换序多判官盲评；`--pack` 另做真人校准的匿名出包，不调模型 | `python3 -I evals/scripts/judge_pairwise.py --a <旧成稿> --b <新成稿> --judges 3 --skill-dir <冻结快照>` |
| [reader_noninf.py](scripts/reader_noninf.py) | L3 的配对差与非劣判定：新成稿对各基线逐题配对，题级簇 bootstrap 区间，按预注册的判定词下结论 | `python3 -I evals/scripts/reader_noninf.py --new r4 --baseline r3,noskill,noskill2 --seed 20261204 --B 10000` |
| [stats.py](scripts/stats.py) | 各层共用的区间、配对检验、效应量、多重校正与样本量 | `python3 -I evals/scripts/stats.py mcnemar --data '{"b":2,"c":8}'` |
| [checker_injection.py](scripts/checker_injection.py) | L2：对干净 claim 做十一类确定性注入（限定词丢失分四个子型），派全新 Checker 判定；协议取「Checker 口径」小节、到「覆盖对账」小节前截断 | `python3 -I evals/scripts/checker_injection.py --source <S1 快照> --arm old --skill-dir <旧版目录> --items <新臂产物目录>/items.json` |

checker_injection.py 的给料方式与口径（完整参数见脚本 docstring）：

- `--claims` 跳过出题，对这份干净 claim 现场注入；`--items <items.json>` 整份复用冻结的注入集（含批号与 K 号），跳过出题与注入，`--doc` 可省、`--source` 仍须给足；`--manifest <清单.json>` 让多份成稿逐份跑，每份等价于一次单份调用，清单格式见 [injection/README.md](outcome/injection/README.md)。正式的两臂对比一律两臂传同一份 `--items`，注入集与分批逐字节相同，逐条结果才能做 McNemar。已知边界：`--items` 只校验冻结集里的 `S#` 都在本次 `--source` 里，不校验快照内容与生成那次一致，快照 sha256 没有随冻结集入仓；快照个数、顺序与内容按 [injection/README.md](outcome/injection/README.md) 手工对齐（paper 的 S0 要用当时那份），两臂用同一份快照时配对比较不受影响，受影响的只是与上一轮绝对数字的可比性。
- `--per-type` 定注入配额，三种写法：`auto`（默认，注入数等于干净数，均摊到各注入单元，限定词丢失按四个子型计）、一个整数（每个注入单元同数）、`键=数` 逗号分隔（如 `restrictive_drop=4,number_unit=3`，`qualifier_drop=n` 按四个子型均分）；与 `--items` 互斥。
- 限定格按协议取四值：`保留：出处段限定词→句中对应写法`、`丢失：缺哪个`、`不涉：词`、`无`，旧协议快照没有四值定义时给 `保留`、`丢失`、`无` 三值；注入行的检出分「限定格判丢失」与「别处检出」两列，报告附限定格取值分布。
- 限定词丢失（`qualifier_drop`）的注入行计分前先人工抽查一遍：真丢失护栏是词面命中，不分语义，源摘录里的 only 出现在「not only…but also」、May 作月份时，「只支持 UTF-8」「可能在 5 月发布」这类注入会被当成真丢失照注，进 TPR 分母后 Checker 不报就记成漏检。
- 协议文本从 `--skill-dir` 的 source-reading 抽「Checker 口径」小节，到其末尾的「覆盖对账（仅全量派发）」小节前截断；快照里没有这一小节时退回抽 source-reading §9 整节。抽取方式与协议 sha256 写进 results.json。

judge_pairwise.py 的出包模式写成 `python3 -I evals/scripts/judge_pairwise.py --pack <配对清单.json> --pack-out <出包目录>`，不调模型、不与 `--a`、`--b` 同用。脚本把清单里每对同材料的两份成稿按种子（默认 20261129）随机标成 X、Y，逐字节复制为 `pair<N>-X.md` 与 `pair<N>-Y.md`，钥匙并进出包目录上一级的 `blind-read-key.json`，没有记录表时生成一份空白的 `record.md`；维护者盲读后按记录表标记，用来核「判官在第 3、5、6、10 项的判定与维护者标记的一致率」，只报一致率，不据此写「判官可信」。清单格式见脚本 docstring。

先跑零成本的形态确认：reader_probe、judge_pairwise、checker_injection 与 run_trigger_eval 都有 `--dry-run` 与 `--self-test`，lint_skill 与 stats 有 `--selftest`；gate_regression 全程不调模型（见第 7 节）。

## 7. 门禁回归

[gate_regression.py](scripts/gate_regression.py) 按「文件、所在小节标题、小节内代码围栏序号」定位 references 里的 11 段 bash 围栏，其中 SR-01、SR-03、SR-04（source-reading）与 FP-04 到 FP-09（final-polish）9 段在合成夹具上实跑，SR-05（起 Chrome 的启动脚本）与 SR-06（含 kill、pkill、rm 的浏览器终扫）只抽取不执行。判定只看 stdout 的标签与计数，不看退出码。

- **运行顺序**：`all` 依次执行 extract、build-fixtures、gen-mutations、run、sr06-unit。单独跑 `run` 时，同一 `--out` 下必须先有 extract 与 build-fixtures 的产物，新的 `--out` 目录缺 `index.json` 时 run 直接 ABORT。
- **现行数字**（全量回归，夹具指纹 97e5c68921e7）：干净运行 14 次全绿；mutation 424 个，应报 262 个全部拦住（Wilson 95% CI 下界 0.986），静默通过 0；不应报 144 个，误报 0（误报率上界 0.025）；入参误用 22 个全部 ABORT；变换断言（FP-07 生成器产物、SR01-M10 转换结果、FP04-M125 登记例外与 5 条内置断言）23 个全部成立；SR-06 选进程单测 15/15 通过；SR-04 在 GNU sed 4.10 下重跑 116 次，判定与 BSD sed 全部一致。

| 脚本 | mutation | 应报 | 拦住 | 不应报 | 误报 |
| :--- | ---: | ---: | ---: | ---: | ---: |
| SR-01 | 22 | 19 | 19 | 2 | 0 |
| SR-03 | 23 | 20 | 20 | 3 | 0 |
| SR-04 | 116 | 73 | 73 | 42 | 0 |
| FP-04 | 125 | 81 | 81 | 43 | 0 |
| FP-05 | 20 | 10 | 10 | 10 | 0 |
| FP-06 | 17 | 12 | 12 | 5 | 0 |
| FP-07 | 21 | 4 | 4 | 2 | 0 |
| FP-08 | 23 | 14 | 14 | 9 | 0 |
| FP-09 | 57 | 30 | 30 | 27 | 0 |

入参误用计入应报，以 ABORT 为拦住；应报、不应报之外的 18 条是 expect 为 assert 的变换断言（FP-07 的 15 条、SR01-M10、SR04-M70 与 FP04-M125），连同 5 条内置断言单独计数。

- **夹具要点**：SR-01 的 html 干净用例运行前做首次运行预处理（删 `lab/sources/S0.txt` 与 `lab/units.txt`，清空 sources.md 里 S0 行的 sha256），否则它与 SR01-M09 的输入完全相同，干净用例与 mutation 无法同时成立。干净夹具含 `lab/pending.md`（K1 到 K8）与 `lab/progress.md`（登记基线草稿 sha256）：SR-04 第 3 段以 pending.md 为严格分母，缺表或 K 行与回执不逐一对应即 ABORT；FP-04 在基线 sha256 未登记时 ABORT。FP-08 的输入是作答原文，摘引与复述句由脚本抽取后覆盖写入 quotes.txt、retell.txt，夹具不预置这两个文件。对账回执的限定格按「Checker 口径」四选一写：K2、K3 写 `保留：出处段限定词→句中对应写法`，其余各行的逐字摘录不含一档词、写 `无`；裸 `保留` 报 `QUAL BAD NONE`，摘录含一档词而写裸 `无` 报 `QUAL BARE NONE`。U1 到 U7 各一条已覆盖的 V 行（落点摘引逐字落在草稿与成稿的同一行、不少于 6 个表意文字，各行各摘各的），U8 去向为不讲、不进对账；覆盖表上方没有 `类型：论文` 行，论文类靠单元名以节号起头兜底判定，成稿的「查缓存」小节带一道自测题（答案放在 summary 为「答案与解析」的折叠块里，SR-04 靠它认机制小节），`COVERAGE` 进对账 8。夹具生成后先在夹具上跑一次 SR-01，写出覆盖表冻结件 `lab/cov-frozen.txt` 并把 `COV FROZEN` 行登记进 `progress.md`；`lab/draft/first.md` 是首稿快照，SR-04 出 `WORDS FIRST` 与 `MECH WORDS`（首稿等于出口稿，不出 `MECH SHRUNK`）。`lab/polish-log.md` 照 final-polish §6 模板一行一条登记一条外行补阙（`- 外行补阙：` 后接位置、缺陷类型、新增文字、出处四格），新增文字在成稿的「查缓存」小节、不在草稿：FP-04 报 `PATCH WORDS: 登记 1 行 / 受查 1 段 / 合计 12 字 / 未命中 0 段`，不出 `PATCH THIN` 提示行（登记格过短只提示、不计入放行条件，干净夹具也不该出）。对账回执末尾的 `WORDS`、`COUNTS`、`COVERAGE` 回执行照 source-reading §3 模板手抄，没有脚本读它，不参与判定。
- **SR-06 输出标签**：终扫的标签为 REAP、LEFT、ROW STALE、ROW OPEN、ROW BAD、PID REUSED、PS BLIND、REGISTERED ROWS、BROWSER LEFT COUNT、UNCLOSED ROWS、BROWSERS NONE；有问题退 1，干净退 0。整段不在回归里执行，选进程的 awk 逻辑由 `sr06-unit` 子命令单测：从抽出的 SR-06.sh 取 scan() 的 awk 程序，只喂合成进程表与登记表，不调用 ps、kill、pkill、rm。
- **工具链**：数字按 macOS 自带的 BSD awk 20200816 与 BSD sed 统计；brew 构建的 mawk 1.3.4 与 gawk 5.4.2 各用 `--awk` 整轮重跑一遍，`--compare` 与 BSD awk 那次的结果逐条对比、差异清单为空（另逐字段比 stdout 与 stderr：mawk 全同，gawk 只有 `FP04-M18` 两行 `NUM MOVED` 先后次序相反，是 awk 里 `for (k in b)` 的遍历顺序随实现而异的行序噪声）；Debian 构建的 mawk、GNU grep 与 bash 5 仍未验证。
- **词表、图注前缀、密度提示与登记例外的用例**：FP-04 这边，`W` 收的三个读法句引导语（读法是：、这张图要说明的是、图的结论：）各有一条应报（FP04-M117 到 M119），一条只撞形不撞串的领域句不应报（M120）；`figs()` 剥固定引导语的两处各有一条不应报（M121 是带星号的整行图注，M122 是图后结论句，都是基线带引导语、成稿删掉）；`DENSITY` 行一条核对它照常出（M123），一条核对口径（M124：61 个表意文字的句算长句、60 个的不算，表格行、折叠块与代码块里的长句不计，首个 TIP 块只报字数），两条都只提示；两类登记例外一条是跨章去重的放行形态（M125：只出限定词的总数行、没有句级丢失行，按 asserts 判），一条是含数字 token 的句子不走套话删除（M126：照常报 `INV FAIL`）。FP-09 这边，`J` 里取三条串各报一条应报（FP09-M55 到 M57，其中 M57 用的是 `W` 里的串）。这些用例盯的是 final-polish §4.1 与 §5.2 两段脚本里的对应逻辑，逻辑回退时它们报放过或误报。

## 8. 改版前基线

基线结果文件不入库，只在这里记数字；改版后的数字与新旧对比见评测报告 [skill-effectiveness-evaluation.md](../docs/research/skill-effectiveness-evaluation.md)。

| 项目 | 基线数字 |
| :--- | :--- |
| SKILL.md Token | 正文 4,530（配对基线差值法，measure_tokens.py，禁用工具与钩子）；连同 frontmatter 的全文 4,946 |
| 门禁回归（旧布局，179 个 mutation） | 应报 133 个：基础错误 52 个全拦，扫描点名的静默通过形态 70 个全放过；不应报的 39 个干净变体误报 26 个（16 个已登记、10 个新增）；漏拦最多的是保真核对（19 个）、源稿对账（11 个）、开卷稿与听稿生成器（9 个） |
| 仓内 lint | error 32（手动折行 31、404 外链 1），warning 16（靠上下文解析的裸 § 指针 13 处等）；站内链接、frontmatter、evals 计数全绿 |
| 触发评测 | 旧版 description 在三个评测集（in-sample 24 条与 20 条、held-out 34 条）上各跑 3 次，结果见评测报告 |
| Checker 错误注入（旧协议，两份成稿各 50 条干净加 50 条注入） | 注入检出合计 77/100（Wilson 95% CI 0.68 到 0.84），干净判完整支持 88/100（0.80 到 0.93），限定词丢失 0/14（上界 0.22） |

旧布局的 179 个 mutation、上一轮的 379 个、第三轮的 411 个与现行 424 个不可逐条对比：听知改为单次派发、摘引由脚本从作答原文抽取、派发前预检纳入回归之后，成稿结构改为按内容组织（标题写成陈述句、机制小节改按自测折叠块识别）、补阙 800 字改为额度封顶、覆盖表冻结、字数按材料类型分档，第四轮精修门禁新增 `DENSITY` 行、违规词表与候选词表加串、原图比对前剥引导语，mutation 集随流程重出，现行数字见第 7 节。
