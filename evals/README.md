# guided-learn 评测协议

这份文档写给以后维护本 Skill 的人：改了 SKILL.md 或 references 之后，用什么量、量多少、怎样算过。结论先行：评测分 L0 到 L5 六层，每层各自报指标、不合成单一分数；比例一律附 Wilson 95% CI，新旧版本在同一批输入上配对比较；调参用的数据与下结论的数据严格分开。改版后的实测数字写在评测报告 [skill-effectiveness-evaluation.md](../docs/research/skill-effectiveness-evaluation.md)，本文只记协议、用法与改版前基线。

## 1. 评测分层

| 层 | 回答什么问题 | 脚本或评测集 | 指标 | 样本量 | 判据 | 成本量级 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| L0 触发 | 该用本 Skill 的请求会不会触发，不该用的会不会误触 | [run_trigger_eval.py](scripts/run_trigger_eval.py)；[trigger-evals.json](trigger-evals.json)、[heldout-trigger-evals.json](heldout-trigger-evals.json)、[trigger-evals-v2-heldout.json](trigger-evals-v2-heldout.json) | 应触发召回率、不应触发误触率，分开报 | 现有三集 24、20、34 条，每条 3 次；协议设计值为正负例各至少 100 | 新版误触率上界不高于旧版加 5 个点，召回率下界不低于旧版减 5 个点 | 每条每次一次无头调用，启动到首个工具调用约 110 到 215 秒；单臂三集全跑约 240 次调用（含 3 条正向对照） |
| L1 门禁回归 | references 内嵌的门禁脚本拦不拦得住已知错误形态、会不会误报干净稿 | [gate_regression.py](scripts/gate_regression.py)；夹具与 mutation 在 [outcome/gates/](outcome/gates/) | mutation 检出率、干净变体误报率、入参误用 ABORT 率 | 241 个 mutation、14 次干净运行 | 静默通过 0、误报 0、干净夹具全绿 | 不调模型，全量约 1 到 2 分钟 |
| L2 Checker 错误注入 | 源稿对账的 Checker 能否判出注入的事实错误，又不冤枉干净论断 | [checker_injection.py](scripts/checker_injection.py)；冻结 claim 集在 [outcome/injection/](outcome/injection/README.md) | 注入检出率（TPR）、干净判完整支持率（TNR），按八类注入分列 | 每份材料干净 50 条加注入 50 条；协议设计值为两类各 100 以上 | TPR 下界不低于 0.80，TNR 下界不低于 0.90 | 每份材料出题与 Checker 合计 5 到 10 次调用，Checker 带只读工具、单次至多 900 秒 |
| L3 读者学习增益 | 只凭成稿，拿不到其他输入的读者代理能不能答对预注册题 | [reader_probe.py](scripts/reader_probe.py)；题库在 [outcome/test-banks/](outcome/test-banks/README.md) | pass¹、pass³、闭卷先验可答率、normalized gain，按测项与迁移距离分层 | 每份材料 8 到 12 题，开卷每题 3 次，闭卷每个题库 1 遍 | 新版对旧版非劣：配对差的 95% CI 下界不低于事先定的非劣幅度 | 每份文档约「题数 × 次数 × 2」次调用（读者与判分各一），闭卷另计一遍 |
| L4 可读性盲评 | 同一信源的两份成稿哪份更好读 | [judge_pairwise.py](scripts/judge_pairwise.py) | 去平局的决定性胜率与含平局胜率、12 项检查表逐项通过率、机械字数比 | 每对 3 位判官、奇偶换序；pilot 30 对，确认性 200 个决定性比较 | pilot 胜率不低于 0.70，确认性胜率 CI 下界高于 0.50 | 每对「判官数」次调用 |
| L5 端到端 | 整条流水线跑完，交付的文档是否干净出闸、首测就过的比例多高、花了多少 | [evals.json](evals.json) 6 例；三份题库材料各跑一次完整流程，配 L3 与 L4 复测成稿 | 干净出闸率、首测通过率、已知局限率、每份通过文档的派发数与成本 | 6 例加 3 份材料，每臂每例至少 1 次；协议设计值 30 篇起步 | 干净出闸率非劣，成本不超预算；通过率到 100% 时加难 | 每次是一次完整六阶段执行，读者派发至多 10 次、判分另计，成本最高 |

L5 的数字直接取自每次运行写下的运行回执 `run-receipt.json`（字段见 [final-polish §6.1](../references/final-polish.md#61-运行回执)）：首测通过率取 `four_tests.first_pass`，干净出闸率取 `four_tests.clean_exit`，已知局限率取 `four_tests.known_limitations` 非空的运行占比，三者并列报告，不把有界闭合后的终态当成首测成绩。派发前预检修掉的可懂性缺陷取 `dispatches.pre_check_fixes`（预检候选数见 [final-polish §5.2](../references/final-polish.md#52-外行四测施测) 第 2a 步的 `PRE-CHECK:` 汇总行），与首测通过率对照看：预检把缺陷挡在派发前时，应看到首测通过率上升、`dispatches.total` 下降。

## 2. 判据与统计口径

统计口径以 [调研文档 §7.2](../docs/research/skill-theory-and-practice-survey.md#72-统计规范) 为准，各层的设计值见 [调研文档 §7.9](../docs/research/skill-theory-and-practice-survey.md#79-六层评估协议骨架)。

- **比例附区间**：一切比例都附 Wilson 95% CI，零失败或全过时另给 Clopper-Pearson 精确区间作对照；同一篇文档的多道题是一个 cluster，按题计的区间偏窄，报告里注明。
- **新旧配对**：新旧两版跑同一批输入，二元结果用 McNemar（不一致对数少于 25 时用精确二项），小样本连续差值用精确置换检验，差值区间用 paired bootstrap；每层预设一个主指标，其余指标用 Holm 校正。
- **不合成单一分数**：六层各报各的，触发、门禁、保真、学习增益、可读性、成本之间不加权求和；一层退化就是退化，不能拿另一层的进步抵消。
- **小样本只能检出大效应**：n 小于 60 时 [stats.py](scripts/stats.py) 会在输出里标注，并给出 80% 功效下可检出的最小效应；例如 30 对盲评只能检出不低于 0.75 的胜率。小样本上「没有显著差异」不等于「没有退化」，报告照写区间。

## 3. in-sample 与 held-out 纪律

- **触发集**：[trigger-evals.json](trigger-evals.json) 与 [heldout-trigger-evals.json](heldout-trigger-evals.json) 都参与过 description 调参，视为 in-sample，只用来查回归；[trigger-evals-v2-heldout.json](trigger-evals-v2-heldout.json) 是 held-out，评完之前不得拿来调 description。评完之后它也转为 in-sample，下一轮调参要另建新集。
- **端到端材料**：Hybrid Clock 与 [evals.json](evals.json) 第 2、4 条同源，属 in-sample；arXiv:2611.34662v1 与 SQLite 架构文档两份是 held-out。结论以 held-out 两份为主，in-sample 那份只作回归参照。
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
- **并发与续跑**：并发不超过 3（[run_trigger_eval.py](scripts/run_trigger_eval.py) 默认 4，评测时显式传 `--workers 3`）。网关报错、超时这类瞬时失败只重跑失败的部分：checker_injection 在同一 `--out` 下不加 `--fresh` 即复用已成功的调用；run_trigger_eval 可在同一 `--out` 下分 `--controls-only` 与 `--samples-only` 两段跑，`--reparse` 不调模型重算；measure_tokens 每量完一个采样就落盘。reader_probe 与 judge_pairwise 不支持断点续跑，作废样本记在 results.json，作废多时换一个 `--out` 整轮重跑。
- **后台运行**：需要真实模型调用的评测用 `nohup … &` 放后台并落日志，分次查看。

## 6. 各脚本用法

每个脚本的完整参数、输出与退出码写在脚本开头的 docstring 里，下面只给一条可照抄的命令（在仓库根执行；`python3 -I` 可换成 `uv run --no-project python -I`）。

| 脚本 | 一句话说明 | 命令 |
| :--- | :--- | :--- |
| [gate_regression.py](scripts/gate_regression.py) | L1：抽出 references 内嵌的门禁脚本，在合成夹具上逐个 mutation 实跑 | `python3 -I evals/scripts/gate_regression.py all --out .temp/guided-learn-eval/gates` |
| [lint_skill.py](scripts/lint_skill.py) | 仓内静态检查：站内链接与锚点、§ 指针、frontmatter、一段一行、evals 计数对账 | `python3 -I evals/scripts/lint_skill.py --repo .` |
| [run_trigger_eval.py](scripts/run_trigger_eval.py) | L0：触发召回率与误触率，先跑 3 条正向对照 | `python3 -I evals/scripts/run_trigger_eval.py --eval-file evals/trigger-evals-v2-heldout.json --skill-dir <候选目录> --skill-name gl-cand --label new --runs 3 --workers 3 --model sonnet` |
| [measure_tokens.py](scripts/measure_tokens.py) | SKILL.md 正文的 Token 实测，配对基线差值法，禁用工具与钩子 | `python3 -I evals/scripts/measure_tokens.py .temp/tokens.json <不含 CLAUDE.md 的空目录> SKILL.md` |
| [reader_probe.py](scripts/reader_probe.py) | L3：读者代理闭卷与开卷作答，grading 代理逐要点判分 | `python3 -I evals/scripts/reader_probe.py --doc <成稿> --label new --bank evals/outcome/test-banks/<材料>.json --reader-model haiku --skill-dir <冻结快照> --runs 3` |
| [judge_pairwise.py](scripts/judge_pairwise.py) | L4：同信源两份成稿的换序多判官盲评 | `python3 -I evals/scripts/judge_pairwise.py --a <旧成稿> --b <新成稿> --judges 3 --skill-dir <冻结快照>` |
| [stats.py](scripts/stats.py) | 各层共用的区间、配对检验、效应量、多重校正与样本量 | `python3 -I evals/scripts/stats.py mcnemar --data '{"b":2,"c":8}'` |
| [checker_injection.py](scripts/checker_injection.py) | L2：对干净 claim 做八类确定性注入，派全新 Checker 判定 | `python3 -I evals/scripts/checker_injection.py --doc <成稿> --source <S1 快照> --arm new --claims evals/outcome/injection/<材料>/claims_clean.json` |

先跑零成本的形态确认：reader_probe、judge_pairwise、checker_injection 与 run_trigger_eval 都有 `--dry-run`；除 checker_injection 外另有 `--self-test`，lint_skill 有 `--selftest`。

## 7. 门禁回归

[gate_regression.py](scripts/gate_regression.py) 按「文件、所在小节标题、小节内代码围栏序号」定位 references 里的 11 段 bash 围栏，其中 SR-01、SR-03、SR-04（source-reading）与 FP-04 到 FP-09（final-polish）9 段在合成夹具上实跑，SR-05（起 Chrome 的启动脚本）与 SR-06（含 kill、pkill、rm 的浏览器终扫）只抽取不执行。判定只看 stdout 的标签与计数，不看退出码。

- **运行顺序**：`all` 依次执行 extract、build-fixtures、gen-mutations、run、sr06-unit。单独跑 `run` 时，同一 `--out` 下必须先有 extract 与 build-fixtures 的产物，新的 `--out` 目录缺 `index.json` 时 run 直接 ABORT。
- **现行数字**（全量回归，夹具指纹 93f24c6bdb7e）：干净运行 14 次全绿；mutation 241 个，应报 158 个全部拦住（Wilson 95% CI 下界 0.976），静默通过 0；不应报 67 个，误报 0（误报率上界 0.054）；入参误用 15 个全部 ABORT；变换断言（FP-07 生成器产物与 SR01-M10 转换结果）16 个全部成立；SR-06 选进程单测 15/15 通过；SR-04 在 GNU sed 4.10 下重跑 37 次，判定与 BSD sed 全部一致。

| 脚本 | mutation | 应报 | 拦住 | 不应报 | 误报 |
| :--- | ---: | ---: | ---: | ---: | ---: |
| SR-01 | 22 | 19 | 19 | 2 | 0 |
| SR-03 | 23 | 20 | 20 | 3 | 0 |
| SR-04 | 37 | 30 | 30 | 7 | 0 |
| FP-04 | 47 | 34 | 34 | 13 | 0 |
| FP-05 | 19 | 10 | 10 | 9 | 0 |
| FP-06 | 17 | 12 | 12 | 5 | 0 |
| FP-07 | 21 | 4 | 4 | 2 | 0 |
| FP-08 | 23 | 14 | 14 | 9 | 0 |
| FP-09 | 32 | 15 | 15 | 17 | 0 |

入参误用计入应报，以 ABORT 为拦住；应报、不应报之外的余数是变换断言（FP-07 的 15 条与 SR01-M10），单独计数。

- **夹具要点**：SR-01 的 html 干净用例运行前做首次运行预处理（删 `lab/sources/S0.txt` 与 `lab/units.txt`，清空 sources.md 里 S0 行的 sha256），否则它与 SR01-M09 的输入完全相同，干净用例与 mutation 无法同时成立。干净夹具含 `lab/pending.md`（K1 到 K8）与 `lab/progress.md`（登记基线草稿 sha256）：SR-04 第 3 段以 pending.md 为严格分母，缺表或 K 行与回执不逐一对应即 ABORT；FP-04 在基线 sha256 未登记时 ABORT。FP-08 的输入是作答原文，摘引与复述句由脚本抽取后覆盖写入 quotes.txt、retell.txt，夹具不预置这两个文件。
- **SR-06 输出标签**：终扫的标签为 REAP、LEFT、ROW STALE、ROW OPEN、ROW BAD、PID REUSED、PS BLIND、REGISTERED ROWS、BROWSER LEFT COUNT、UNCLOSED ROWS、BROWSERS NONE；有问题退 1，干净退 0。整段不在回归里执行，选进程的 awk 逻辑由 `sr06-unit` 子命令单测：从抽出的 SR-06.sh 取 scan() 的 awk 程序，只喂合成进程表与登记表，不调用 ps、kill、pkill、rm。
- **工具链**：数字按 macOS 自带的 BSD awk（20200816）与 BSD sed 统计，GNU sed 只对照 SR-04；本机没有 gawk、mawk，Linux 上的 awk 未实测。

## 8. 改版前基线

基线结果文件不入库，只在这里记数字；改版后的数字与新旧对比见评测报告 [skill-effectiveness-evaluation.md](../docs/research/skill-effectiveness-evaluation.md)。

| 项目 | 基线数字 |
| :--- | :--- |
| SKILL.md Token | 正文 4,530（配对基线差值法，measure_tokens.py，禁用工具与钩子）；连同 frontmatter 的全文 4,946 |
| 门禁回归（旧布局，179 个 mutation） | 应报 133 个：基础错误 52 个全拦，扫描点名的静默通过形态 70 个全放过；不应报的 39 个干净变体误报 26 个（16 个已登记、10 个新增）；漏拦最多的是保真核对（19 个）、源稿对账（11 个）、开卷稿与听稿生成器（9 个） |
| 仓内 lint | error 32（手动折行 31、404 外链 1），warning 16（靠上下文解析的裸 § 指针 13 处等）；站内链接、frontmatter、evals 计数全绿 |
| 触发评测 | 旧版 description 在三个评测集（in-sample 24 条与 20 条、held-out 34 条）上各跑 3 次，结果见评测报告 |
| Checker 错误注入（旧协议，两份成稿各 50 条干净加 50 条注入） | 注入检出合计 77/100（Wilson 95% CI 0.68 到 0.84），干净判完整支持 88/100（0.80 到 0.93），限定词丢失 0/14（上界 0.22） |

旧布局的 179 个 mutation 与现行 241 个不可逐条对比：听知改为单次派发、摘引由脚本从作答原文抽取、派发前预检纳入回归之后，mutation 集随流程重出，现行数字见第 7 节。
