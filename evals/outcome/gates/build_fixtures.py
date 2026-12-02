#!/usr/bin/env python3
"""生成门禁回归用的合成 lab 干净夹具。

用途：为 9 段可执行门禁脚本（SR-01、SR-03、SR-04、FP-04 至 FP-09）提供一份「应当全绿」的合成工作区。
    内容全部是合成材料（虚构论文 TinyCache），不含任何真实用户数据。
输入：无外部输入，内容写在本文件里；另读 <out>/SR-01.sh 与 <out>/FP-07.sh（extract 子命令抽出的脚本），在夹具上各运行一次：SR-01 生成覆盖表冻结件 lab/cov-frozen.txt 并取其 COV FROZEN 行登记进 progress.md（Phase 0 出口的真实流程），
    FP-07 生成 polish/lay/ 的开卷稿与听稿；运行时的 PATH 由 --path 给定。
输出：<out>/fixtures/clean/（整目录重建，由脚本生成，不入库）与 <out>/fixtures/clean.fingerprint（夹具指纹）。
用法：
    python3 -I evals/outcome/gates/build_fixtures.py [--out <目录>] [--path <PATH>]（python3 -I 可换成 uv run --no-project python -I）
    --path 默认 /usr/bin:/bin；gate_regression.py 换 awk 时传入带 shim 目录的 PATH，让夹具里的 polish/lay 由同一个 awk 生成。
    默认 --out 为 <仓库根>/.temp/guided-learn-eval/gates，仓库根由本文件所在位置（evals/outcome/gates/ 上溯三级）推出。
    通常由 evals/scripts/gate_regression.py 的 all 或 build-fixtures 子命令调用；先 extract 再跑本脚本，可重复运行，产物逐字节相同。
布局（相对 fixtures/clean，记作 <ws>）：
    orig/paper.md, orig/paper.html            S0 原件的 md 与 html 形态（SR-01 的 md、html 分支）
    lab/sources.md                            信源登记：新鲜度探针 / 覆盖表 / 信源表 / 缺口单 / 对账回执（K、L、V 行与 WORDS、COUNTS、COVERAGE 回执行）
    lab/pending.md                            待核表（K1–K8 照抄对账回执的位置、句子、出处定位三列；SR-04 第 3 段的分母）
    lab/progress.md                           进度清单，登记覆盖表冻结件的 COV FROZEN 行（SR-04 的冻结比对）与 Phase 4 草稿快照的 sha256（FP-04 的基线登记）
    lab/cov-frozen.txt                        覆盖表冻结件：SR-01 在夹具上生成，四列（单元号、单元、要点、去向标志）
    lab/draft/first.md                        首稿快照（SR-04 的首稿留痕：已存在不覆盖；与 draft 快照同内容，机制小节字数首稿等于出口）
    lab/polish-log.md                         精修纪要，照 final-polish §6 模板一行一条登记一条外行补阙（FP-04 的 PATCH LOST 与 PATCH WORDS 取它）
    lab/sources/S0.txt S1.txt S2.txt          快照：S0 = paper.md，S1 = 补读信源，S2 = 锚点文献摘要页
    lab/units.txt                             单元清单（等于 SR-01 对 paper.md 的产物，也是 list 模式的输入）
    lab/private.txt                           私有词表（合成标识符）
    lab/draft/013-tinycache.md                Phase 4 草稿快照（FP-04 的基线 B，也是 SR-04 的 Phase 4 输入）
    lab/polish/lay/answer-open.md             开卷作答原文（FP-08 的 A；摘引与复述句由 FP-08 从中抽取，quotes.txt 与 retell.txt 是它的留档输出，不预置）
    lab/polish/lay/answer-listen.md           听知作答原文
    lab/polish/lay/open.md listen*.md         FP-07 从成稿生成的派生产物
    doc/013-tinycache.md                      成稿（SR-04 与 FP-04 至 FP-09 的 F）：标题是按内容写的陈述句，2.2 查缓存讲完一道自测题（答案放在摘要为「答案与解析」的折叠块里，SR-04 靠它认机制小节）
    doc/other.md doc/README.md doc/research/map.md doc/.archive/old.md   引用方文档（FP-05、FP-06）
    doc/linked -> ../ext，ext/legacy.md       经符号链接挂入的引用方（FP-06 的 grep -r 不跟随）
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
sys.dont_write_bytecode = True  # 不在仓库里留 __pycache__

from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]  # evals/outcome/gates/ 上溯三级
DEFAULT_OUT = REPO_ROOT / ".temp" / "guided-learn-eval" / "gates"
NOTE_NAME = "013-tinycache.md"
SHORT_NAME = "013"
END_MARK = "6. 结论与展望"

# ---------------------------------------------------------------- S0 原件（md）
PAPER_MD = r"""# TinyCache：面向检索增强生成的段落缓存

合成材料，仅用于门禁回归夹具。本文为 v2，修订于 2024 年 6 月。

## 摘要

检索增强生成每次都要把检索到的段落整段放进提示词。我们把重复出现的段落压成一份缓存，让模型按需取用。实验表明缓存命中率约为 62%。

## 1. 引言

检索增强生成的 token 花费随段落数线性上涨。在一轮多轮对话里，重复段落占很大比例。已有工作要么整段重发，要么依赖额外的索引服务。

## 2. 方法

TinyCache 把重复出现的段落压成一份缓存，再让模型按需取用。缓存条目不超过 5 条。只有当段落在最近 3 轮对话中重复出现时，它才会进入缓存。缓存索引以键值对的形式保存。更新规则为 $\alpha \leftarrow \alpha + 0.1$，其中步长 0.1 由验证集选定。

```python
def cache_put(key, value):
    ## 这是注释，不是标题
    CACHE[key] = value
```

## 3. 实验设置

我们在 4 块 GPU 上评测，命中率为<NBSP>**62%**，端到端时延下降<EMSP>31%。基线方法的平均时延为 120 毫秒。评测集包含 200 条查询，其中一半来自真实日志。

## 4. 主要结果

| 配置 | 命中率 | 时延 |
| :-- | --: | --: |
| 关闭缓存 | 20% | 120 毫秒 |
| 开启缓存 | 62% | 83 毫秒 |

开启缓存后，平均时延降到 83 毫秒。命中率的走势是先快后慢：前 50 条查询贡献了大部分命中，随后逐渐接近上限。

## 5. 消融与局限

去掉去重步骤后，命中率下降 9 个百分点。本文的评测只覆盖单轮长度不超过 512 token 的对话，尚未在长对话上验证。缓存条目数为 1 时，收益不到 2%。作者自述：这一设计在段落几乎不重复的场景下没有收益。

## 6. 结论与展望

段落缓存是一种轻量的节省手段。未来工作包括自适应的条目上限与跨会话共享。

## 参考文献

参考文献：合成文献一；合成文献二。
""".replace("<NBSP>", " ").replace("<EMSP>", " ")

# ---------------------------------------------------------------- S0 原件（html）
PAPER_HTML = """<!DOCTYPE html>
<html>
<head><title>TinyCache</title><style>body { color: black; }</style></head>
<body>
<!-- 合成页面，仅用于门禁回归夹具 -->
<h1>TinyCache：面向检索增强生成的段落缓存</h1>
<p>本文为 v2，修订于 2024 年 6 月。</p>
<h2>摘要</h2>
<p>检索增强生成每次都要把检索到的段落整段放进提示词。实验表明缓存命中率约为 62%。</p>
<script>var x = 1;</script>
<h2>1. 引言</h2>
<p>检索增强生成的 token 花费随段落数线性上涨。</p>
<h2>2. 方法</h2>
<p>缓存条目不超过 5 条。</p>
<h2>3. 实验设置</h2>
<table><tr><td>12.3</td><td>45.6</td></tr><tr><td>开启</td><td>62</td></tr></table>
<p>a &lt; b 且 c &amp; d&nbsp;e</p>
<h2>4. 主要结果</h2>
<p>平均时延降到 83 毫秒。</p>
<h2>5. 消融与局限</h2>
<p>尚未在长对话上验证。</p>
<h2>6. 结论与展望</h2>
<p>段落缓存是一种轻量的节省手段。</p>
<h2>参考文献</h2>
<p>合成文献。</p>
</body>
</html>
"""

# ---------------------------------------------------------------- 补读快照
S1_TXT = """# TinyCache 独立复现笔记

## 1. 范围

我们复现了论文第 4 节的主实验，硬件为 2 块 GPU。

## 2. 结果

缓存索引与真实值的一致率为 97%。时延下降幅度为 28%，略低于论文自述。我们的结论是：趋势一致，幅度有差异。

## 3. 备注

复现代码见 https://github.com/repro-tinycache/repro。
"""
S2_TXT = """Memory-augmented networks · abstract page

We propose a memory module that reads and writes to an external store. The abstract page only; full text not read.
"""

PRIVATE_TXT = "zephyr-internal\nProject Nightjar\ncmac-7781\n"

# ---------------------------------------------------------------- 成稿与草稿
FINAL_MD = r"""# TinyCache 段落缓存 · 精读与通俗拆解

> 所据版本：arXiv v2（2024 年 6 月）。原型入口见 `lab.py:88`，自测命令是 `uv run cache.py --selftest`。
> 修订记录：二〇二四年版把原 013 §6 并入 §4，旧号失效。

## 1. 提示词越来越长，重复段落占了大头

检索增强生成（RAG）每次都把检索到的段落整段塞进提示词，token 花费随段落数线性上涨 [1]。TinyCache 的想法很朴素：把反复出现的段落只存一份，模型要用时再去取。它不是新的索引服务，而是在提示词前面加了一层小缓存。想直接看流程的读者可以跳到 [查缓存](#22-查缓存)。

## 2. 缓存怎么做：重复段落只存一份，三步走完

### 2.1 检索

先照常检索，拿到候选段落。这一步没有改动，关键在后面：段落送进提示词之前，先问一句「这段是不是刚见过」。

### 2.2 查缓存

段落若在最近 3 轮对话里重复出现过，就被压成一条缓存记录。缓存条目不超过 5 条，超出时最旧的记录先被换出。权重的更新方式与理论锚点里的记忆模块思想相通 [3]。权重的更新规则是 $\alpha \leftarrow \alpha + 0.1$，步长 0.1 由验证集选定。

<details>
<summary>推导：为什么命中率会饱和</summary>

随着查询数增加，新段落的占比下降，能命中的比例因此逐渐接近上限，增长先快后慢。

</details>

读到这里，可以试着回答：缓存条目的上限是多少，满了以后谁先被换出？

<details>
<summary>答案与解析</summary>

上限是 5 条，满了以后最旧的记录先被换出，缓存才不会越存越大。

</details>

### 2.3 生成

模型看到的是「缓存记录加未命中的段落」，而不是全部原文。下面是从源码抽出的核心调用：

```python
def cache_put(key, value):
    CACHE[key] = value
```

这段代码只做一件事，按段落的键把缓存记录存起来。

## 3. 实测数据：缓存把命中率拉高、时延压低

| 配置 | 命中率 | 时延 |
| :-- | --: | --: |
| 关闭缓存 | 20% | 120 毫秒 |
| 开启缓存 | 62% | 83 毫秒 |

> [!NOTE]
> 表中数字均为论文自述，独立复现的幅度略低。

实测在 4 块 GPU 上完成，命中率约 62%，端到端时延下降 31% [1]。论文评测集包含 2000 条查询。命中集中在第 50~200 条查询之间。独立复现报告的时延降幅是 28%，趋势一致、幅度略低 [2]。复现实验在 2 块 GPU 上得到了一致的趋势。映射到本项目代码位置的做法见 [映射说明](other.md#落库与映射)。

![原文图 2 · 缓存命中率的走势](assets/fig-cache-hit.png)
*图 1 · 原文图 2 展示了缓存命中率随查询数增长的走势*
来源：合成作者 2024 [1] 原文图 2，CC BY 4.0

## 4. 局限：长对话没验证，段落少重复时没收益

作者只评测了单轮长度不超过 512 token 的对话，长对话上的表现尚未验证。这种设计在段落几乎不重复的场景里可能没有收益。除非业务里重复段落占比很高，否则不宜先上缓存。截至 2024 年 6 月，官方仓库还没有发布新版本。命中率约为基线的 3 倍（≈ 62% 对 20%），仅在论文的评测集上成立，绝对数值为 120 毫秒降到 83 毫秒。

## 5. 用户自测与费曼研讨套件

1. 一段文字要在几轮内重复出现才会进入缓存？（答案：最近 3 轮）
2. 缓存条目的上限是多少？（答案：5 条）

## 参考

[1] 合成作者, "TinyCache: Paragraph caching for retrieval-augmented generation," arXiv:2406.01234v2, 2024. [Online]. Available: https://arxiv.org/abs/2406.01234
[2] 复现组, "Independent replication note for TinyCache," 2025. [Online]. Available: https://darkish.example/replication
[3] 合成作者, "Memory-augmented networks," 2016. [Online]. Available: https://darkish.example/memory
"""

DRAFT_MD = r"""# TinyCache 段落缓存 · 精读与通俗拆解

> 所据版本：arXiv v2（2024 年 6 月）。原型入口见 `lab.py:88`，自测命令是 `uv run cache.py --selftest`。
> 修订记录：二〇二四年版把原 013 §6 并入 §4，旧号失效。

## 1. 提示词越来越长，重复段落占了大头

**白话**：检索增强生成（RAG）每次都把检索到的段落整段塞进提示词，token 花费随段落数线性上涨 [1]。本节对应覆盖表的第三行。

**机制**：TinyCache 把反复出现的段落只存一份，再让模型按需取用。想直接看流程的读者可以跳到 [查缓存](#22-查缓存)。

## 2. 缓存怎么做：重复段落只存一份，三步走完

### 2.1 检索

检索步骤不变。

### 2.2 查缓存

段落若在最近 3 轮对话里重复出现过，就被压成一条缓存记录。缓存条目不超过 5 条。权重的更新方式与理论锚点里的记忆模块思想相通 [3]。

<details>
<summary>推导：为什么命中率会饱和</summary>

随着查询数增加，新段落的占比下降，能命中的比例因此逐渐接近上限，增长先快后慢。权重的更新规则是 $\alpha \leftarrow \alpha + 0.1$，步长 0.1 由验证集选定。

</details>

读到这里，可以试着回答：缓存条目的上限是多少，满了以后谁先被换出？

<details>
<summary>答案与解析</summary>

上限是 5 条，满了以后最旧的记录先被换出，缓存才不会越存越大。

</details>

### 2.3 生成

```python
def cache_put(key, value):
    CACHE[key] = value
```

## 3. 实测数据：缓存把命中率拉高、时延压低

| 配置 | 命中率 | 时延 |
| :-- | --: | --: |
| 关闭缓存 | 20% | 120 毫秒 |
| 开启缓存 | 62% | 83 毫秒 |

> [!NOTE]
> 表中数字均为论文自述，独立复现的幅度略低。

实测在 4 块 GPU 上完成，命中率约 62%，端到端时延下降 31% [1]。论文评测集包含 2000 条查询。命中集中在第 50~200 条查询之间。独立复现报告的时延降幅是 28% [2]。复现实验在 2 块 GPU 上得到了一致的趋势。映射见 [映射说明](other.md#落库与映射)。

![原文图 2 · 缓存命中率的走势](assets/fig-cache-hit.png)
*图 1 · 原文图 2 展示了缓存命中率随查询数增长的走势*
来源：合成作者 2024 [1] 原文图 2，CC BY 4.0

## 4. 局限：长对话没验证，段落少重复时没收益

作者只评测了单轮长度不超过 512 token 的对话，长对话上的表现尚未验证。这种设计在段落几乎不重复的场景里可能没有收益。除非业务里重复段落占比很高，否则不宜先上缓存。截至 2024 年 6 月，官方仓库还没有发布新版本。命中率约为基线的 3 倍（≈ 62% 对 20%），仅在论文的评测集上成立，绝对数值为 120 毫秒降到 83 毫秒。本节要点已写入答案键。

## 5. 用户自测与费曼研讨套件

1. 一段文字要在几轮内重复出现才会进入缓存？（答案：最近 3 轮）
2. 缓存条目的上限是多少？（答案：5 条）

## 参考

[1] 合成作者, "TinyCache: Paragraph caching for retrieval-augmented generation," arXiv:2406.01234v2, 2024. [Online]. Available: https://arxiv.org/abs/2406.01234
[2] 复现组, "Independent replication note for TinyCache," 2025. [Online]. Available: https://darkish.example/replication
[3] 合成作者, "Memory-augmented networks," 2016. [Online]. Available: https://darkish.example/memory
"""

# ---------------------------------------------------------------- 引用方文档
OTHER_MD = """# 映射说明

## 落库与映射

把缓存记录落库时，键取段落哈希。相关讨论见 013 §2.2。
"""
README_MD = """# 项目文档索引

- 精读笔记：[TinyCache 段落缓存](013-tinycache.md)，机制走查见 013 §2，数据见 013 §3。
- 映射：[映射说明](other.md)，对应 013 §2.2 与 013 §3。
- 对照：013 §4 与 014 §11 对局限的处理不同。
"""
MAP_MD = """# 映射表

| 笔记节 | 代码位置 |
| :-- | :-- |
| 013 §2.2 | `cache/lookup.py` |
| 013 §2.3 | `generate.py` |

机制走查见 [查缓存](../013-tinycache.md#22-查缓存)。
"""
ARCHIVE_MD = """# 归档

旧讨论归档。局限部分见 013 §4。
"""
LEGACY_MD = """# 旧版映射

旧映射：013 §2.3。
"""

# ---------------------------------------------------------------- 作答与摘录
ANSWER_OPEN = """## 开卷作答（读懂）

1. 缓存条目上限：成稿写明「缓存条目不超过 5 条」，所以上限是 5 条。
2. 进入条件：摘引「段落若在最近 3 轮对话里重复出现过，就被压成一条缓存记录」，重复出现才进缓存。
3. 复现结论：摘引「独立复现报告的时延降幅是 28%，趋势一致、幅度略低」，趋势一致。
"""
ANSWER_LISTEN = """## 听知作答

缓存只保留反复出现的段落。命中率先快后慢。
"""

# ---------------------------------------------------------------- sources.md 的表
COV_ROWS = [
    ("U1", "摘要", "一句话交代问题、做法与主要结果", "正文 §1"),
    ("U2", "1. 引言", "token 花费随段落数线性上涨，重复段落占比高", "正文 §1"),
    ("U3", "2. 方法", "重复段落压成缓存，模型按需取用", "正文 §2"),
    ("U4", "3. 实验设置", "4 块 GPU、命中率 62%、时延下降 31%", "正文 §3"),
    ("U5", "4. 主要结果", "时延从 120 毫秒降到 83 毫秒，走势先快后慢", "正文 §3"),
    ("U6", "5. 消融与局限", "去重步骤贡献 9 个百分点，长对话未验证", "正文 §4"),
    ("U7", "6. 结论与展望", "轻量节省手段，未来做自适应上限", "收束句"),
    ("U8", "参考文献", "两篇合成文献", "不讲：仅备查"),
]
SOURCE_ROWS = [
    ("S0", "TinyCache · 合成作者", "v2 · 2024-06", "https://arxiv.org/abs/2406.01234 · 2026-11-20", "一手", "不适用",
     "全文", "G1 G3", "在用", "是", "{S0}"),
    ("S1", "独立复现笔记 · 复现组", "2025-03", "https://darkish.example/replication · 2026-11-20", "二手",
     "同行复现，免查", "全文", "G2", "在用", "是", "{S1}"),
    ("S2", "Memory-augmented networks · 合成作者", "2016", "https://darkish.example/memory · 2026-11-20", "一手",
     "不适用", "摘要级核对", "", "锚点", "是", "{S2}"),
]
GAP_ROWS = [
    ("G1", "T1", "§2", "缓存条目上限如何确定？", "无:论文只给了数字", "tinycache paragraph cache limit", "2", "1",
     "S0 §2", "已闭合"),
    ("G2", "T3", "§4", "时延下降幅度有没有独立复现？", "不足:只有作者自述", "tinycache replication latency", "3", "1",
     "S1", "已闭合"),
    ("G3", "T2", "文首", "有没有新版本或勘误？", "无", "tinycache arxiv submission history", "1", "0", "S0", "已闭合"),
]
K_HEAD = ("K#", "位置", "句子", "出处定位", "出处原意", "支持度", "限定", "失真", "时效", "逐字摘录", "处置")
# 限定格四选一（source-reading「Checker 口径」）：保留、丢失、不涉后须带「：」与内容（裸写报 QUAL BAD NONE），「无」只在逐字摘录不含一档词时用（裸「无」配含一档词的摘录报 QUAL BARE NONE）
K_ROWS = {
    "K1": ("§3", "实测在 4 块 GPU 上完成，命中率约 62%，端到端时延下降 31%", "S0 §3 · [1]",
           "论文自述在 4 块 GPU 上命中率为 62%、时延下降 31%", "完整", "无", "无", "否",
           "我们在 4 块 GPU 上评测，命中率为 62%，端到端时延下降 31%", "保留"),
    "K2": ("§2.2", "段落若在最近 3 轮对话里重复出现过，就被压成一条缓存记录", "S0 §2 · [1]",
           "重复出现的段落才进入缓存", "完整", "保留：只有当…才→若…就", "无", "否",
           "只有当段落在最近 3 轮对话中重复出现时，它才会进入缓存", "保留"),
    "K3": ("§2.2", "缓存条目不超过 5 条", "S0 §2 · [1]", "缓存条目不超过 5 条", "完整", "保留：不超过→不超过", "无", "否",
           "缓存条目不超过 5 条", "保留"),
    "K4": ("§3", "独立复现报告的时延降幅是 28%", "S1 §2 · [2]", "复现的时延降幅为 28%", "完整", "无", "无", "否",
           "时延下降幅度为 28%，略低于论文自述", "保留"),
    "K5": ("§3", "复现实验在 2 块 GPU 上得到了一致的趋势", "S0 §3+S1 §1 · [1][2]",
           "两份材料分别给出 4 块与 2 块 GPU 的设置，趋势一致", "完整", "无", "无", "否",
           "S0：我们在 4 块 GPU 上评测；S1：硬件为 2 块 GPU", "保留"),
    "K6": ("§2.2", r"权重的更新规则是 $\alpha \leftarrow \alpha + 0.1$，步长 0.1 由验证集选定", "S0 §2 · [1]",
           "步长 0.1 由验证集选定", "完整", "无", "无", "否",
           r"更新规则为 $\alpha \leftarrow \alpha + 0.1$，其中步长 0.1 由验证集选定", "保留"),
    "K7": ("§2.2", "权重的更新方式与理论锚点里的记忆模块思想相通", "S2 摘要 · [3]", "提出可读写外部存储的记忆模块",
           "完整", "无", "无", "否", "We propose a memory module that reads and writes to an external store", "保留"),
    "K8": ("§4", "截至 2024 年 6 月，官方仓库还没有发布新版本", "S0 文首 · [1]", "本文为 v2，修订于 2024 年 6 月",
           "完整", "无", "无", "是", "本文为 v2，修订于 2024 年 6 月", "保留"),
}
L_ROWS = [
    ("L1", "未在长对话上验证（S0 §5）", "§4"),
    ("L2", "段落几乎不重复时没有收益（S0 §5）", "§4"),
]
# 覆盖对账：去向不以「不讲」起头的 7 个单元各一条已覆盖的 V 行（U8 去向为不讲，不进）；落点摘引逐字落在草稿与成稿的同一行里，且不含竖线
V_HEAD = ("V#", "U#", "要点", "草稿落点", "判定", "处置")
V_LAND = {
    "U1": "§1「每次都把检索到的段落整段塞进提示词」", "U2": "§1「token 花费随段落数线性上涨」", "U3": "§2.2「就被压成一条缓存记录」",
    "U4": "§3「实测在 4 块 GPU 上完成，命中率约 62%，端到端时延下降 31%」", "U5": "§3「命中集中在第 50~200 条查询之间」",
    "U6": "§4「长对话上的表现尚未验证」", "U7": "§4「除非业务里重复段落占比很高，否则不宜先上缓存」",
}
V_ROWS = {f"V{i}": (f"U{i}", next(r[2] for r in COV_ROWS if r[0] == f"U{i}"), V_LAND[f"U{i}"], "已覆盖", "") for i in range(1, 8)}
# 外行补阙：新增文字在成稿 §2.2 里、草稿里没有；纯汉字，PATCH WORDS 按 CJK 字数计
PATCH_TEXT = "超出时最旧的记录先被换出"


def row(cells) -> str:
    return "| " + " | ".join(cells) + " |"


def set_cell(rowline: str, index: int, value: str) -> str:
    """把表格行第 index 格（1 起）改成 value；空值给出一个空格，与模板的空格形态一致。"""
    parts = rowline.split("|")
    parts[index] = f" {value} " if value else " "
    return "|".join(parts)


def k_row(kid: str) -> str:
    return row([kid] + list(K_ROWS[kid]))


def v_row(vid: str) -> str:
    return row([vid] + list(V_ROWS[vid]))


def pending_row(kid: str, cells) -> str:
    """待核表一行：K# 加对账回执的前三格（位置、句子、出处定位）。"""
    return row([kid] + list(cells[:3]))


def pending_md() -> str:
    return "\n".join([row(["K#", "位置", "句子", "出处定位"])] + [pending_row(k, K_ROWS[k]) for k in sorted(K_ROWS)]) + "\n"


def progress_md(sha: str, name: str = NOTE_NAME, cov: str = "") -> str:
    """进度清单：FP-04 要求基线 sha256 在这里登记；cov 是 SR-01 输出的 COV FROZEN 行，SR-04 靠它判断冻结件缺失是 ABORT 还是 COV NOFREEZE。"""
    head = f"- [x] Phase 0 覆盖表冻结 cov-frozen.txt {cov}\n" if cov else ""
    return f"# 进度清单\n\n{head}- [x] Phase 4 快照 draft/{name} sha256 {sha}\n"


def sources_md(sha: dict) -> str:
    lines = ["# 信源登记 · TinyCache 段落缓存", "", "## 新鲜度探针",
             "所据版本 arXiv v2 · 2024-06 · 最新版本 v2（无更新） · 勘误 / 撤稿 / 弃用 无 · 查法 arXiv abs 页 Submission history · 查询日期 2026-11-20",
             "## 覆盖表", row(["U#", "单元", "一句话要点", "去向"])]
    lines += [row(list(r)) for r in COV_ROWS]
    lines += ["## 信源表", row(["S#", "题名·作者/机构", "版本·日期", "URL·访问日期", "等级", "横向核查", "通读范围",
                            "服务 G#", "状态", "抓取成功", "快照 sha256"])]
    lines += [row(list(r)).replace("{%s}" % r[0], sha[r[0]]) for r in SOURCE_ROWS]
    lines += ["## 缺口单", row(["G#", "触发", "位置", "待答问句", "材料内查找", "查询串", "调用", "跳", "结论", "状态"])]
    lines += [row(list(r)) for r in GAP_ROWS]
    lines += ["## 对账回执", row(list(K_HEAD))] + [k_row(k) for k in sorted(K_ROWS)]
    lines += [row(["L#", "局限（S0 定位）", "正文位置"])] + [row(list(r)) for r in L_ROWS]
    lines += [row(list(V_HEAD))] + [v_row(v) for v in sorted(V_ROWS)]
    # 回执行照 source-reading §3 模板：§9 的 WORDS、COUNTS、COVERAGE 三行原样粘贴，COVERAGE 行末加首轮三项。数字是干净夹具上手抄的回执占位，
    # 没有脚本读它（SR-04 的 rc() 只读对账回执里的 K、V、L 行），不作断言依据；草稿或回执改动后要手动同步
    lines += ["WORDS: 草稿 749 / 上限 10000 / 余量 9251"
              " · COUNTS 不支持 0 / 部分 0 / 限定丢失 0 / 失真 0 / 照搬 0 / 时效无日期 0 / 摘录/数字未命中 0 / 局限未映射 0 / 回执 8 行"
              " · COVERAGE: 进对账 8 / 漏写 0 / 部分 0 / 失真 0 / 不讲 1（其中对账期改判 0）/ 未闭合 0 / 首轮 漏写 0 部分 0 失真 0"
              " · 核验方式 独立核验 · Read 复核 不适用 · 复用检测 同语种", ""]
    return "\n".join(lines)


def polish_log_md(sha: str) -> str:
    """精修纪要：一条外行补阙登记行，照 final-polish §6 模板一行一条，新增文字照抄成稿 §2.2 里的逐字文字（FP-04 的 PATCH LOST 据此核成稿）。"""
    return ("# 成文精修纪要 · 013-tinycache\n"
            f"- 基线：draft/{NOTE_NAME} sha256 {sha}（与进度清单一致） · 勘误：无\n"
            f"- 外行补阙：§2.2 | 机制步骤缺失 | 「{PATCH_TEXT}」 | S0 §2\n")


def units_of(md: str) -> str:
    """镜像 SR-01 的取单元逻辑：围栏外以「## 」起头的行，剥掉前缀。"""
    out, in_fence = [], False
    for line in md.split("\n"):
        if re.match(r"^[ \t]*(```|~~~)", line):
            in_fence = not in_fence
        elif not in_fence and line.startswith("## "):
            out.append(re.sub(r"^## +", "", line))
    return "\n".join(out) + "\n"


def fingerprint(root: Path) -> str:
    h = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in sorted(dirnames + filenames):
            p = Path(dirpath) / name
            rel = str(p.relative_to(root))
            if p.is_symlink():
                h.update(f"L {rel} -> {os.readlink(p)}\n".encode("utf-8"))
            elif p.is_file():
                h.update(f"F {rel} {hashlib.sha256(p.read_bytes()).hexdigest()}\n".encode("utf-8"))
    return h.hexdigest()


def reclaim(path: Path, marker: Path) -> None:
    """只删除本脚本产出的夹具目录：目录为空，或旁边有指纹标记文件才删；--out 指到别处时不误删同名的 fixtures/clean。"""
    if path.is_symlink():
        raise SystemExit(f"ABORT: {path} 是符号链接，拒绝删除")
    if not path.exists():
        return
    if marker.is_file() or not any(path.iterdir()):
        shutil.rmtree(path)
    else:
        raise SystemExit(f"ABORT: {path} 非空且没有 {marker.name}，不是本脚本的产物，拒绝删除；确认后换 --out 或手动移走")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="build the clean synthetic lab fixture")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="门禁回归的输出目录，夹具写到 <out>/fixtures/clean")
    ap.add_argument("--path", default="/usr/bin:/bin", help="FP-07 生成 polish/lay 时钉给脚本的 PATH；换 awk 时由 gate_regression.py 传入带 shim 目录的值")
    args = ap.parse_args(argv)
    if not args.path.strip():
        print("ABORT: --path 为空", file=sys.stderr)
        return 2
    out = Path(args.out).resolve()
    clean, marker, fp07 = out / "fixtures" / "clean", out / "fixtures" / "clean.fingerprint", out / "FP-07.sh"
    sr01 = out / "SR-01.sh"
    for need, why in ((fp07, "夹具的 polish/lay 由 FP-07 在夹具上生成"), (sr01, "夹具的覆盖表冻结件由 SR-01 在夹具上生成")):
        if not need.is_file():
            print(f"ABORT: 缺 {need}，先跑 extract（{why}）", file=sys.stderr)
            return 2
    clean.parent.mkdir(parents=True, exist_ok=True)
    reclaim(clean, marker)
    clean.mkdir()
    marker.write_text("building\n", encoding="utf-8")  # 先落标记，中途失败也不会留下下次拒删的半成品
    files = {
        "orig/paper.md": PAPER_MD, "orig/paper.html": PAPER_HTML,
        "lab/sources/S0.txt": PAPER_MD, "lab/sources/S1.txt": S1_TXT, "lab/sources/S2.txt": S2_TXT,
        "lab/units.txt": units_of(PAPER_MD), "lab/private.txt": PRIVATE_TXT,
        f"lab/draft/{NOTE_NAME}": DRAFT_MD, f"doc/{NOTE_NAME}": FINAL_MD,
        "doc/other.md": OTHER_MD, "doc/README.md": README_MD, "doc/research/map.md": MAP_MD,
        "doc/.archive/old.md": ARCHIVE_MD, "ext/legacy.md": LEGACY_MD,
        "lab/polish/lay/answer-open.md": ANSWER_OPEN, "lab/polish/lay/answer-listen.md": ANSWER_LISTEN,
        "lab/pending.md": pending_md(), f"lab/draft/first.md": DRAFT_MD,
    }
    sha = {sid: hashlib.sha256(files[f"lab/sources/{sid}.txt"].encode("utf-8")).hexdigest() for sid in ("S0", "S1", "S2")}
    files["lab/sources.md"] = sources_md(sha)
    draft_sha = hashlib.sha256(DRAFT_MD.encode("utf-8")).hexdigest()
    files["lab/progress.md"] = progress_md(draft_sha)
    files["lab/polish-log.md"] = polish_log_md(draft_sha)
    for rel, text in files.items():
        (clean / rel).parent.mkdir(parents=True, exist_ok=True)
        (clean / rel).write_bytes(text.encode("utf-8"))
    (clean / "doc" / "linked").symlink_to("../ext")
    print(f"写入 {clean}：{len(files)} 个文件 + 符号链接 doc/linked -> ../ext")

    # Phase 0 出口：SR-01 首跑写覆盖表冻结件并输出 COV FROZEN 行，行文登记进 progress.md（SR-04 的冻结比对与「登记而缺件即 ABORT」都靠它）
    env1 = {"PATH": args.path, "HOME": str(clean), "GL_L": str(clean / "lab"), "GL_T": "md", "GL_R": str(clean / "orig" / "paper.md"), "GL_E": END_MARK}
    res1 = subprocess.run(["/bin/bash", str(sr01)], cwd=clean, env=env1, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
    frozen = re.search(r"^(COV FROZEN: \d+ 行 sha256=[0-9a-f]{64})$", res1.stdout, re.M)
    if res1.returncode != 0 or not frozen or "UNIT MISS: 0" not in res1.stdout or not (clean / "lab" / "cov-frozen.txt").is_file():
        print("ABORT: SR-01 在夹具上未写出覆盖表冻结件\n" + res1.stdout[-600:] + res1.stderr[-300:], file=sys.stderr)
        return 1
    print("SR-01（在夹具上生成覆盖表冻结件）：" + frozen.group(1))
    (clean / "lab" / "progress.md").write_bytes(progress_md(draft_sha, cov=frozen.group(1)).encode("utf-8"))

    env = {"PATH": args.path, "HOME": str(clean), "GL_L": str(clean / "lab"), "GL_F": str(clean / "doc" / NOTE_NAME)}
    res = subprocess.run(["/bin/bash", str(fp07)], cwd=clean, env=env, capture_output=True, text=True,
                         stdin=subprocess.DEVNULL, timeout=60)
    print("FP-07（在夹具上生成 polish/lay）：")
    print(res.stdout.rstrip())
    if res.stderr.strip():
        print("stderr: " + res.stderr.strip()[:400], file=sys.stderr)
    if res.returncode != 0 or "== END ==" not in res.stdout:
        print("ABORT: FP-07 未正常结束", file=sys.stderr)
        return 1
    fp = fingerprint(clean)
    marker.write_text(fp + "\n", encoding="utf-8")
    print(f"夹具指纹 {fp[:16]}… 已写入 {marker}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
