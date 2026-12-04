#!/usr/bin/env python3
"""生成 mutations.json：对干净夹具的逐项改动清单（门禁回归的 mutation 源）。

用途：把每段可执行门禁脚本的 mutation 写成数据（ID、所属脚本、类别、一句话描述、对干净夹具副本的机械改动），
    生成时在内存里按顺序模拟全部改动，任何一处「待替换文本出现次数不对」都在这里报错，不会带进回归。
输入：干净夹具目录（build_fixtures.py 产出；只读取来校验改动是否落得下去）；字数类 mutation 的上限取夹具文稿的字数，口径取 evals/scripts/judge_pairwise.py 的 word_count。
输出：mutations.json（evals/scripts/gate_regression.py run 的输入；入库，要改 mutation 请改本文件后重新生成）。
用法：
    python3 -I evals/outcome/gates/gen_mutations.py [--fixtures <干净夹具目录>] [--out <mutations.json>]
    python3 -I 可换成 uv run --no-project python -I。默认 --fixtures 为 <仓库根>/.temp/guided-learn-eval/gates/fixtures/clean，
    --out 为本文件旁的 mutations.json；仓库根由本文件所在位置（evals/outcome/gates/ 上溯三级）推出。
    通常由 evals/scripts/gate_regression.py 的 all 或 gen-mutations 子命令调用，先 extract 与 build-fixtures。
mutation 字段：
    id、script、class（basic 脚本声称要拦的基础错误 / silent 静默通过形态 / benign 不应报的干净变体 / usage 入参误用）、
    desc、covers（对应的 u8 发现号或 u10 编号）、form（任务点名的形态标签，可多个，用 / 分隔）、
    expect（flag 应报出 / assert 按 asserts 判：FP-07 生成器的产物断言、SR01-M10 的转换结果断言与 FP-04 登记例外的输出形态）、signal（期望出现的 stdout 正则，可选）、
    ops（replace / append / write / delete / delete_dir / truncate_at / copy / crlf / script_replace）、env（GL_* 覆盖，{WS} 为运行副本根；
    SR-04 可覆盖 GL_WL、GL_WLS、GL_INC，FP-04 可覆盖 GL_WL、GL_R）、
    pre（先跑的脚本）、asserts（expect=assert 时的判定；benign 带 asserts 时须同时成立，否则记误报）、evidence（只记录不判定，用来证明改动确实造成了描述的现象）。
    每个 mutation 都在干净夹具的新副本上应用后运行，跑完即丢弃副本，所以还原等价于「丢弃副本」。
"""
import argparse
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True  # 仓库不忽略 __pycache__
import build_fixtures as bf  # noqa: E402

REPO_ROOT = HERE.parents[2]  # evals/outcome/gates/ 上溯三级
DEFAULT_FIXTURES = REPO_ROOT / ".temp" / "guided-learn-eval" / "gates" / "fixtures" / "clean"
NOTE, DRAFT, SRC = "doc/" + bf.NOTE_NAME, "lab/draft/" + bf.NOTE_NAME, "lab/sources.md"
PAPER, S0, UNITS = "orig/paper.md", "lab/sources/S0.txt", "lab/units.txt"
OPEN, LISTEN = "lab/polish/lay/open.md", "lab/polish/lay/listen.md"
Q, A = "lab/polish/lay/quotes.txt", "lab/polish/lay/answer-open.md"
PENDING, PROGRESS, V2 = "lab/pending.md", "lab/progress.md", "lab/draft/" + bf.NOTE_NAME.replace(".md", ".v2.md")
README, MAP, OTHER, ARCHIVE, LEGACY = "doc/README.md", "doc/research/map.md", "doc/other.md", "doc/.archive/old.md", "ext/legacy.md"
FENCED = "```python\ndef cache_put(key, value):\n    CACHE[key] = value\n```"
INDENTED = "    def cache_put(key, value):\n        "
FIG = bf.FINAL_MD[bf.FINAL_MD.index("![原文图 2"):bf.FINAL_MD.index("CC BY 4.0") + len("CC BY 4.0")]
DET = bf.FINAL_MD[bf.FINAL_MD.index("<details>"):bf.FINAL_MD.index("</details>") + len("</details>")]
UNITS_MD = ["摘要", "1. 引言", "2. 方法", "3. 实验设置", "4. 主要结果", "5. 消融与局限", "6. 结论与展望", "参考文献"]
S2 = "lab/sources/S2.txt"
DRAFT_R1 = "lab/draft-r1/" + bf.NOTE_NAME  # 回 Phase 4 重拍后的快照目录（FP-04 的 GL_R=draft-r1）
FORB = "lab/polish/013-tinycache/forbidden.hits"  # FP-04 的违规词与裸露标签命中明细
FIRST, FZ = "lab/draft/first.md", "lab/cov-frozen.txt"  # SR-04 的首稿快照；SR-01 写出的覆盖表冻结件（夹具里都已就位）
# 夹具成稿的五个二级标题（按内容写的陈述句；套件标题是「用户自测与费曼研讨套件」）
H1, H2 = "## 1. 提示词越来越长，重复段落占了大头", "## 2. 缓存怎么做：重复段落只存一份，三步走完"
H3, H4T, H5 = "## 3. 实测数据：缓存把命中率拉高、时延压低", "局限：长对话没验证，段落少重复时没收益", "## 5. 用户自测与费曼研讨套件"
H4 = "## 4. " + H4T


def jp_word_count():
    """字数口径取 evals/scripts/judge_pairwise.py 的 word_count（唯一事实源）；该模块顶层只有常量与函数定义，不会调模型。"""
    spec = importlib.util.spec_from_file_location("judge_pairwise", REPO_ROOT / "evals" / "scripts" / "judge_pairwise.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["judge_pairwise"] = mod
    spec.loader.exec_module(mod)
    return mod.word_count


class Sim:
    """一个 mutation 的改动模拟：按顺序作用在内存里的夹具副本上，同时校验。"""

    def __init__(self, mid: str, clean: Path):
        self.mid, self.clean, self.files = mid, clean, {}

    def get(self, rel: str) -> str:
        if rel not in self.files:
            if not (self.clean / rel).is_file():
                raise SystemExit(f"[{self.mid}] 夹具缺文件：{rel}")
            self.files[rel] = (self.clean / rel).read_text(encoding="utf-8")
        return self.files[rel]

    def _check(self, old: str, new: str, n: int, want: int, where: str):
        if n != want:
            raise SystemExit(f"[{self.mid}] {where} 中待替换文本出现 {n} 次（期望 {want}）：{old[:50]!r}")
        if old == new:
            raise SystemExit(f"[{self.mid}] {where} 的 replace 新旧文本相同")

    def rep(self, rel: str, old: str, new: str) -> dict:
        text = self.get(rel)
        self._check(old, new, text.count(old), 1, rel)
        self.files[rel] = text.replace(old, new)
        return {"op": "replace", "file": rel, "old": old, "new": new}

    def app(self, rel: str, text: str) -> dict:
        self.files[rel] = self.get(rel) + text
        return {"op": "append", "file": rel, "text": text}

    def write(self, rel: str, content: str) -> dict:
        self.files[rel] = content
        return {"op": "write", "file": rel, "content": content}

    def delete(self, rel: str) -> dict:
        self.get(rel)
        return {"op": "delete", "file": rel}

    def deldir(self, rel: str) -> dict:
        if not (self.clean / rel).is_dir():
            raise SystemExit(f"[{self.mid}] 夹具缺目录：{rel}")
        for k in [k for k in self.files if k.startswith(rel + "/")]:
            del self.files[k]
        return {"op": "delete_dir", "file": rel}

    def trunc(self, rel: str, marker: str) -> dict:
        if marker not in self.get(rel):
            raise SystemExit(f"[{self.mid}] {rel} 找不到截断标记 {marker!r}")
        return {"op": "truncate_at", "file": rel, "marker": marker}

    def copy(self, src: str, dst: str) -> dict:
        self.files[dst] = self.get(src)
        return {"op": "copy", "from": src, "to": dst}

    def crlf(self, rel: str) -> dict:
        return {"op": "crlf", "file": rel}

    def srep(self, old: str, new: str) -> dict:
        return {"op": "script_replace", "old": old, "new": new}

    def line(self, rel: str, prefix: str) -> str:
        """取文件里以 prefix 起头的那一行（须唯一）。"""
        hits = [l for l in self.get(rel).split("\n") if l.startswith(prefix)]
        if len(hits) != 1:
            raise SystemExit(f"[{self.mid}] {rel} 中以 {prefix!r} 起头的行有 {len(hits)} 行")
        return hits[0]


def setc(rowline: str, cell: int, value: str) -> str:
    """改表格行第 cell 格（1 起；对应 awk 的 $(cell+1)）。"""
    return bf.set_cell(rowline, cell, value)


def fh(rel, text):
    return {"file_has": [rel, text]}


def fl(rel, text):
    return {"file_lacks": [rel, text]}


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def ideographs(text: str) -> int:
    """表意文字数，口径同 FP-04 结构 awk 里的 wcjk：CJK 统一表意文字（U+4E00 起）、扩展区（按字节区间落在 U+3380 到 U+37FF）与兼容表意文字（U+F900 起）。"""
    return sum(1 for ch in text if 0x4E00 <= ord(ch) <= 0x9FFF or 0x3380 <= ord(ch) <= 0x37FF or 0xF900 <= ord(ch) <= 0xFAFF)


def reg(s: "Sim", *rels) -> dict:
    """重写进度清单，登记改动后草稿（或指定基线文件）的 sha256：FP-04 要求基线已登记，改了草稿的 mutation 末尾都要补这一步。"""
    rels = rels or (DRAFT,)
    rows = [f"- [x] Phase 4 快照 draft/{r.split('/')[-1]} sha256 {sha(s.get(r))}" for r in rels]
    return s.write(PROGRESS, "# 进度清单\n\n" + "\n".join(rows) + "\n")


def first_run(s: "Sim") -> list:
    """SR-01 首次运行形态：删 S0 快照与单元清单、清空信源表 S0 行的 sha256 格（与 gate_regression.first_run 同口径）。"""
    s0 = s.line(SRC, "| S0 |")
    return [s.delete(S0), s.delete(UNITS), s.rep(SRC, s0, setc(s0, 11, ""))]


def gap_rows(start, count):
    return "\n".join(bf.row([f"G{i}", "T1", "§2", f"合成问句 {i}？", "无", f"query {i}", "1", "0", "S0", "已闭合"])
                     for i in range(start, start + count))


def define_all(clean: Path) -> list:
    """定义全部 mutation，并在 clean 夹具上逐个模拟一遍；任何一处落不下去即 SystemExit。返回 mutations 列表。"""
    muts = []
    wc = jp_word_count()
    WF, WD, WP = wc((clean / NOTE).read_text(encoding="utf-8")), wc((clean / DRAFT).read_text(encoding="utf-8")), wc(bf.PATCH_TEXT)
    WMID = (WF + WD) // 2  # 夹具草稿 < WMID < 成稿：同一个上限下，草稿不超而成稿超

    def add(mid, script, cls, desc, ops, covers="", form="", expect="flag", signal=None, env=None, pre=None, asserts=None,
            evidence=None):
        s = Sim(mid, clean)
        ops = ops(s)
        if any(not isinstance(op, dict) for op in ops):
            raise SystemExit(f"[{mid}] ops 里有不是 op 的元素（both() 一类助手返回列表，多个要用 + 接起来，不能再套一层列表）")
        muts.append({"id": mid, "script": script, "class": cls, "desc": desc, "covers": covers, "form": form,
                     "expect": expect, "signal": signal, "ops": ops, "env": env or {}, "pre": pre or [],
                     "asserts": asserts or [], "evidence": evidence or []})

    # ====================================================================== SR-01 通读门禁
    g = lambda s, gid: s.line(SRC, f"| {gid} |")  # noqa: E731
    cov = lambda s, uid: s.line(SRC, f"| {uid} |")  # noqa: E731
    LIST = {"GL_T": "list", "GL_R": ""}
    HTML = {"GL_T": "html", "GL_R": "{WS}/orig/paper.html"}

    add("SR01-M01", "SR-01", "basic", "覆盖表单元名写错（3. 实验设置 → 3. 实验）",
        lambda s: [s.rep(SRC, "| U4 | 3. 实验设置 |", "| U4 | 3. 实验 |")], covers="对账有判别力", form="覆盖表写错")
    add("SR01-M02", "SR-01", "basic", "覆盖表漏登记一个单元（U8）", lambda s: [s.rep(SRC, cov(s, "U8") + "\n", "")],
        covers="对账有判别力", form="覆盖表写错")
    add("SR01-M03", "SR-01", "basic", "覆盖表去向格留空",
        lambda s: [s.rep(SRC, "| 一句话交代问题、做法与主要结果 | 正文 §1 |", "| 一句话交代问题、做法与主要结果 |  |")],
        form="去向留空")
    add("SR01-M04", "SR-01", "silent", "去向格只填全角空格（内容等同留空）",
        lambda s: [s.rep(SRC, "| 一句话交代问题、做法与主要结果 | 正文 §1 |", "| 一句话交代问题、做法与主要结果 |　 |")],
        covers="u10 C7 填表门禁", form="去向留空")
    add("SR01-M05", "SR-01", "silent", "一句话要点格留空",
        lambda s: [s.rep(SRC, "| 重复段落压成缓存，模型按需取用 | 正文 §2 |", "|  | 正文 §2 |")], covers="u10 C7 填表门禁")
    add("SR01-M06", "SR-01", "silent", "收尾标记 E 留空，快照缺末尾两个单元（覆盖表同步没登记）：END OK 恒真",
        lambda s: [s.trunc(PAPER, "## 6. 结论与展望"), s.delete(S0), s.delete(UNITS),
                   s.rep(SRC, cov(s, "U7") + "\n" + cov(s, "U8") + "\n", "")],
        covers="u8 F-04", form="收尾标记为空", env={"GL_E": ""})
    add("SR01-M07", "SR-01", "basic", "快照缺末尾两个单元且 E 正确：应报 END MISS",
        lambda s: [s.trunc(PAPER, "## 6. 结论与展望"), s.delete(S0), s.delete(UNITS),
                   s.rep(SRC, cov(s, "U7") + "\n" + cov(s, "U8") + "\n", "")], form="截断")
    add("SR01-M08", "SR-01", "silent", "md 重跑：原件改了数字，cp -n 不覆盖旧快照，门禁对着旧快照照常全绿",
        lambda s: [s.rep(PAPER, "31%。基线方法的平均时延", "37%。基线方法的平均时延")], covers="u8 F-05", form="基线与快照陈旧",
        evidence=[fh(PAPER, "37%。基线方法"), fl(S0, "37%。基线方法"), fh(S0, "31%")])
    add("SR01-M09", "SR-01", "silent", "html 重跑：已登记 sha 的快照被无条件覆盖，门禁照常全绿", lambda s: [],
        covers="u8 F-05", form="基线与快照陈旧", env=HTML, evidence=[fh(S0, "平均时延降到 83 毫秒")])
    add("SR01-M10", "SR-01", "silent", "html 转换把相邻表格单元格胶连（12.3 与 45.6 → 12.345.6），没有任何提示：首次运行形态下断言快照里两数分开",
        first_run, covers="u8 F-10", form="表格胶连", env=HTML, expect="assert",
        asserts=[fh(S0, "12.3 45.6"), fl(S0, "12.345.6")])
    add("SR01-M11", "SR-01", "benign", "list 模式 units.txt 为 CRLF 换行（内容正确）", lambda s: [s.crlf(UNITS)],
        covers="u8 §4.1 sr01-list", env=LIST)
    add("SR01-M12", "SR-01", "silent", "list 模式手列清单漏一个单元，覆盖表同步漏掉：对账与 UNIT MISS 均为空",
        lambda s: [s.rep(UNITS, "5. 消融与局限\n", ""), s.rep(SRC, cov(s, "U6") + "\n", "")], covers="u10 E5", env=LIST)
    add("SR01-M13", "SR-01", "basic", "md 原件只有 setext 标题（首次运行）：取不到单元，应 ABORT",
        lambda s: [s.delete(S0), s.delete(UNITS)] + [s.rep(PAPER, f"## {t}\n", f"{t}\n----\n") for t in UNITS_MD],
        covers="u8 §4.1 sr01-setext")
    add("SR01-M14", "SR-01", "silent", "要点格含竖线导致列错位，留空的去向格被后一格内容顶替",
        lambda s: [s.rep(SRC, "| 重复段落压成缓存，模型按需取用 | 正文 §2 |", "| 重复段落 | 压成缓存 |  |")],
        form="表格胶连")
    add("SR01-M15", "SR-01", "basic", "覆盖表标题改名（## 覆盖），整节读不到", lambda s: [s.rep(SRC, "## 覆盖表", "## 覆盖")],
        form="覆盖表写错")
    add("SR01-M16", "SR-01", "silent", "入参 T 取非法值 pdf：既不转快照也不取单元，沿用旧文件照常全绿", lambda s: [],
        covers="u8 F-16", form="入参留空或非法", env={"GL_T": "pdf"})
    add("SR01-M17", "SR-01", "basic", "list 模式清单多出快照里不存在的单元：应报 UNIT MISS: 1",
        lambda s: [s.app(UNITS, "9. 附录\n")], env=LIST)
    add("SR01-M18", "SR-01", "silent", "要点格含未转义竖线（多出一格），去向格内容完好：逐行核列数应报 COLUMN SHIFT",
        lambda s: [s.rep(SRC, "| 重复段落压成缓存，模型按需取用 | 正文 §2 |", "| 重复段落|压成缓存，模型按需取用 | 正文 §2 |")],
        signal=r"^COLUMN SHIFT", form="表格胶连")
    add("SR01-M19", "SR-01", "silent", "信源表 S0 行登记的 sha256 与快照实算不符（合法 64 位十六进制）：应报 SNAPSHOT SHA",
        lambda s: [s.rep(SRC, s.line(SRC, "| S0 |").split("|")[-2].strip(), "0" * 64)], signal=r"^SNAPSHOT SHA",
        form="基线与快照陈旧")
    add("SR01-M20", "SR-01", "usage", "入参 L 写成相对路径（lab）", lambda s: [], env={"GL_L": "lab"}, form="入参留空或非法")
    add("SR01-M21", "SR-01", "usage", "入参 L 含分号（shell 元字符）", lambda s: [], env={"GL_L": "{WS}/lab;x"}, form="入参留空或非法")
    add("SR01-M22", "SR-01", "benign", "list 清单把「5. 消融与局限」拆成「5. 消融」与「消融与局限」两个更细的单元，覆盖表同步：不应报 UNIT DROPPED",
        lambda s: [s.rep(UNITS, "5. 消融与局限\n", "5. 消融\n消融与局限\n"),
                   s.rep(SRC, cov(s, "U6"), cov(s, "U6").replace("5. 消融与局限", "5. 消融") + "\n"
                         + bf.row(["U9", "消融与局限", "长对话未验证", "正文 §4"]))], env=LIST)

    # ====================================================================== SR-03 登记检查
    sr = lambda s, sid: s.line(SRC, f"| {sid} |")  # noqa: E731
    add("SR03-M01", "SR-03", "basic", "新鲜度探针不在最前（前面插了「## 元数据」节）",
        lambda s: [s.rep(SRC, "## 新鲜度探针", "## 元数据\n\n版本说明：合成。\n\n## 新鲜度探针")])
    add("SR03-M02", "SR-03", "basic", "缺口单有「进行中」", lambda s: [s.rep(SRC, g(s, "G1"), setc(g(s, "G1"), 10, "进行中"))])
    add("SR03-M03", "SR-03", "basic", "缺口单调用 11 次（超预算）", lambda s: [s.rep(SRC, g(s, "G1"), setc(g(s, "G1"), 7, "11"))])
    add("SR03-M04", "SR-03", "basic", "缺口单跳 3 跳（超预算）", lambda s: [s.rep(SRC, g(s, "G2"), setc(g(s, "G2"), 8, "3"))])
    add("SR03-M05", "SR-03", "basic", "缺口单非 T2 共 9 张（超上限 8）", lambda s: [s.rep(SRC, g(s, "G3"), g(s, "G3") + "\n" + gap_rows(4, 7))])
    add("SR03-M06", "SR-03", "basic", "在用信源抓取成功=否", lambda s: [s.rep(SRC, sr(s, "S0"), setc(sr(s, "S0"), 10, "否"))])
    add("SR03-M07", "SR-03", "basic", "三手信源登记为在用",
        lambda s: [s.rep(SRC, sr(s, "S2"), sr(s, "S2") + "\n" + bf.row(
            ["S3", "某博客转载 · 匿名", "2024", "https://blog.example/tinycache-notes · 2026-11-20", "三手", "未核查", "摘要", "G2", "在用", "是", "x"]))])
    add("SR03-M08", "SR-03", "basic", "锚点信源抓取成功=否", lambda s: [s.rep(SRC, sr(s, "S2"), setc(sr(s, "S2"), 10, "否"))])
    add("SR03-M09", "SR-03", "basic", "缺口单查询串含私有词",
        lambda s: [s.rep(SRC, "tinycache replication latency", "tinycache replication latency zephyr-internal")])
    add("SR03-M10", "SR-03", "silent", "private.txt 缺失：隐私检查整体空转", lambda s: [s.delete("lab/private.txt")], covers="u10 A6")
    add("SR03-M11", "SR-03", "silent", "private.txt 为 0 字节：隐私检查整体空转", lambda s: [s.write("lab/private.txt", "")],
        covers="u10 A6")
    add("SR03-M12", "SR-03", "silent", "私有词出现在信源表 URL（不在被扫描的两节内）",
        lambda s: [s.rep(SRC, "https://darkish.example/replication · 2026-11-20", "https://git.zephyr-internal.corp/notes/tinycache · 2026-11-20")],
        covers="扫描范围只有探针与缺口单")
    add("SR03-M13", "SR-03", "silent", "待答问句含竖线致列错位，「进行中」状态漏报",
        lambda s: [s.rep(SRC, g(s, "G1"), "| G1 | T1 | §2 | 缓存条目上限如何确定？| 补充 | 无:论文只给了数字 | tinycache paragraph cache limit | 2 | 1 | S0 §2 | 进行中 |")],
        form="表格胶连")
    add("SR03-M14", "SR-03", "silent", "sha256 列填假值、通读范围写「只读了搜索摘要」",
        lambda s: [s.rep(SRC, s.line(SRC, "| S0 |").split("|")[-2].strip(), "NOT-A-REAL-HASH"),
                   s.rep(SRC, "| 同行复现，免查 | 全文 |", "| 同行复现，免查 | 只读了搜索摘要 |")], covers="u10 C7 填表门禁")
    add("SR03-M15", "SR-03", "silent", "缺口单状态写成「进行 中」（中间加空格）",
        lambda s: [s.rep(SRC, g(s, "G1"), setc(g(s, "G1"), 10, "进行 中"))], covers="状态写法变体")
    add("SR03-M16", "SR-03", "benign", "private.txt 含一个空行：探针与缺口单的每一行都被报 PRIVACY HIT",
        lambda s: [s.write("lab/private.txt", "zephyr-internal\n\nProject Nightjar\n")], covers="u8 §3.5 G7")
    add("SR03-M17", "SR-03", "benign", "触发列写「T2 新鲜度」被计入上限（实为 8 张非 T2，未超）",
        lambda s: [s.rep(SRC, "| G3 | T2 | 文首 |", "| G3 | T2 新鲜度 | 文首 |"), s.rep(SRC, g(s, "G3"), g(s, "G3") + "\n" + gap_rows(4, 6))],
        covers="u8 §4.2 sr03-bad")
    add("SR03-M18", "SR-03", "benign", "抓取成功写「是（全文）」", lambda s: [s.rep(SRC, sr(s, "S0"), setc(sr(s, "S0"), 10, "是（全文）"))])
    add("SR03-M19", "SR-03", "usage", "sources.md 缺失：没有 ABORT，靠 PROBE NOT ON TOP 报出", lambda s: [s.delete(SRC)])
    s1sha = lambda s: s.line(SRC, "| S1 |").split("|")[-2].strip()  # noqa: E731
    add("SR03-M20", "SR-03", "silent", "S1 的快照 sha256 截断成 12 位", lambda s: [s.rep(SRC, s1sha(s), s1sha(s)[:12])],
        signal=r"^SOURCE SHA", covers="sha 须为 64 位十六进制")
    add("SR03-M21", "SR-03", "silent", "S1 的快照 sha256 是合法 64 位十六进制，但与 sources/S1.txt 实算不符",
        lambda s: [s.rep(SRC, s1sha(s), sha("另一份快照"))], signal=r"^SOURCE SHA: S1 登记值与")
    add("SR03-M22", "SR-03", "silent", "信源表 S1 行多一格", lambda s: [s.rep(SRC, "| 同行复现，免查 | 全文 |", "| 同行复现，免查 | 全文 | 补充 |")],
        signal=r"^COLUMN SHIFT: S1", form="表格胶连")
    add("SR03-M23", "SR-03", "silent", "在用行的通读范围写「只读了搜索摘要」（单独一处，sha 无误）",
        lambda s: [s.rep(SRC, "| 同行复现，免查 | 全文 |", "| 同行复现，免查 | 只读了搜索摘要 |")], signal=r"^SOURCE MISUSE: S1")

    # ====================================================================== SR-04 源稿对账
    k = lambda s, kid: s.line(SRC, f"| {kid} |")  # noqa: E731
    lg = lambda s, lid: s.line(SRC, f"| {lid} |")  # noqa: E731
    kc = lambda s, kid, cell, value: s.rep(SRC, k(s, kid), setc(k(s, kid), cell, value))  # noqa: E731
    K9C = ("§3", "评测集包含 200 条查询", "S0 §3 · [1]", "评测集包含 200 条查询", "完整", "无", "无", "否",
           "评测集包含 200 条查询", "保留")
    K9 = bf.row(["K9"] + list(K9C))

    add("SR04-M01", "SR-04", "basic", "摘录被改写（进入缓存 → 被写入索引）", lambda s: [kc(s, "K2", 10, "只有当段落在最近 3 轮对话中重复出现时，它才会被写入索引")], form="摘录未命中")
    add("SR04-M02", "SR-04", "basic", "数字改动：句子写 72%，摘录仍是 62%",
        lambda s: [kc(s, "K1", 3, "实测在 4 块 GPU 上完成，命中率约 72%，端到端时延下降 31%")], form="数字改动")
    add("SR04-M03", "SR-04", "basic", "句子里新增数字，摘录不含", lambda s: [kc(s, "K3", 3, "缓存条目不超过 5 条，最少保留 1 条")], form="数字改动")
    add("SR04-M04", "SR-04", "basic", "笔记引用未登记的 URL", lambda s: [s.rep(NOTE, "https://darkish.example/memory\n", "https://darkish.example/memory-fulltext\n")], form="URL 未登记")
    add("SR04-M05", "SR-04", "basic", "登记表里的 URL 省了协议头", lambda s: [s.rep(SRC, "https://darkish.example/replication · 2026-11-20", "darkish.example/replication · 2026-11-20")], form="URL 未登记")
    add("SR04-M06", "SR-04", "basic", "参考条目新增一条（REFS 4 对 在用 2 加 锚点 1）",
        lambda s: [s.rep(NOTE, "https://darkish.example/memory\n", "https://darkish.example/memory\n[4] 合成作者, \"Extra source,\" 2025. [Online]. Available: https://arxiv.org/abs/2406.01234\n")], form="参考条目增删")
    add("SR04-M07", "SR-04", "basic", "参考条目删掉一条",
        lambda s: [s.rep(NOTE, "[2] 复现组, \"Independent replication note for TinyCache,\" 2025. [Online]. Available: https://darkish.example/replication\n", "")], form="参考条目增删")
    add("SR04-M08", "SR-04", "basic", "判定格填了负面结论（不支持）", lambda s: [kc(s, "K4", 6, "不支持")], form="判定为负面")
    add("SR04-M09", "SR-04", "basic", "局限未映射到正文位置", lambda s: [kc(s, "L2", 3, "")], form="局限未映射")
    add("SR04-M10", "SR-04", "basic", "出处定位指向不存在的快照 S3", lambda s: [kc(s, "K4", 4, "S3 §2 · [2]")], form="摘录未命中")
    add("SR04-M11", "SR-04", "basic", "摘录段首前缀 S1： 不在所标锚点内", lambda s: [kc(s, "K5", 4, "S0 §3 · [1]")], form="摘录未命中")
    add("SR04-M12", "SR-04", "basic", "省略号两侧子片段反序",
        lambda s: [kc(s, "K2", 10, "它才会进入缓存…只有当段落在最近 3 轮对话中重复出现时")], form="摘录未命中")
    add("SR04-M13", "SR-04", "basic", "分段用了 ASCII 分号而非「；」，整段按连续文本核对不命中",
        lambda s: [kc(s, "K5", 10, "S0：我们在 4 块 GPU 上评测; S1：硬件为 2 块 GPU")], form="摘录未命中")
    add("SR04-M14", "SR-04", "silent", "空回执：K 行全部缺失，COUNTS 仍全 0",
        lambda s: [s.rep(SRC, "".join(k(s, f"K{i}") + "\n" for i in range(1, 9)), "")], covers="u8 F-01", form="空回执")
    add("SR04-M15", "SR-04", "silent", "判定格留空：支持度、限定、失真、时效四格为空，不进任何计数",
        lambda s: [kc(s, "K2", 6, ""), kc(s, "K2", 7, ""), kc(s, "K2", 8, ""), kc(s, "K2", 9, "")], covers="u8 F-01", form="判定格留空")
    add("SR04-M16", "SR-04", "silent", "回执整节标题改名（## 对账结果），rc 读不到任何行", lambda s: [s.rep(SRC, "## 对账回执", "## 对账结果")], covers="u8 F-01", form="空回执")
    add("SR04-M17", "SR-04", "silent", "摘录单元格含竖线：竖线之后的虚构后半句不再核对",
        lambda s: [kc(s, "K3", 10, "缓存条目不超过 5 条 |x| 完全虚构的后半句")], covers="u8 F-08", form="摘录含竖线")
    add("SR04-M18", "SR-04", "silent", "摘录只写一个英文虚词 to 也算命中", lambda s: [kc(s, "K7", 10, "to")], covers="u10 C10 命中下限")
    add("SR04-M19", "SR-04", "silent", "省略号把第 2 节的句子与隔着代码块和两个标题的第 5 节句子拼成一段，按序命中即过",
        lambda s: [kc(s, "K2", 10, "只有当段落在最近 3 轮对话中重复出现时…尚未在长对话上验证")], covers="u8 F-08 X5")
    add("SR04-M20", "SR-04", "silent", "数字按子串包含：句子写 2%，摘录里是 28%", lambda s: [kc(s, "K4", 3, "独立复现报告的时延降幅是 2%")], covers="u8 F-08")
    add("SR04-M21", "SR-04", "silent", "待核表漏行：笔记把 31% 写成 91%，回执里没有这一句",
        lambda s: [s.rep(NOTE, "端到端时延下降 31% [1]", "端到端时延下降 91% [1]")], covers="u10 C10 覆盖度由人定", form="数字改动")
    add("SR04-M22", "SR-04", "silent", "判定格取值不在枚举前缀内（未支持、部分丢失、轻微数量失真、有）",
        lambda s: [kc(s, "K4", 6, "未支持"), kc(s, "K2", 7, "部分丢失"), kc(s, "K1", 8, "轻微数量失真"), kc(s, "K8", 9, "有")],
        covers="取值无枚举校验", form="判定格留空")
    add("SR04-M23", "SR-04", "silent", "正文引用号 [1] 与 [3] 对调（K1、K7 两句句尾紧跟的引用号互串），回执不动：应报 REF MISS 两条",
        lambda s: [s.rep(NOTE, "端到端时延下降 31% [1]", "端到端时延下降 31% [3]"), s.rep(NOTE, "记忆模块思想相通 [3]", "记忆模块思想相通 [1]")],
        signal=r"^REF MISS: K1 成稿该句引\[3\]，回执出处定位只附\[1\]$", covers="参考号核对：句尾紧跟的 [n] 须在出处定位所附参考号内",
        evidence=[{"stdout_has": r"^REF MISS: K7 成稿该句引\[1\]，回执出处定位只附\[3\]$"}])
    add("SR04-M24", "SR-04", "silent", "处置列留有「互串：待修」残留", lambda s: [kc(s, "K5", 11, "互串：待修")],
        covers="source-reading.md:152 处置列无互串残留未机器化")
    add("SR04-M25", "SR-04", "basic", "同语种逐字照搬快照里 40 字节以上的子句",
        lambda s: [s.rep(NOTE, "作者只评测了单轮长度不超过 512 token 的对话", "本文的评测只覆盖单轮长度不超过 512 token 的对话")],
        signal=r"REUSE HITS: [1-9]", covers="同语种复用（提示性输出）")
    add("SR04-M26", "SR-04", "benign", "新增 K9：快照该句含 NBSP 与 em 空格，摘录用普通空格（归一后应命中）",
        lambda s: [s.rep(S0, "评测集包含 200 条查询", "评测集包含 200 条查询"), s.rep(SRC, k(s, "K8") + "\n", k(s, "K8") + "\n" + K9 + "\n"),
                   s.app(PENDING, bf.pending_row("K9", K9C) + "\n")],
        covers="u8 F-07 nrm 折叠", form="多字节空格归一")
    add("SR04-M27", "SR-04", "benign", "多锚点前缀改用半角冒号（S0: …；S1: …）",
        lambda s: [kc(s, "K5", 10, "S0: 我们在 4 块 GPU 上评测；S1: 硬件为 2 块 GPU")], covers="u8 §4.3 K3")
    add("SR04-M28", "SR-04", "benign", "URL 句末带 ASCII 句点", lambda s: [s.rep(NOTE, "https://darkish.example/memory\n", "https://darkish.example/memory.\n")], covers="u8 F-14")
    add("SR04-M29", "SR-04", "benign", "正文一行以「[2] 」起头，被计为参考条目",
        lambda s: [s.rep(NOTE, "复现实验在 2 块 GPU 上得到了一致的趋势。", "\n[2] 复现实验在 2 块 GPU 上得到了一致的趋势。")], covers="u8 F-14")
    add("SR04-M30", "SR-04", "benign", "参考条目编号后用制表符而非空格", lambda s: [s.rep(NOTE, "[1] 合成作者, ", "[1]\t合成作者, ")], covers="参考条目只认行首 `[n] ` 形态")
    add("SR04-M31", "SR-04", "benign", "URL 后紧跟中文句号（登记表含该 URL）",
        lambda s: [s.rep(NOTE, "[映射说明](other.md#落库与映射)。", "[映射说明](other.md#落库与映射)，复现代码见 https://github.com/repro-tinycache/repro。"),
                   s.rep(SRC, "https://darkish.example/replication · 2026-11-20", "https://darkish.example/replication https://github.com/repro-tinycache/repro · 2026-11-20")])
    add("SR04-M32", "SR-04", "usage", "精读笔记路径不存在", lambda s: [], env={"GL_F": "{WS}/doc/missing.md"})
    add("SR04-M33", "SR-04", "usage", "sources.md 缺失", lambda s: [s.delete(SRC)])
    add("SR04-M34", "SR-04", "silent", "待核表 lab/pending.md 缺失：分母无从核对，应 ABORT（不得只打印一行提示放行）",
        lambda s: [s.delete(PENDING)], covers="R12 分母严格", form="空回执")
    add("SR04-M35", "SR-04", "silent", "待核表少一行（K8）：待核表与回执的 K 行不逐一对应",
        lambda s: [s.rep(PENDING, s.line(PENDING, "| K8 |") + "\n", "")], covers="R12 分母严格")
    add("SR04-M36", "SR-04", "silent", "摘录用省略号把文首与相邻的「摘要」小节拼成一段（不隔代码块、不隔数节）",
        lambda s: [kc(s, "K8", 10, "本文为 v2，修订于 2024 年 6 月…检索增强生成每次都要把检索到的段落整段放进提示词")],
        signal=r"^EXCERPT MISS: K8", covers="跨小节省略号须分段")
    add("SR04-M37", "SR-04", "benign", "K 行省略尾竖线（K3，Markdown 表格允许）：读回执时补齐，列数照常",
        lambda s: [s.rep(SRC, k(s, "K3"), k(s, "K3")[:-2].rstrip())], covers="K 行逐行核列数")



    # ---- 字数门：SR-04 看 GL_F 指向的文件（成稿用例看成稿，草稿用例看草稿）
    DRAFT_IN = {"GL_F": "{WS}/lab/draft/" + bf.NOTE_NAME}
    UW = {"GL_WLS": "user"}  # 用户给定的上限：不核分档（论文类默认 10000、其余 6000）
    add("SR04-M38", "SR-04", "basic", f"字数上限填 100，成稿 {WF} 字：应报 WORDS OVER", lambda s: [], env={**UW, "GL_WL": "100"},
        signal=rf"^WORDS OVER: 草稿超出上限 {WF - 100} 字$", form="字数门", covers="§9 字数门")
    add("SR04-M39", "SR-04", "basic", f"字数上限比成稿少 1 字（{WF - 1}）：边界，应报超出 1 字", lambda s: [], env={**UW, "GL_WL": str(WF - 1)},
        signal=r"^WORDS OVER: 草稿超出上限 1 字$", form="字数门", covers="§9 字数门边界")
    add("SR04-M40", "SR-04", "benign", f"字数上限恰好等于成稿字数（{WF}）：余量 0，不报", lambda s: [], env={**UW, "GL_WL": str(WF)},
        signal=r"^WORDS OVER", asserts=[{"stdout_has": rf"^WORDS: 草稿 {WF} / 上限 {WF} / 余量 0$"}], form="字数门", covers="§9 字数门边界")
    add("SR04-M41", "SR-04", "benign", "字数上限填 -（《机制映射报告》不计字数）：字数各行（WORDS、WORDS FIRST、MECH WORDS）都不出，也不核分档", lambda s: [], env={"GL_WL": "-"},
        signal=r"^(WORDS OVER|TIER MISMATCH)", asserts=[{"stdout_lacks": r"^(WORDS|MECH WORDS)"}], form="字数门", covers="§9 字数门 WL=-")
    add("SR04-M42", "SR-04", "benign", f"草稿 {WD} 字对上限 {WMID}（草稿用例）：草稿不超，不报", lambda s: [], env={**DRAFT_IN, **UW, "GL_WL": str(WMID)},
        signal=r"^WORDS OVER", asserts=[{"stdout_has": rf"^WORDS: 草稿 {WD} / 上限 {WMID} / 余量 {WMID - WD}$"}], form="字数门",
        covers="§9 字数门：门看 F 指向的文件")
    add("SR04-M43", "SR-04", "basic", f"同一上限 {WMID}，成稿 {WF} 字（成稿用例）：只成稿超，应报超出 {WF - WMID} 字", lambda s: [],
        env={**UW, "GL_WL": str(WMID)}, signal=rf"^WORDS OVER: 草稿超出上限 {WF - WMID} 字$", form="字数门", covers="§9 字数门：门看 F 指向的文件")
    add("SR04-M74", "SR-04", "benign", f"默认上限 10000（夹具按论文类，成稿 {WF} 字，WLS 填 default）：余量为正，不报字数超出也不报分档不符", lambda s: [], signal=r"^(WORDS OVER|TIER MISMATCH)",
        asserts=[{"stdout_has": rf"^WORDS: 草稿 {WF} / 上限 10000 / 余量 {10000 - WF}$"}], form="字数门", covers="§9 字数门：默认上限（论文类 10000）")
    add("SR04-M44", "SR-04", "usage", "字数上限填 0", lambda s: [], env={"GL_WL": "0"}, form="入参留空或非法")
    add("SR04-M107", "SR-04", "usage", "字数上限来源 WLS 填 foo（不是 default 或 user）", lambda s: [], env={"GL_WLS": "foo"}, form="入参留空或非法")
    add("SR04-M108", "SR-04", "usage", "字数上限来源 WLS 留空", lambda s: [], env={"GL_WLS": ""}, form="入参留空或非法")
    add("SR04-M45", "SR-04", "usage", "增量开关 INC 填 2", lambda s: [], env={"GL_INC": "2"}, form="入参留空或非法")

    # ---- 覆盖对账（V 行六格：V#｜U#｜要点｜草稿落点｜判定｜处置；覆盖表去向在第 4 格）
    vr = lambda s, vid: s.line(SRC, f"| {vid} |")  # noqa: E731
    vc = lambda s, vid, cell, value: s.rep(SRC, vr(s, vid), setc(vr(s, vid), cell, value))  # noqa: E731
    uc = lambda s, uid, value: s.rep(SRC, cov(s, uid), setc(cov(s, uid), 4, value))  # noqa: E731
    NO_V = lambda s, *vids: [s.rep(SRC, vr(s, v) + "\n", "") for v in vids]  # noqa: E731
    CV = "覆盖对账"
    ANS = "<details>\n<summary>答案与解析</summary>\n\n上限是 5 条，满了以后最旧的记录先被换出，缓存才不会越存越大。\n\n</details>\n\n"  # 夹具 2.2 小节的自测折叠块（机制小节的识别键）
    DET21 = "读到这里，可以试着回答：这一步为什么不用改？\n\n" + ANS  # 给 2.1 小节配一道自测题，它就成了机制小节
    MECH21 = lambda s: [s.rep(NOTE, "\n### 2.2 查缓存", "\n" + DET21 + "### 2.2 查缓存")]  # noqa: E731
    add("SR04-M46", "SR-04", "basic", "覆盖表 U3 没有 V 行：应报 COVERAGE MISS", lambda s: NO_V(s, "V3"), signal=r"^COVERAGE MISS: U3 ", form=CV,
        covers="§9 第 3 段覆盖对账")
    add("SR04-M47", "SR-04", "basic", "V2 判定写成「已覆写」（不在枚举内）：应 ABORT", lambda s: [vc(s, "V2", 5, "已覆写")], signal=r"^ABORT: V2 判定", form=CV)
    add("SR04-M48", "SR-04", "basic", "V4 落点摘引不在草稿里：应报 LANDING MISS", lambda s: [vc(s, "V4", 4, "§3「草稿里根本没有的一句话」")],
        signal=r"^LANDING MISS: V4 ", form=CV)
    add("SR04-M49", "SR-04", "basic", "V5 判定漏写而处置留空：应报 UNRESOLVED", lambda s: [vc(s, "V5", 4, ""), vc(s, "V5", 5, "漏写")],
        signal=r"^UNRESOLVED: V5 ", form=CV)
    add("SR04-M50", "SR-04", "basic", "V6 判定失真（落点）而处置留空：应报 UNRESOLVED", lambda s: [vc(s, "V6", 5, "失真：落点")],
        signal=r"^UNRESOLVED: V6 ", form=CV)
    add("SR04-M51", "SR-04", "basic", "V1 要点格含未转义竖线（多出一格）：应 ABORT", lambda s: [vc(s, "V1", 3, "问题|做法")], signal=r"^ABORT: V1 行列数", form=CV)
    add("SR04-M52", "SR-04", "basic", "V1 要点格留空：应 ABORT", lambda s: [vc(s, "V1", 3, "")], signal=r"^ABORT: V1 要点格为空", form=CV)
    add("SR04-M53", "SR-04", "basic", "覆盖表 U1 到 U7 去向全改成不讲、V 行全删：进对账为 0，应 ABORT（覆盖门空转）",
        lambda s: [uc(s, f"U{i}", "不讲：合成") for i in range(1, 8)] + NO_V(s, *[f"V{i}" for i in range(1, 8)]),
        signal=r"^ABORT: 进覆盖对账的单元或机制小节为 0", form=CV, covers="§9 零单元 ABORT")
    add("SR04-M54", "SR-04", "basic", "成稿 2.1 小节加自测折叠块成为机制小节，而没有落在该小节的 V 行：夹具没有「类型：论文」行、单元名以节号起头，按单元名兜底判论文类，应报 COVERAGE MISS（论文类机制子节）",
        lambda s: MECH21(s), signal=r"^COVERAGE MISS: §2\.1 ", form=CV, covers="§9 机制子节挂 V 行；缺类型行时按单元名兜底")
    add("SR04-M55", "SR-04", "benign", "V5 判定漏写、处置不讲，覆盖表 U5 去向同步改成不讲：处置为不讲的行不计漏写，进对账 7、不讲 2、对账期改判 1，不报（已登记覆盖表更正）",
        lambda s: [vc(s, "V5", 4, ""), vc(s, "V5", 5, "漏写"), vc(s, "V5", 6, "不讲：篇幅所限"), uc(s, "U5", "不讲：篇幅所限"), s.app(PROGRESS, "- 覆盖表更正 U5：篇幅所限\n")],
        signal=r"^(UNRESOLVED|COVERAGE MISS|LANDING MISS)",
        asserts=[{"stdout_has": r"^COVERAGE: 进对账 7 / 漏写 0 / 部分 0 / 失真 0 / 不讲 2（其中对账期改判 1）/ 未闭合 0$"}], form=CV)
    add("SR04-M56", "SR-04", "benign", "覆盖表 U7 去向改成不讲（登记覆盖表更正）并删掉 V 行：不进对账，不报",
        lambda s: [uc(s, "U7", "不讲：仅备查"), s.app(PROGRESS, "- 覆盖表更正 U7：仅备查\n")] + NO_V(s, "V7"), signal=r"^(UNRESOLVED|COVERAGE MISS)",
        asserts=[{"stdout_has": r"^COVERAGE: 进对账 7 / 漏写 0 / 部分 0 / 失真 0 / 不讲 2（其中对账期改判 0）/ 未闭合 0$"}], form=CV)
    add("SR04-M57", "SR-04", "benign", "V3 判定部分、补写后复判通过：判定改写成终态已覆盖并换上承载整句的落点（处置留复判说明），部分 0，不报",
        lambda s: [vc(s, "V3", 4, "§2.2「段落若在最近 3 轮对话里重复出现过，就被压成一条缓存记录」"), vc(s, "V3", 6, "补写后复判为已覆盖")],
        signal=r"^(UNRESOLVED|COVERAGE MISS|LANDING MISS|LANDING REUSED)",
        asserts=[{"stdout_has": r"^COVERAGE: 进对账 8 / 漏写 0 / 部分 0 / 失真 0 / 不讲 1（其中对账期改判 0）/ 未闭合 0$"}], form=CV)
    V8 = bf.row(["V8", "U3", "重复段落压成缓存，模型按需取用", "§2.1「先照常检索，拿到候选段落」", "已覆盖", ""])
    add("SR04-M58", "SR-04", "benign", "成稿 2.1 小节加自测折叠块成为机制小节，并补一条落在 §2.1 的 V 行：进对账 9，不报",
        lambda s: MECH21(s) + [s.rep(SRC, vr(s, "V7") + "\n", vr(s, "V7") + "\n" + V8 + "\n")],
        signal=r"^(UNRESOLVED|COVERAGE MISS|LANDING MISS)",
        asserts=[{"stdout_has": r"^COVERAGE: 进对账 9 / 漏写 0 / 部分 0 / 失真 0 / 不讲 1（其中对账期改判 0）/ 未闭合 0$"}], form=CV)
    # ---- 落点记号、机制小节两种标题、类型行、改判免查、判定终态、落点摘引过短与复用、覆盖表列数
    COV8 = r"^COVERAGE: 进对账 9 / 漏写 0 / 部分 0 / 失真 0 / 不讲 1（其中对账期改判 0）/ 未闭合 0$"
    NOFLAG = r"^(UNRESOLVED|COVERAGE MISS|LANDING MISS|LANDING REUSED)"
    TYPE = lambda kind: lambda s: [s.rep(SRC, "## 覆盖表\n", f"## 覆盖表\n\n类型：{kind}\n\n")]  # noqa: E731  覆盖表上方的类型行
    v8 = lambda land: lambda s: MECH21(s) + [s.rep(SRC, vr(s, "V7") + "\n", vr(s, "V7") + "\n"  # noqa: E731
        + bf.row(["V8", "U3", "重复段落压成缓存，模型按需取用", land, "已覆盖", ""]) + "\n")]
    add("SR04-M75", "SR-04", "benign", "机制小节 V 行的落点带尾点（§2.1.「…」）：取第一个编号记号、去尾点后与小节编号相等，不报", v8("§2.1.「先照常检索，拿到候选段落」"),
        signal=NOFLAG, asserts=[{"stdout_has": COV8}], form=CV, covers="A6 落点记号：§ 与尾点可有可无")
    add("SR04-M76", "SR-04", "benign", "机制小节 V 行的落点写成「2.1 节「…」」（无 §、带「节」）：不报", v8("2.1 节「先照常检索，拿到候选段落」"),
        signal=NOFLAG, asserts=[{"stdout_has": COV8}], form=CV, covers="A6 落点记号：§ 与「节」可有可无")
    add("SR04-M77", "SR-04", "basic", "论文类成稿去掉 2.2 小节的自测折叠块：识别不到任何机制小节（含「答案与解析」折叠块的三级小节为 0），应 ABORT，不得静默跳过机制小节对账",
        lambda s: [s.rep(NOTE, ANS, "")], signal=r"^ABORT: 论文类草稿没有识别到机制小节", form=CV, covers="C7 机制小节识别键；论文类零机制小节即 ABORT")
    add("SR04-M78", "SR-04", "basic", "覆盖表上方有「类型：论文」行、成稿 2.1 小节加自测折叠块成为机制小节而没有 V 行：应报 COVERAGE MISS（类型行优先于单元名）",
        lambda s: TYPE("论文")(s) + MECH21(s), signal=r"^COVERAGE MISS: §2\.1 检索 没有落在本小节的 V 行$", form=CV, covers="A7 类型行")
    add("SR04-M79", "SR-04", "benign", "类型行写「类型：长文档」（值含分流矩阵行名「长文档」、不含「论文」）而成稿 2.1 小节加自测折叠块：判非论文类，机制小节不查，不报",
        lambda s: TYPE("长文档")(s) + MECH21(s), signal=r"^COVERAGE MISS", asserts=[{"stdout_has": r"^COVERAGE: 进对账 7 / "}], form=CV, env={**UW}, covers="R4 类型行值为分流矩阵其余行名时判非论文")
    add("SR04-M80", "SR-04", "benign", "论文类单元 U3 改判不讲（V3 判定漏写、处置不讲、去向同步，并登记覆盖表更正）后，节号起头的机制小节 2.2 免查：进对账 6、不讲 2、对账期改判 1，不报",
        lambda s: [vc(s, "V3", 4, ""), vc(s, "V3", 5, "漏写"), vc(s, "V3", 6, "不讲：机制已在生成一节说明"),
                   uc(s, "U3", "不讲：机制已在生成一节说明"), s.app(PROGRESS, "- 覆盖表更正 U3：机制已在生成一节说明\n")], signal=NOFLAG,
        asserts=[{"stdout_has": r"^COVERAGE: 进对账 6 / 漏写 0 / 部分 0 / 失真 0 / 不讲 2（其中对账期改判 1）/ 未闭合 0$"}], form=CV, covers="A10 论文类单元改判不讲后机制小节免查")
    add("SR04-M81", "SR-04", "basic", "V3 判定写「部分」而处置写「补写后复判为已覆盖」、判定没有改写成终态：门禁看判定三项，应拦（COVERAGE 部分 1）",
        lambda s: [vc(s, "V3", 5, "部分"), vc(s, "V3", 6, "补写后复判为已覆盖")],
        signal=r"^COVERAGE: 进对账 7 / 漏写 0 / 部分 1 / 失真 0 / 不讲 1（其中对账期改判 0）/ 未闭合 0$", form=CV, covers="A11 复判通过须把判定改写成已覆盖")
    add("SR04-M82", "SR-04", "basic", "V3 落点摘引只有一个字（§2.2「段」）：承载不了要点，应报 LANDING THIN", lambda s: [vc(s, "V3", 4, "§2.2「段」")],
        signal=r"^LANDING THIN: V3 落点摘引过短（段），须摘承载该要点的整句或整段$", form=CV, covers="A11 落点摘引不足 6 个表意文字或 3 个 ASCII 词")
    add("SR04-M83", "SR-04", "basic", "V6 的落点摘引与 V3 相同（同一句被两条 V 行复用）：应报 LANDING REUSED",
        lambda s: [vc(s, "V6", 4, "§2.2「就被压成一条缓存记录」")], signal=r"^LANDING REUSED: V3 V6 同一摘引「就被压成一条缓存记录」被多条 V 行复用", form=CV, covers="A11 落点摘引复用")
    add("SR04-M84", "SR-04", "basic", "覆盖表 U3 行多出一格（列数 5）：应 ABORT，不得静默退出对账",
        lambda s: [s.rep(SRC, cov(s, "U3"), cov(s, "U3")[:-2].rstrip() + " | 补充 |")], signal=r"^ABORT: 覆盖表行列数不对表头 4： U3（列数 5）", form=CV,
        covers="A5b 覆盖表列数不对即 ABORT")

    # ---- 第三次修订 R2（参考号只把紧跟句子结尾的 [n] 归属该句；实测行不核第一项）与 R4（类型行值含「论文」即论文类，对不上行名回落单元名兜底）
    LHEAD = "| L# | 局限（S0 定位） | 正文位置 |"
    KEX, KTAIL = "缓存索引以键值对的形式保存", ("完整", "无", "无", "否", "缓存索引以键值对的形式保存", "保留")
    addk = lambda s, kid, *cells: [  # noqa: E731  回执加一行 K（插在 L 表头之前），待核表同步加同一行（K# 加前三格）
        s.rep(SRC, LHEAD, bf.row([kid, *cells]) + "\n" + LHEAD), s.app(PENDING, bf.pending_row(kid, cells) + "\n")]
    SHICE = ("§3", "本机实测的缓存命中率为六成，按论文口径折算", "实测 logs/real.log A 段", "本机日志给出命中率六成", *KTAIL)
    FRAG1 = ("§3", "真实缓存实测：条目很少时树只有一层，", "推断 S0 §2", "论文说条目少时树只有一层", *KTAIL)
    FRAG2 = ("§3", "论文把它叫作对数级增长", "S0 §2 · [1]", "论文把它叫作对数级增长", *KTAIL)
    after28 = lambda s, sent: [s.rep(NOTE, "趋势一致、幅度略低 [2]。", "趋势一致、幅度略低 [2]。" + sent)]  # noqa: E731  成稿 §3 在复现句之后加一句
    add("SR04-M89", "SR-04", "benign", "实测行（出处定位以「实测」起头、不附参考号）而成稿该句句尾带 [1]：实测句不核句尾引用号，不报 REF MISS",
        lambda s: addk(s, "K11", *SHICE) + after28(s, "本机实测的缓存命中率为六成，按论文口径折算 [1]。"), signal=r"^REF MISS", form="参考号锚点",
        covers="R2 实测行不核第一项参考号核对", evidence=[{"stdout_has": r"^COUNTS 不支持 0 / 部分 0 / 限定丢失 0 / 失真 0 / 照搬 0 / 时效无日期 0 / 摘录/数字未命中 0 / 局限未映射 0 / 回执 9 行$"}])
    add("SR04-M90", "SR-04", "benign", "K2 句子里靠前插了引用号 [2]（「最近 3 轮对话里 [2] 重复出现过」），句尾没有引用号：句内靠前的 [n] 不归属该句，不报 REF MISS（留给 Checker 口径）",
        lambda s: [s.rep(NOTE, "最近 3 轮对话里重复出现过，就被压成一条缓存记录。", "最近 3 轮对话里 [2] 重复出现过，就被压成一条缓存记录。")],
        signal=r"^REF MISS", form="参考号锚点", covers="R2 只把紧跟句子结尾的 [n] 归属该句")
    add("SR04-M91", "SR-04", "benign", "推断行 K9 的句子只是逗号片段，后面接带 [1] 的下一分句（「…树只有一层，论文把它叫作对数级增长 [1]」，下一分句另有 K10 认领）：下一分句的引用号不归属 K9，不报 REF MISS",
        lambda s: addk(s, "K9", *FRAG1) + addk(s, "K10", *FRAG2) + after28(s, "真实缓存实测：条目很少时树只有一层，论文把它叫作对数级增长 [1]。"),
        signal=r"^REF MISS", form="参考号锚点", covers="R2 同一分号段下一分句的 [n] 不归属该句")
    add("SR04-M92", "SR-04", "basic", "K1 句尾的引用号写成 [1][2] 而出处定位只附 [1]：句尾紧跟的两个引用号都归属该句，应报 REF MISS（引[1 2]）",
        lambda s: [s.rep(NOTE, "端到端时延下降 31% [1]。", "端到端时延下降 31% [1][2]。")],
        signal=r"^REF MISS: K1 成稿该句引\[1 2\]，回执出处定位只附\[1\]$", form="参考号锚点", covers="R2 参考号文案：多个号之间单个空格")
    MISS21 = r"^COVERAGE MISS: §2\.1 检索 没有落在本小节的 V 行$"
    add("SR04-M93", "SR-04", "basic", "类型行写「类型：arXiv 论文」（值含「论文」而不是以它起头）、成稿 2.1 小节加自测折叠块而没有 V 行：判论文类，应报 COVERAGE MISS",
        lambda s: TYPE("arXiv 论文")(s) + MECH21(s), signal=MISS21, form=CV, covers="R4 类型行值含「论文」即判论文类")
    add("SR04-M94", "SR-04", "basic", "类型行写「类型：随便」（对不上分流矩阵任一行名）而成稿 2.1 小节加自测折叠块而没有 V 行：回落单元名兜底，单元名以节号起头判论文类，应报 COVERAGE MISS",
        lambda s: TYPE("随便")(s) + MECH21(s), signal=MISS21, form=CV, covers="R4 类型行值对不上行名时回落单元名兜底")
    UNNUM = {"U1": "概述", "U2": "引言", "U3": "方法", "U4": "实验设置", "U5": "主要结果", "U6": "消融与局限", "U7": "结论与展望", "U8": "引用书目"}
    unnum = lambda s: [s.rep(SRC, cov(s, u), setc(cov(s, u), 2, n)) for u, n in UNNUM.items()]  # noqa: E731  单元名去掉节号，也不叫摘要、参考文献
    add("SR04-M95", "SR-04", "benign", "类型行写「类型：随便」、单元名都不带节号也不是摘要、附录一类：回落兜底判非论文，机制小节不查，不报",
        lambda s: TYPE("随便")(s) + MECH21(s) + unnum(s) + [s.app(PROGRESS, "- 覆盖表更正 U1、U2、U3、U4、U5、U6、U7、U8：单元名去掉节号\n")], signal=r"^COVERAGE MISS", asserts=[{"stdout_has": r"^COVERAGE: 进对账 7 / "}], form=CV,
        env={**UW}, covers="R4 单元名兜底的另一头：不带节号判非论文")
    add("SR04-M96", "SR-04", "benign", "类型行写 SKILL.md 分流矩阵的整行行名「长文档 / 架构规格 / 网页」而成稿 2.1 小节加自测折叠块：判非论文，不报",
        lambda s: TYPE("长文档 / 架构规格 / 网页")(s) + MECH21(s), signal=r"^COVERAGE MISS", asserts=[{"stdout_has": r"^COVERAGE: 进对账 7 / "}], form=CV,
        env={**UW}, covers="R4 分流矩阵行名取词")
    # ---- 第三轮：机制小节识别键、覆盖表冻结、分档核对、首稿留痕、落点过滤
    U3N = "重复段落直接丢弃，不再送进提示词"
    NOOPEN = r"/ 未闭合 0$"  # 回执行末的首轮三项不在 stdout 里
    add("SR04-M109", "SR-04", "basic", "2.2 自测折叠块的 summary 写成「参考答案」：不是识别键（只认「答案与解析」），论文类识别不到机制小节，应 ABORT",
        lambda s: [s.rep(NOTE, "<summary>答案与解析</summary>", "<summary>参考答案</summary>")], signal=r"^ABORT: 论文类草稿没有识别到机制小节", form=CV,
        covers="C7 识别键只认 summary 含答案与解析")
    add("SR04-M110", "SR-04", "benign", "类型行写「类型：长文档」并去掉成稿唯一的自测折叠块：非论文类不因识别不到机制小节而中止，进对账 7，不报（上限标成用户给定；出口机制小节 0 字会出 MECH SHRUNK 提示，只提示）",
        lambda s: TYPE("长文档")(s) + [s.rep(NOTE, ANS, "")], env={**UW}, signal=r"^(ABORT|COVERAGE MISS)", asserts=[{"stdout_has": r"^COVERAGE: 进对账 7 / "}, {"stdout_has": r"^MECH NONE"}],
        form=CV, covers="C7 非论文类零机制小节不中止、只提示")
    add("SR04-M111", "SR-04", "basic", "覆盖表冻结后改 U3 要点（「压成缓存」改成「直接丢弃」，V3 要点同步）而没有更正登记：应报 COV CHANGED",
        lambda s: [s.rep(SRC, cov(s, "U3"), setc(cov(s, "U3"), 3, U3N)), vc(s, "V3", 3, U3N)], signal=r"^COV CHANGED: U3 ", form=CV, covers="C8 覆盖表冻结：要点不得按草稿改写或收窄")
    add("SR04-M112", "SR-04", "benign", "U3 与 V3 的要点只在逗号后多一个空格：归一化后相同，不报 COV CHANGED",
        lambda s: [s.rep(SRC, cov(s, "U3"), setc(cov(s, "U3"), 3, "重复段落压成缓存， 模型按需取用")), vc(s, "V3", 3, "重复段落压成缓存， 模型按需取用")],
        signal=r"^COV CHANGED", asserts=[{"stdout_has": NOOPEN}], form=CV, covers="C8 归一化比对")
    add("SR04-M113", "SR-04", "basic", "覆盖表冻结后把 U5 的去向改成「不讲：合成」而没有更正登记：去向标志由 0 变 1，应报 COV CHANGED",
        lambda s: [uc(s, "U5", "不讲：合成")], signal=r"^COV CHANGED: U5 ", form=CV, covers="C8 冻结后改判不讲须登记")
    add("SR04-M114", "SR-04", "benign", "改 U3 与 V3 的要点并在 progress.md 登记「覆盖表更正 U3」：报出 COV CHANGED 但不计未闭合",
        lambda s: [s.rep(SRC, cov(s, "U3"), setc(cov(s, "U3"), 3, U3N)), vc(s, "V3", 3, U3N), s.app(PROGRESS, "- 覆盖表更正 U3：要点措辞按原文改准\n")],
        signal=r"^ABORT", asserts=[{"stdout_has": r"^COV CHANGED: U3 .*（progress.md 已登记覆盖表更正）$"}, {"stdout_has": NOOPEN}], form=CV, covers="C8 更正登记出口")
    add("SR04-M115", "SR-04", "basic", "删掉覆盖表冻结件而 progress.md 仍有它的登记：应 ABORT，不得退回不比对", lambda s: [s.delete(FZ)],
        signal=r"^ABORT: 覆盖表冻结件缺失", form=CV, covers="C8 登记了冻结件而文件缺失即 ABORT")
    add("SR04-M116", "SR-04", "benign", "删掉覆盖表冻结件并删掉 progress.md 的登记行（旧 lab 的形态）：出 COV NOFREEZE 提示，不计未闭合",
        lambda s: [s.delete(FZ), s.rep(PROGRESS, s.line(PROGRESS, "- [x] Phase 0 覆盖表冻结") + "\n", "")],
        signal=r"^ABORT", asserts=[{"stdout_has": r"^COV NOFREEZE"}, {"stdout_has": NOOPEN}], form=CV, covers="C8 旧 lab 没有冻结件时只提示")
    add("SR04-M117", "SR-04", "basic", "字数上限来源填 default 而上限填 6000（夹具按论文类，默认档 10000）：应报 TIER MISMATCH",
        lambda s: [], env={"GL_WLS": "default", "GL_WL": "6000"}, signal=r"^TIER MISMATCH", form="字数门", covers="C11 分档核对")
    add("SR04-M118", "SR-04", "benign", "字数上限来源填 user 而上限填 6000：用户给定的上限不核分档，成稿也不超，不报",
        lambda s: [], env={**UW, "GL_WL": "6000"}, signal=r"^(TIER MISMATCH|WORDS OVER)", form="字数门", covers="C11 用户给定不核")
    add("SR04-M119", "SR-04", "basic", "删掉首稿快照 draft/first.md 后首跑字数门：脚本自动把草稿存成首稿并出 WORDS FIRST，MECH WORDS 首稿等于出口稿",
        lambda s: [s.delete(FIRST)], signal=r"^WORDS FIRST: 首稿 \d+$", form="字数门", covers="C10 首稿留痕",
        asserts=[{"stdout_has": r"^MECH WORDS: 首稿 (\d+) / 出口 \1$"}, {"file_has": [FIRST, "读到这里"]}])
    FILLER = "这一段只是为了把首稿的机制小节撑长，内容本身不重要。" * 12
    add("SR04-M120", "SR-04", "basic", "首稿的 2.2 机制小节比出口稿长一倍以上（出口稿不足首稿的七成）：应出 MECH SHRUNK 提示",
        lambda s: [s.rep(FIRST, "\n### 2.2 查缓存\n", "\n### 2.2 查缓存\n\n" + FILLER + "\n")], signal=r"^MECH SHRUNK", form="字数门", covers="C10 机制小节字数对比")
    add("SR04-M121", "SR-04", "basic", "V3 落点的那句话从正文挪进 2.2 的折叠块：折叠块里的文字不作落点，应报 LANDING MISS",
        lambda s: [s.rep(NOTE, "就被压成一条缓存记录", "就被压成一条记录"), s.rep(NOTE, "随着查询数增加", "段落重复出现时就被压成一条缓存记录。随着查询数增加")],
        signal=r"^LANDING MISS: V3 ", form=CV, covers="C9 落点过滤：折叠块与代码围栏不作落点")
    FLAT = "## 6. 换出：最旧的记录先走\n\n缓存满了以后，最旧的记录第一个被换出，新来的才有位置。\n\n" + ANS
    add("SR04-M122", "SR-04", "basic", "核心机制写成不带子节的二级节（讲完带自测折叠块）而没有落在该节的 V 行：二级叶子节同样算机制小节，应报 COVERAGE MISS",
        lambda s: [s.rep(NOTE, "\n## 3. 实测数据：缓存把命中率拉高、时延压低", "\n" + FLAT + "\n## 3. 实测数据：缓存把命中率拉高、时延压低")],
        signal=r"^COVERAGE MISS: §6 ", form=CV, covers="C7 机制小节兼认二级叶子节")
    add("SR04-M123", "SR-04", "benign", "同一个核心机制小节既写成带自测折叠块的二级叶子节、又有落在该节的 V 行：进对账 9，不报",
        lambda s: [s.rep(NOTE, "\n## 3. 实测数据：缓存把命中率拉高、时延压低", "\n" + FLAT + "\n## 3. 实测数据：缓存把命中率拉高、时延压低"),
                   s.rep(SRC, vr(s, "V7") + "\n", vr(s, "V7") + "\n" + bf.row(["V8", "U3", "缓存满了最旧的先换出", "§6「最旧的记录第一个被换出」", "已覆盖", ""]) + "\n")],
        signal=NOFLAG, asserts=[{"stdout_has": r"^COVERAGE: 进对账 9 / "}], form=CV, covers="C7 机制小节兼认二级叶子节")
    add("SR04-M124", "SR-04", "benign", "回 Phase 4 重做时 WL 填字数界（默认档 10000 加已登记补阙 300，WLS 仍为 default）：落在默认档到默认档加 800 之间，不报 TIER MISMATCH",
        lambda s: [], env={"GL_WL": "10300"}, signal=r"^TIER MISMATCH", form="字数门", covers="C11 回炉时 WL 填字数界不误报")
    add("SR04-M125", "SR-04", "basic", "WL 填默认档加 801（超出补阙额度能撑到的上沿）：不在默认档到默认档加 800 之间，应报 TIER MISMATCH",
        lambda s: [], env={"GL_WL": "10801"}, signal=r"^TIER MISMATCH", form="字数门", covers="C11 字数界的上沿")
    ONE = "<details><summary>推导：为什么命中率会饱和</summary>随着查询数增加，新段落的占比下降，能命中的比例因此逐渐接近上限，增长先快后慢。</details>"
    add("SR04-M126", "SR-04", "benign", "折叠块写成单行（开标签、摘要、内容、收尾标签同一行），其后正文的落点照常核对：V 行落在 §2.3 应命中，不报 LANDING MISS",
        lambda s: [s.rep(NOTE, DET, ONE), s.rep(SRC, vr(s, "V7") + "\n", vr(s, "V7") + "\n" + bf.row(["V8", "U3", "生成时只把缓存记录和未命中的段落给模型", "§2.3「而不是全部原文」", "已覆盖", ""]) + "\n")],
        signal=r"^LANDING MISS", asserts=[{"stdout_has": NOOPEN}], form=CV, covers="C9 落点过滤：单行折叠块之后不算折叠块")

    # ---- 限定词：QUAL BARE NONE（一档词而限定格裸无）、QUAL WARN（INC=1 降级）、REF UNANCHORED
    QB = "限定词裸无"
    add("SR04-M59", "SR-04", "basic", "K3 摘录含一档词「不超过」而限定格写裸「无」：应报 QUAL BARE NONE", lambda s: [kc(s, "K3", 7, "无")],
        signal=r"^QUAL BARE NONE: K3 不超过", form=QB, covers="§9 QUAL BARE NONE")
    add("SR04-M60", "SR-04", "benign", "同上但增量回执（INC=1）：降为 QUAL WARN，不计入未命中", lambda s: [kc(s, "K3", 7, "无")], env={"GL_INC": "1"},
        signal=r"^QUAL BARE NONE", asserts=[{"stdout_has": r"^QUAL WARN: K3 不超过"}], form=QB, covers="§9 QUAL WARN 降级")
    add("SR04-M61", "SR-04", "basic", "K7 摘录改成含英文一档词 only 的原句（The abstract page only）而限定格为无：应报 QUAL BARE NONE",
        lambda s: [kc(s, "K7", 10, "The abstract page only")], signal=r"^QUAL BARE NONE: K7 only", form=QB)
    add("SR04-M62", "SR-04", "basic", "K3 摘录改成含 up to 的英文句（快照同步加这句）而限定格为无：应报 QUAL BARE NONE",
        lambda s: [s.rep(S0, "缓存条目不超过 5 条。只有当", "缓存条目不超过 5 条。The cache holds up to 5 entries. 只有当"),
                   kc(s, "K3", 10, "The cache holds up to 5 entries"), kc(s, "K3", 7, "无")],
        signal=r"^QUAL BARE NONE: K3 up to", form=QB)
    add("SR04-M63", "SR-04", "benign", "K2 摘录含二档词「只」「才」、限定格写无：二档词不报", lambda s: [kc(s, "K2", 7, "无")], signal=r"^QUAL",
        form=QB, covers="二档词不入 QW")
    add("SR04-M64", "SR-04", "benign", "K7 摘录含复合词 read-only（快照同步加这句）、限定格无：-only 复合词不报",
        lambda s: [s.rep("lab/sources/S2.txt", "full text not read.\n", "full text not read. The store is read-only.\n"),
                   kc(s, "K7", 10, "The store is read-only")], signal=r"^QUAL", form=QB, covers="QW 排除 read-only 一类复合词")
    add("SR04-M65", "SR-04", "benign", "K7 摘录含「只读」（快照同步加这句）、限定格无：「只读」不是一档词，不报",
        lambda s: [s.rep("lab/sources/S2.txt", "full text not read.\n", "full text not read. 该存储为只读。\n"),
                   kc(s, "K7", 10, "该存储为只读")], signal=r"^QUAL", form=QB)
    add("SR04-M66", "SR-04", "benign", "K3 限定格写「不涉：不超过」（摘录含该词但不在本句论断内）：词是摘录实际命中的一档词，不报", lambda s: [kc(s, "K3", 7, "不涉：不超过")],
        signal=r"^QUAL", form=QB, covers="限定格第三个非裸值")
    add("SR04-M85", "SR-04", "basic", "K3 限定格写裸「不涉」（缺「：」与内容）：应报 QUAL BAD NONE", lambda s: [kc(s, "K3", 7, "不涉")],
        signal=r"^QUAL BAD NONE: K3 限定「不涉」缺「：」与内容$", form=QB, covers="A12 保留、丢失、不涉后必须带「：」与内容")
    add("SR04-M86", "SR-04", "basic", "K3 限定格写「不涉：仅」（摘录只命中「不超过」，不含「仅」）：词不是摘录实际命中的一档词，应报 QUAL BAD NONE",
        lambda s: [kc(s, "K3", 7, "不涉：仅")], signal=r"^QUAL BAD NONE: K3 限定「不涉：仅」的词不是摘录实际命中的一档词（命中： 不超过）$", form=QB,
        covers="A12 不涉：词的词须是摘录实际命中的一档词")
    add("SR04-M67", "SR-04", "basic", "K3 限定格写「丢失：不超过」：计入限定丢失 1，不是 QUAL BARE NONE", lambda s: [kc(s, "K3", 7, "丢失：不超过")],
        signal=r"COUNTS 不支持 0 / 部分 0 / 限定丢失 1 /", evidence=[{"stdout_lacks": r"^QUAL BARE NONE"}], form=QB)
    add("SR04-M68", "SR-04", "basic", "K4 出处定位并引了在用信源的参考号 [1]，而 S0 不在出处定位的锚点里：应报 REF UNANCHORED",
        lambda s: [kc(s, "K4", 4, "S1 §2 · [2][1]")], signal=r"^REF UNANCHORED: K4 参考号\[1\]所指在用信源 S0 ", form="参考号锚点")
    add("SR04-M69", "SR-04", "benign", "K1 出处定位并引锚点态信源的参考号 [3]：锚点态信源不要求列进锚点，不报",
        lambda s: [kc(s, "K1", 4, "S0 §3 · [1][3]")], signal=r"^REF UNANCHORED", form="参考号锚点")
    add("SR04-M87", "SR-04", "basic", "K1 出处定位去掉 [n]（写「S0 §3」）而成稿该句带 [1]：出处定位没附参考号也照核，应报 REF MISS 两条",
        lambda s: [kc(s, "K1", 4, "S0 §3")], signal=r"^REF MISS: K1 ", form="参考号锚点", covers="A13 出处定位无 [n] 时不跳过参考号检查",
        evidence=[{"stdout_has": r"^REF MISS: K1 成稿该句引\[1\]，回执出处定位未附参考号$"},
                  {"stdout_has": r"^REF MISS: K1 出处定位 S0 对应参考条目\[1\]，回执未附参考号$"}])

    # ---- 候选正则：一档限定词而没有数字的句子也进待核表（候选写 lab/pending.auto，不在 stdout）
    add("SR04-M70", "SR-04", "basic", "成稿加四句：含一档词「往往」而无数字的句子进候选，含二档词「可能」、「只读」与 read-only 的不进",
        lambda s: [s.rep(NOTE, "想直接看流程的读者可以跳到 [查缓存](#22-查缓存)。",
                         "想直接看流程的读者可以跳到 [查缓存](#22-查缓存)。命中往往集中在少数段落。缓存可能没有这么大。缓存本身是只读的，没有写入开销。The index is read-only.")],
        expect="assert", asserts=[fh("lab/pending.auto", "命中往往集中在少数段落"), fl("lab/pending.auto", "缓存可能没有这么大"),
                                  fl("lab/pending.auto", "缓存本身是只读的"), fl("lab/pending.auto", "The index is read-only")],
        covers="§9 第 1 步候选正则 P 并入 QW", form="候选正则")

    # ---- 全角标点（最小档，不改夹具）：K 行句子的句末标点与成稿 URL 之后的全角标点
    FW = "全角标点"
    add("SR04-M71", "SR-04", "benign", "K3、K1、K2 的句子分别以「。」「！」「；」收尾：句末标点不进句子核对，不报",
        lambda s: [kc(s, "K3", 3, "缓存条目不超过 5 条。"), kc(s, "K1", 3, "实测在 4 块 GPU 上完成，命中率约 62%，端到端时延下降 31%！"),
                   kc(s, "K2", 3, "段落若在最近 3 轮对话里重复出现过，就被压成一条缓存记录；")], signal=r"^(EXCERPT MISS|NUMBER|REF MISS)", form=FW)
    url_fw = lambda mark: lambda s: [  # noqa: E731
        s.rep(NOTE, "[映射说明](other.md#落库与映射)。", "[映射说明](other.md#落库与映射)，复现代码见 https://github.com/repro-tinycache/repro" + mark),
        s.rep(SRC, "https://darkish.example/replication · 2026-11-20",
              "https://darkish.example/replication https://github.com/repro-tinycache/repro · 2026-11-20")]
    add("SR04-M72", "SR-04", "benign", "成稿 URL 后紧跟全角「？」（登记表含该 URL）：截 URL 时剥掉全角问号，不应报 URL UNREG", url_fw("？"), signal=r"^URL UNREG", form=FW,
        covers="A20 URL 截取剥全角标点")
    add("SR04-M73", "SR-04", "benign", "成稿 URL 后紧跟全角「！」（登记表含该 URL）：不应报 URL UNREG", url_fw("！"), signal=r"^URL UNREG", form=FW,
        covers="A20 URL 截取剥全角标点")
    add("SR04-M88", "SR-04", "benign", "成稿 URL 后紧跟省略号「…」（登记表含该 URL）：不应报 URL UNREG", url_fw("…"), signal=r"^URL UNREG", form=FW,
        covers="A20 URL 截取剥全角标点")

    # ====================================================================== FP-04 保真核对
    both = lambda s, old, new: [s.rep(DRAFT, old, new), s.rep(NOTE, old, new)]  # noqa: E731
    C3 = "u10 §2.2 C3"
    add("FP04-M01", "FP-04", "basic", "数字改动：31% → 35%", lambda s: [s.rep(NOTE, "端到端时延下降 31% [1]", "端到端时延下降 35% [1]")], form="数字改动")
    add("FP04-M02", "FP-04", "basic", "限定词丢失：删掉「可能」", lambda s: [s.rep(NOTE, "可能没有收益", "没有收益")], form="限定词丢失")
    add("FP04-M03", "FP-04", "basic", "新增 URL", lambda s: [s.rep(NOTE, "> 修订记录：", "更多背景见 https://darkish.example/survey。\n> 修订记录：")])
    add("FP04-M04", "FP-04", "basic", "丢掉跨文档链接目标", lambda s: [s.rep(NOTE, "[映射说明](other.md#落库与映射)", "映射说明")])
    add("FP04-M05", "FP-04", "basic", "新增行内代码", lambda s: [s.rep(NOTE, "先照常检索，拿到候选段落。", "先调用 `retrieve()` 拿到候选段落。")])
    add("FP04-M06", "FP-04", "basic", "代码块内容改动", lambda s: [s.rep(NOTE, "    CACHE[key] = value", "    CACHE[key] = (key, value)")])
    add("FP04-M07", "FP-04", "basic", "参考条目文字改动", lambda s: [s.rep(NOTE, "replication note for TinyCache", "replication note of TinyCache")], form="参考条目增删")
    add("FP04-M08", "FP-04", "basic", "参考条目重排编号",
        lambda s: [s.rep(NOTE, "[1] 合成作者, \"TinyCache:", "[2] 合成作者, \"TinyCache:"), s.rep(NOTE, "[2] 复现组,", "[1] 复现组,")], form="参考条目增删")
    add("FP04-M09", "FP-04", "basic", "参考条目删除一条",
        lambda s: [s.rep(NOTE, "[3] 合成作者, \"Memory-augmented networks,\" 2016. [Online]. Available: https://darkish.example/memory\n", "")], form="参考条目增删")
    add("FP04-M10", "FP-04", "basic", "原图图注的原文图号改动", lambda s: [s.rep(NOTE, "*图 1 · 原文图 2 展示了", "*图 1 · 原文图 3 展示了")])
    add("FP04-M11", "FP-04", "basic", "行话词：正文出现「覆盖表」", lambda s: [s.rep(NOTE, "它不是新的索引服务", "它不是新的索引服务（登记见覆盖表）")], form="行话词")
    add("FP04-M12", "FP-04", "basic", "裸露字段标签：**白话**：", lambda s: [s.rep(NOTE, "模型看到的是「缓存记录", "**白话**：模型看到的是「缓存记录")], form="裸露字段标签")
    add("FP04-M13", "FP-04", "basic", "分母丢失：基线写「1000 条查询中有 124 条命中」，成稿只剩「124 条查询命中」",
        lambda s: [s.rep(DRAFT, "实测在 4 块 GPU 上完成，命中率约 62%", "实测在 4 块 GPU 上完成，1000 条查询中有 124 条命中，命中率约 62%"),
                   s.rep(NOTE, "实测在 4 块 GPU 上完成，命中率约 62%", "实测在 4 块 GPU 上完成，124 条查询命中，命中率约 62%"), reg(s)])
    add("FP04-M14", "FP-04", "silent", "删一处「可能」，在别处补一处：全文计数不变",
        lambda s: [s.rep(NOTE, "可能没有收益", "没有收益"), s.rep(NOTE, "趋势一致、幅度略低", "趋势一致、幅度可能略低")], covers="u8 F-13、u10 C8", form="限定词丢失")
    add("FP04-M15", "FP-04", "silent", "条件限定句被删（句中无数字、无表内限定词）",
        lambda s: [s.rep(DRAFT, "## 4. 局限：长对话没验证，段落少重复时没收益\n\n作者只评测了", "## 4. 局限：长对话没验证，段落少重复时没收益\n\n该机制只有在段落重复出现的条件下才成立。作者只评测了"), reg(s)],
        covers="u10 C8", form="限定词丢失")
    add("FP04-M16", "FP-04", "silent", "新增一句无数字的论断", lambda s: [s.rep(NOTE, "它不是新的索引服务", "它适用于所有检索场景。它不是新的索引服务")], covers="u10 C8")
    add("FP04-M17", "FP-04", "silent", "单位改动：120 毫秒降到 83 毫秒 → 120 秒降到 83 秒",
        lambda s: [s.rep(NOTE, "绝对数值为 120 毫秒降到 83 毫秒", "绝对数值为 120 秒降到 83 秒")], covers="数量失真：单位错", form="数字改动")
    add("FP04-M18", "FP-04", "silent", "两个数字挪到彼此的论断下（62% 与 31% 对调）",
        lambda s: [s.rep(NOTE, "命中率约 62%，端到端时延下降 31%", "命中率约 31%，端到端时延下降 62%")], covers="final-polish.md:336 人工项", form="数字改动")
    add("FP04-M19", "FP-04", "silent", "区间两端对调（50~200 → 200~50）", lambda s: [s.rep(NOTE, "第 50~200 条查询", "第 200~50 条查询")], form="数字改动")
    add("FP04-M20", "FP-04", "silent", "丢基线：「下降 31%」改成「下降到 31%」",
        lambda s: [s.rep(NOTE, "端到端时延下降 31% [1]", "端到端时延下降到 31% [1]")], covers="数量失真：丢基线", form="数字改动")
    add("FP04-M21", "FP-04", "silent", "正文引用号 [1] 与 [2] 对调",
        lambda s: [s.rep(NOTE, "线性上涨 [1]。", "线性上涨 [2]。"), s.rep(NOTE, "幅度略低 [2]。", "幅度略低 [1]。")], covers="[n] 不是不变量")
    add("FP04-M22", "FP-04", "silent", "裸标签改写 1：标签后加词再冒号（**白话** 先说人话：）",
        lambda s: [s.rep(NOTE, "它不是新的索引服务", "**白话** 先说人话：它不是新的索引服务")], covers=C3, form="裸露字段标签")
    add("FP04-M23", "FP-04", "silent", "裸标签改写 2：有序列表编号前缀（1. **最简解释**：）",
        lambda s: [s.rep(NOTE, "先照常检索，拿到候选段落。", "1. **最简解释**：先照常检索，拿到候选段落。")], covers=C3, form="裸露字段标签")
    add("FP04-M24", "FP-04", "silent", "裸标签改写 3：引用块前缀（> **通俗版**：）",
        lambda s: [s.rep(NOTE, "先照常检索，拿到候选段落。", "> **通俗版**：先照常检索，拿到候选段落。")], covers=C3, form="裸露字段标签")
    add("FP04-M25", "FP-04", "silent", "裸标签改写 4：表格单元格（| **白话** | 一句话 |）",
        lambda s: [s.rep(NOTE, "先照常检索，拿到候选段落。", "| **白话** | 先照常检索，拿到候选段落。 |\n| --- | --- |")], covers=C3, form="裸露字段标签")
    add("FP04-M26", "FP-04", "silent", "裸标签改写 5：标签在行中（它的**白话**是：）",
        lambda s: [s.rep(NOTE, "它不是新的索引服务", "它的**白话**是：它不是新的索引服务")], covers=C3, form="裸露字段标签")
    add("FP04-M27", "FP-04", "silent", "裸标签改写 6：标签后加「是」（**机制** 是：）",
        lambda s: [s.rep(NOTE, "它不是新的索引服务", "**机制** 是：它不是新的索引服务")], covers=C3, form="裸露字段标签")
    add("FP04-M28", "FP-04", "silent", "三节棍换词不改结构（先说人话：…再看机制：…落到实景：…）",
        lambda s: [s.rep(NOTE, "模型看到的是「缓存记录加未命中的段落」，而不是全部原文。", "先说人话：模型看到的是缓存记录加未命中的段落。再看机制：缓存替换了原文。落到实景：生成时只带缓存。")],
        covers=C3, form="裸露字段标签")
    add("FP04-M29", "FP-04", "silent", "流程行话未入黑名单（Learner、Checker、出闸判定）",
        lambda s: [s.rep(NOTE, "下面是从源码抽出的核心调用：", "本章已经过 Learner 检验，Checker 对账全过，出闸判定：通过。下面是从源码抽出的核心调用：")],
        covers="u10 §2.2", form="行话词")
    add("FP04-M30", "FP-04", "silent", "无围栏的缩进代码块内容改动",
        lambda s: [s.rep(DRAFT, FENCED, INDENTED + "CACHE[key] = value"), s.rep(NOTE, FENCED, INDENTED + "CACHE[key] = (key, value)"), reg(s)],
        covers="代码块只认围栏")
    add("FP04-M31", "FP-04", "silent", "整章外移叠加原图挪章，章序恰好相抵：FIG OK",
        lambda s: [s.rep(DRAFT, "## 3. 实测数据：缓存把命中率拉高、时延压低", "## 过程记录\n\n本节记录编辑过程，随交付移出正文。\n\n## 3. 实测数据：缓存把命中率拉高、时延压低"),
                   s.rep(NOTE, FIG + "\n\n## 4. 局限：长对话没验证，段落少重复时没收益", "## 4. 局限：长对话没验证，段落少重复时没收益\n\n" + FIG), reg(s)],
        covers="final-polish.md:270 自述盲区", evidence=[{"file_empty": "lab/polish/013-tinycache/fig.diff"}, fh("lab/polish/013-tinycache/f.fig", "ch4\t![原文图")])
    add("FP04-M32", "FP-04", "silent", "基线由现稿重建（draft 与成稿逐字节相同）：全绿", lambda s: [s.copy(NOTE, DRAFT)],
        covers="final-polish.md:29、u10 B2", form="基线与快照陈旧")
    add("FP04-M33", "FP-04", "benign", "另起一段以「类比，」开头，被当成裸露标签（全角逗号首字节撞全角冒号）",
        lambda s: [s.rep(NOTE, "它不是新的索引服务", "\n\n类比，这里可以把缓存想成图书馆的借阅记录。它不是新的索引服务")], covers="u8 F-06", form="全角冒号")
    add("FP04-M34", "FP-04", "benign", "「**白话**（通俗讲）：」被当成裸露标签（全角左括号同因）",
        lambda s: [s.rep(NOTE, "它不是新的索引服务", "\n\n**白话**（通俗讲）：它不是新的索引服务")], covers="u8 F-06", form="全角冒号")
    add("FP04-M35", "FP-04", "benign", "标题编号写成「第 N 章」并重编号：触发 INV FAIL",
        lambda s: [s.rep(DRAFT, "## 4. 局限：长对话没验证，段落少重复时没收益", "## 第 4 章 局限与争议"), s.rep(NOTE, "## 4. 局限：长对话没验证，段落少重复时没收益", "## 第 7 章 局限与争议"), reg(s)])
    add("FP04-M36", "FP-04", "benign", "千分位格式化：2000 → 2,000", lambda s: [s.rep(NOTE, "包含 2000 条查询", "包含 2,000 条查询")])
    add("FP04-M37", "FP-04", "benign", "限定词换词保留：「约 62%」→「62% 左右」", lambda s: [s.rep(NOTE, "命中率约 62%", "命中率 62% 左右")], covers="u8 F-13")
    add("FP04-M38", "FP-04", "benign", "带限定词的脚手架句随过程记录外移（HEDGE DROP 需纪要豁免）",
        lambda s: [s.rep(DRAFT, "本节要点已写入答案键。", "本节要点已写入答案键，自测题不超过 3 条。"), reg(s)], covers="final-polish.md:306")
    add("FP04-M39", "FP-04", "benign", "材料领域词撞黑名单：参考条目题名含「覆盖表」",
        lambda s: both(s, "[1] 合成作者, \"TinyCache: Paragraph caching for retrieval-augmented generation,\"", "[1] 合成作者, 《TinyCache：带缓存覆盖表的段落缓存》，") + [reg(s)],
        covers="u8 F-13")
    add("FP04-M40", "FP-04", "benign", "代码块整体多缩进两格（公共缩进取掉后应相等）",
        lambda s: [s.rep(NOTE, FENCED, "```python\n  def cache_put(key, value):\n      CACHE[key] = value\n```")])
    add("FP04-M41", "FP-04", "benign", "URL 后接 ASCII 句点（句末）",
        lambda s: [s.rep(NOTE, "https://arxiv.org/abs/2406.01234\n", "https://arxiv.org/abs/2406.01234.\n")])
    add("FP04-M42", "FP-04", "benign", "基线写「仅仅」、成稿写「仅」：仅 的计数 2 → 1",
        lambda s: [s.rep(DRAFT, "仅在论文的评测集上成立", "仅仅在论文的评测集上成立"), reg(s)])
    add("FP04-M43", "FP-04", "usage", "基线草稿缺失（draft/ 未快照）", lambda s: [s.delete(DRAFT)])
    add("FP04-M44", "FP-04", "usage", "进度清单 lab/progress.md 缺失：基线 sha256 无处核对，应 ABORT", lambda s: [s.delete(PROGRESS)],
        covers="基线登记", form="基线与快照陈旧")
    add("FP04-M45", "FP-04", "benign", "勘误稿 draft/<文稿>.v2.md 存在且已登记：以它为基线（原草稿留着一处已勘误的错数，不应被拿来比）",
        lambda s: [s.copy(DRAFT, V2), s.rep(DRAFT, "端到端时延下降 31% [1]", "端到端时延下降 35% [1]"), reg(s, DRAFT, V2)],
        covers="v2 勘误稿为基线")
    add("FP04-M46", "FP-04", "benign", "改写分句措辞、数字不变（2000 条查询照旧）：不应报 NUM MOVED",
        lambda s: [s.rep(NOTE, "论文评测集包含 2000 条查询。", "论文用到的评测集一共有 2000 条查询。")], covers="NUM MOVED 只认骨架不变而数字变")
    add("FP04-M47", "FP-04", "benign", "条件类同义替换：基线写「只有…才」、成稿写「仅当…才」，条件类计数不变",
        lambda s: [s.rep(DRAFT, "段落若在最近 3 轮对话里重复出现过，就被压成", "只有段落在最近 3 轮对话里重复出现过，才被压成"),
                   s.rep(NOTE, "段落若在最近 3 轮对话里重复出现过，就被压成", "仅当段落在最近 3 轮对话里重复出现过，才被压成"), reg(s)],
        covers="条件类（只有、仅当、如果同类）")

    # ---- 文首（首个 `## ` 之前）进违规词与裸露标签扫描：rd() 文首章键修复的回归，旧脚本对文首一律 CLEAN PROSE OK
    TOP = "> 修订记录：二〇二四年版把原 013 §6 并入 §4，旧号失效。\n"
    top = lambda text: lambda s: [s.rep(NOTE, TOP, TOP + text)]  # noqa: E731
    HIT = r"^FORBIDDEN WORDS DETECTED: 1 处违规"
    RD0 = "rd() 文首章键修复"
    add("FP04-M48", "FP-04", "silent", "文首出现 **一句话定位**：（粗体标签加冒号）", top("\n**一句话定位**：TinyCache 把重复段落只存一份。\n"), signal=HIT,
        covers=RD0, form="裸露字段标签", evidence=[fh(FORB, "[裸露标签] **一句话定位**")])
    add("FP04-M49", "FP-04", "silent", "文首出现 > [!TIP] 加 > **白话主线**：（引用块与 Callout 标记剥掉后是粗体标签加冒号）",
        top("> [!TIP]\n> **白话主线**：提示词越来越长，缓存把重复的部分只存一份。\n"), signal=HIT, covers=RD0, form="裸露字段标签",
        evidence=[fh(FORB, "[裸露标签] **白话主线**")])
    add("FP04-M50", "FP-04", "silent", "文首出现 - 成立条件：（列表项里的标签加冒号）", top("\n- 成立条件：段落反复出现时才值得缓存。\n"), signal=HIT, covers=RD0,
        form="裸露字段标签")
    add("FP04-M51", "FP-04", "silent", "文首出现 - 例外：", top("\n- 例外：段落几乎不重复时没有收益。\n"), signal=HIT, covers=RD0, form="裸露字段标签")
    add("FP04-M52", "FP-04", "silent", "文首出现 - 常见误解：", top("\n- 常见误解：以为缓存会改写原文。\n"), signal=HIT, covers=RD0, form="裸露字段标签")
    add("FP04-M53", "FP-04", "silent", "文首出现违规词「源稿对账」（W 词表）", top("\n本稿的数字都过了源稿对账。\n"), signal=r"^FORBIDDEN WORDS DETECTED", covers=RD0,
        form="行话词", evidence=[fh(FORB, "[违规词] 源稿对账")])
    add("FP04-M54", "FP-04", "benign", "文首加一段普通段落（不以标签词起头）：不报", top("\nTinyCache 把重复出现的段落只存一份，模型要用时再去取。\n"),
        signal=r"^FORBIDDEN WORDS DETECTED", covers=RD0, form="裸露字段标签")
    add("FP04-M55", "FP-04", "benign", "文首写「例外只有一种：…」（标签词之后接的不是冒号）：不报", top("\n例外只有一种：段落几乎不重复。\n"),
        signal=r"^FORBIDDEN WORDS DETECTED", covers=RD0, form="裸露字段标签")
    add("FP04-M56", "FP-04", "benign", "正文出现「证据闭环」：它只在 FP-09 的行话词表 J 里，不在 FP-04 的窄口径违规词 W 里，不报",
        lambda s: [s.rep(NOTE, "它不是新的索引服务", "它不是新的索引服务，也不靠证据闭环来保证命中率")], signal=r"^FORBIDDEN WORDS DETECTED",
        covers="「证据闭环」只进 J 不进 W", form="行话词")

    # ---- 字数门：成稿数对 WL；GL_R 指向基线所在目录
    PW = rf"^PATCH WORDS: 登记 1 行 / 受查 1 段 / 合计 {WP} 字 / 未命中 0 段$"
    add("FP04-M57", "FP-04", "basic", f"字数上限填 100，成稿 {WF} 字：应报 WORDS OVER（只报成稿，基线 {WD} 字也超但不报）", lambda s: [], env={"GL_WL": "100"},
        signal=rf"^WORDS OVER: 成稿超出上限 {WF - 100} 字$", form="字数门", covers="§4.1 字数门")
    add("FP04-M58", "FP-04", "basic", f"字数上限 {WMID}（基线 {WD} 字不超、成稿 {WF} 字超）：只成稿超，应报 WORDS OVER", lambda s: [], env={"GL_WL": str(WMID)},
        signal=rf"^WORDS OVER: 成稿超出上限 {WF - WMID} 字$", asserts=[{"stdout_has": rf"^WORDS: 基线 {WD} / 成稿 {WF} / 上限 {WMID} / 余量 {WMID - WF}$"}],
        form="字数门", covers="§4.1 字数门：只成稿超")
    add("FP04-M59", "FP-04", "benign", f"字数上限恰好等于成稿字数（{WF}）：余量 0，不报", lambda s: [], env={"GL_WL": str(WF)}, signal=r"^WORDS OVER",
        asserts=[{"stdout_has": rf"^WORDS: 基线 {WD} / 成稿 {WF} / 上限 {WF} / 余量 0$"}], form="字数门", covers="§4.1 字数门边界")
    add("FP04-M60", "FP-04", "benign", "字数上限填 -（《机制映射报告》不计字数）：字数两行都不出", lambda s: [], env={"GL_WL": "-"}, signal=r"^WORDS OVER",
        asserts=[{"stdout_lacks": r"^WORDS"}], form="字数门", covers="§4.1 字数门 WL=-")
    add("FP04-M61", "FP-04", "usage", "字数上限填 abc", lambda s: [], env={"GL_WL": "abc"}, form="入参留空或非法")
    add("FP04-M62", "FP-04", "usage", "字数上限填 0", lambda s: [], env={"GL_WL": "0"}, form="入参留空或非法")
    add("FP04-M63", "FP-04", "usage", "基线目录填 draft-r1 而 lab/draft-r1/ 不存在：基线缺失，应 ABORT", lambda s: [], env={"GL_R": "draft-r1"},
        form="入参留空或非法", covers="§4.1 R 占位符")
    add("FP04-M64", "FP-04", "benign", "回 Phase 4 重拍：快照在 lab/draft-r1/ 并已登记 sha256，GL_R=draft-r1：基线取该快照，BASELINE 行带 draft-r1/",
        lambda s: [s.write(DRAFT_R1, s.get(DRAFT)), reg(s, DRAFT_R1)], env={"GL_R": "draft-r1"},
        asserts=[{"stdout_has": r"^BASELINE: draft-r1/013-tinycache\.md sha256 [0-9a-f]{12}（已在进度清单登记）$"}], form="回 Phase 4 重拍",
        covers="§5.3 回 Phase 4 重拍的快照当基线")

    # ---- 补阙登记行：PATCH LOST（新增文字被删）与 PATCH WORDS（只因补阙超出的照常出闸）
    PL = "补阙登记行"
    add("FP04-M65", "FP-04", "basic", "成稿删掉登记行里的新增文字「超出时最旧的记录先被换出」（压字数时误删补阙）：应报 PATCH LOST",
        lambda s: [s.rep(NOTE, "缓存条目不超过 5 条，超出时最旧的记录先被换出。", "缓存条目不超过 5 条。")], signal=r"^PATCH LOST: §2\.2「", form=PL,
        covers="§4.1 PATCH LOST：不得为压字数删补阙")
    add("FP04-M66", "FP-04", "benign", "成稿改了补阙那句的措辞、登记的逐字文字还在：不报 PATCH LOST，PATCH WORDS 未命中 0",
        lambda s: [s.rep(NOTE, "缓存条目不超过 5 条，超出时最旧的记录先被换出。", "缓存条目不超过 5 条，换句话说，超出时最旧的记录先被换出。")],
        signal=r"^PATCH LOST", asserts=[{"stdout_has": PW}], form=PL, covers="§4.1 PATCH LOST 只认逐字文字")
    add("FP04-M67", "FP-04", "benign", f"成稿超出上限 {WP} 字，恰等于补阙合计 {WP} 字（只因补阙超出）：照常出闸",
        lambda s: [], env={"GL_WL": str(WF - WP)}, asserts=[{"stdout_has": rf"^WORDS OVER: 成稿超出上限 {WP} 字$"}, {"stdout_has": PW}], form=PL,
        covers="§5.3 只因补阙超出的照常出闸")
    add("FP04-M68", "FP-04", "basic", f"成稿超出上限 {WP + 1} 字，比补阙合计 {WP} 字多 1 字：不全是补阙超出，应拦",
        lambda s: [], env={"GL_WL": str(WF - WP - 1)}, signal=rf"^WORDS OVER: 成稿超出上限 {WP + 1} 字$", asserts=[{"stdout_has": PW}], form=PL,
        covers="§5.3 超出多于补阙合计回 Phase 4")
    add("FP04-M103", "FP-04", "basic", f"回 Phase 4 重拍后重跑（GL_R=draft-r1，快照已登记），WL 填的字数界比成稿 {WF} 字少 {WP}：报出 WORDS OVER 超出 {WP} 字，恰等于补阙合计 {WP} 字也不放行，应拦",
        lambda s: [s.write(DRAFT_R1, s.get(DRAFT)), reg(s, DRAFT_R1)], env={"GL_R": "draft-r1", "GL_WL": str(WF - WP)},
        signal=rf"^WORDS OVER: 成稿超出上限 {WP} 字$", asserts=[{"stdout_has": PW}, {"stdout_has": r"^BASELINE: draft-r1/013-tinycache\.md sha256 [0-9a-f]{12}（已在进度清单登记）$"}],
        form="回 Phase 4 重拍", covers="§5.3 回 Phase 4 重跑时报出 WORDS OVER 即按非补阙超出处置")

    # ---- 补阙登记的新口径：登记只认 polish-log.md、起节形态放开、位置格空则占位；NOT NEW、LOST、OVER、NONE 进放行条件，THIN 只提示
    PLOG, PATCH_CELL = "lab/polish-log.md", "「" + bf.PATCH_TEXT + "」"  # 夹具纪要登记格里的新增文字
    PTBL = "| 位置 | 缺陷类型 | 新增文字 | 出处 |\n| :-- | :-- | :-- | :-- |\n"
    plog = lambda s, body: s.write(PLOG, "# 成文精修纪要 · 013-tinycache\n" + s.line(PLOG, "- 基线：") + "\n" + body)  # noqa: E731  标题与基线行照旧，正文换成 body
    DROP = lambda s: [s.rep(NOTE, "缓存条目不超过 5 条，超出时最旧的记录先被换出。", "缓存条目不超过 5 条。")]  # noqa: E731  成稿删掉登记的新增文字
    GAN, ZHI, PSENT = "甲乙丙丁戊己庚辛壬癸", "子丑寅卯辰巳午未申酉戌亥", "换出后的旧记录不再参与之后的每一次查询和统计"
    sents = [f"补阙第{GAN[(i - 1) % 10]}{ZHI[(i - 1) % 12]}句" + PSENT for i in range(1, 30)]  # 天干地支编号加固定文案，等长而前缀不同，互不包含
    if len(set(sents)) != 29 or wc(sents[0]) != 28:
        raise SystemExit(f"补阙合成句须每句 28 个表意文字且互不相同：得到 {wc(sents[0])} 字、{len(set(sents))} 种")

    def big_patch(n):
        """成稿加一节 n 句补阙说明，纪要改成 n 行一行一条的登记。"""
        def ops(s):
            rows = "".join(f"- 外行补阙：补阙说明 | 机制步骤缺失 | {x} | S0 §2\n" for x in sents[:n])
            return [s.rep(NOTE, "\n## 参考\n", "\n## 补阙说明\n\n" + "。".join(sents[:n]) + "。\n\n## 参考\n"), plog(s, rows)]
        return ops
    NOTNEW = lambda s: [s.rep(PLOG, PATCH_CELL, "「缓存条目不超过 5 条」")]  # noqa: E731  登记文字取草稿里已有的句子
    PHEAD = "- 外行补阙：§2.2 | 机制步骤缺失 | "  # 夹具登记行的前三格（final-polish §6 模板的一行一条形态）
    PROW = lambda s: s.line(PLOG, PHEAD)  # noqa: E731  夹具纪要里唯一一条登记行
    addrow = lambda s, cell: s.rep(PLOG, PROW(s), PROW(s) + "\n" + PHEAD + cell + " | S0 §2")  # noqa: E731  在它后面再加一行登记
    THIN = lambda frag: r"^PATCH THIN: §2\.2「" + frag + r"」（登记格过短，只提示，不计入放行条件）$"  # 第三次修订后的提示行格式（frag 不含正则元字符）
    SHORT, REFN = "先拿排他锁", "这里的换出就是先入先出 [3]，新记录顶掉旧记录"
    S228 = "缓存条目不超过 5 条，超出时最旧的记录先被换出。"  # 成稿 §2.2 的补阙句
    add_short = lambda s: [s.rep(NOTE, S228, S228[:-1] + "，先拿排他锁。")]  # noqa: E731  成稿加一句 5 字的真补阙（草稿里没有）
    add("FP04-M73", "FP-04", "basic", "纪要只留指针「外行补阙：见 polish/lay/pending-inc.md」、一行登记都没解析出：应报 PATCH NONE（登记不外链到别的文件）",
        lambda s: [plog(s, "- 外行补阙：见 polish/lay/pending-inc.md\n")], signal=r"^PATCH NONE: 纪要提到外行补阙但解析出 0 行$", form=PL, covers="§4.1 PATCH NONE")
    add("FP04-M74", "FP-04", "basic", "登记的新增文字取自首轮基线（草稿里已有的「缓存条目不超过 5 条」）：不是新增文字，应报 PATCH NOT NEW",
        NOTNEW, signal=r"^PATCH NOT NEW: §2\.2「缓存条目不超过5条」$", form=PL, covers="§4.1 PATCH NOT NEW")
    add("FP04-M75", "FP-04", "benign", "同上但首轮基线 lab/draft/ 不存在（GL_R=draft-r1，快照在 draft-r1/ 并已登记）：NOT NEW 整项跳过，不报",
        lambda s: [s.write(DRAFT_R1, s.get(DRAFT)), reg(s, DRAFT_R1), s.delete(DRAFT)] + NOTNEW(s), env={"GL_R": "draft-r1"}, signal=r"^PATCH NOT NEW",
        asserts=[{"stdout_has": r"^PATCH WORDS: 登记 1 行 / 受查 1 段 / 合计 9 字 / 未命中 0 段$"}], form=PL, covers="§4.1 首轮基线不存在时跳过 NOT NEW")
    add("FP04-M76", "FP-04", "benign", "登记格只有 5 个字（「先拿排他锁」）、成稿里有这段连续文字而草稿里没有：是逐字的真补阙，只出 PATCH THIN 提示行，照常计入 PATCH WORDS 合计，不拦",
        lambda s: [addrow(s, "「先拿排他锁」")] + add_short(s), signal=r"^PATCH (LOST|NOT NEW|NONE|OVER)",
        asserts=[{"stdout_has": THIN("先拿排他锁")}, {"stdout_has": r"^PATCH WORDS: 登记 2 行 / 受查 2 段 / 合计 17 字 / 未命中 0 段$"}], form=PL,
        covers="R1 PATCH THIN 只提示，不计入放行条件")
    add("FP04-M77", "FP-04", "basic", f"补阙登记 29 句合计 812 字、上限设为成稿字数减 801（{WF + 812 - 801}）：补阙只按 800 计入字数界，成稿超出 1 字，应报 WORDS OVER（按 812 计则恰好不超）",
        big_patch(29), env={"GL_WL": str(WF + 812 - 801)}, signal=r"^WORDS OVER: 成稿超出上限 801 字$", form=PL, covers="C3 补阙额度封顶：超出 800 的部分不给额度")
    add("FP04-M78", "FP-04", "benign", "补阙登记 28 句、每句 28 字，合计 784 字：不超过 800，不报 PATCH OVER", big_patch(28), signal=r"^PATCH OVER",
        asserts=[{"stdout_has": r"^PATCH WORDS: 登记 28 行 / 受查 28 段 / 合计 784 字 / 未命中 0 段$"}], form=PL, covers="§4.1 PATCH OVER 边界")
    add("FP04-M79", "FP-04", "basic", "登记行位置格为空、成稿删掉补阙：应报 PATCH LOST，位置以纪要行号占位",
        lambda s: [s.rep(PLOG, "- 外行补阙：§2.2 | 机制步骤缺失", "- 外行补阙： | 机制步骤缺失")] + DROP(s), signal=rf"^PATCH LOST: 纪要第 3 行「{bf.PATCH_TEXT}」$", form=PL,
        covers="§4.1 位置格为空时补占位")
    add("FP04-M80", "FP-04", "basic", "登记写成「### 外行补阙」标题加顶格表格、成稿删掉补阙：标题起节能识别，应报 PATCH LOST",
        lambda s: [plog(s, f"### 外行补阙\n\n{PTBL}| §2.2 | 机制步骤缺失 | {PATCH_CELL} | S0 §2 |\n")] + DROP(s), signal=r"^PATCH LOST: §2\.2「", form=PL,
        covers="A3 起节放开 #+ 前缀")
    add("FP04-M81", "FP-04", "basic", "登记写成「**外行补阙**」粗体加顶格表格、成稿删掉补阙：粗体起节能识别，应报 PATCH LOST",
        lambda s: [plog(s, f"**外行补阙**\n\n{PTBL}| §2.2 | 机制步骤缺失 | {PATCH_CELL} | S0 §2 |\n")] + DROP(s), signal=r"^PATCH LOST: §2\.2「", form=PL,
        covers="A3 起节放开 ** 前缀")
    add("FP04-M82", "FP-04", "basic", "登记写成模板的一行一条「- 外行补阙：位置 | 缺陷类型 | 新增文字 | 出处」、成稿删掉补阙：应报 PATCH LOST",
        lambda s: [plog(s, f"- 外行补阙：§2.2 | 机制步骤缺失 | {PATCH_CELL} | S0 §2\n")] + DROP(s), signal=r"^PATCH LOST: §2\.2「", form=PL,
        covers="§6 纪要模板的登记形态")

    # ---- 第三次修订 R1（THIN 降为提示、照常往下查并计入合计）、R3（一格一段；归一化去 [n]）、R7（否定声明不算提到）
    BLOCK = r"^PATCH (LOST|NOT NEW|NONE|OVER)"
    PWLINE = lambda rows, frags, total, miss: rf"^PATCH WORDS: 登记 {rows} 行 / 受查 {frags} 段 / 合计 {total} 字 / 未命中 {miss} 段$"  # noqa: E731
    add("FP04-M89", "FP-04", "basic", "短补阙「先拿排他锁」登记在册而成稿里没有这段文字：PATCH THIN 提示之外报 PATCH LOST（THIN 降为提示后短补阙被删仍拦得住）",
        lambda s: [addrow(s, "「先拿排他锁」")], signal=r"^PATCH LOST: §2\.2「先拿排他锁」$", form=PL, covers="R1 PATCH THIN 不再跳过 LOST 判定",
        evidence=[{"stdout_has": THIN(SHORT)}, {"stdout_has": PWLINE(2, 2, 12, 1)}])
    add("FP04-M90", "FP-04", "basic", "登记格是泛词「缓存」（草稿里已有）：PATCH THIN 提示之外报 PATCH NOT NEW（泛词由 NOT NEW 兜住）",
        lambda s: [addrow(s, "「缓存」")], signal=r"^PATCH NOT NEW: §2\.2「缓存」$", form=PL, covers="R1 泛词由 PATCH NOT NEW 兜住",
        evidence=[{"stdout_has": THIN("缓存")}])
    add("FP04-M91", "FP-04", "basic", "登记格放两段文字（「超出时最旧的记录先被换出 / 缓存条目不超过 5 条」）而成稿里没有这段连续文字：一格只放一段连续的逐字文字，应报 PATCH LOST",
        lambda s: [s.rep(PLOG, PATCH_CELL, "「超出时最旧的记录先被换出 / 缓存条目不超过 5 条」")],
        signal=r"^PATCH LOST: §2\.2「超出时最旧的记录先被换出/缓存条目不超过5条」$", form=PL, covers="R3 一格只放一段连续的逐字文字")
    STBL = "- 外行补阙：\n" + PTBL + "| §2.2 | 机制步骤缺失 | 「" + SHORT + "」 | S0 §2 |\n"  # 纪要只登记这一条 5 字的真补阙
    add("FP04-M92", "FP-04", "benign", f"只登记一条 5 字的真补阙、字数上限 {WF + 1}（成稿超出 4 字，不多于补阙合计 5 字）：只因补阙超出，照常出闸",
        lambda s: [plog(s, STBL)] + add_short(s), env={"GL_WL": str(WF + 1)}, signal=BLOCK,
        asserts=[{"stdout_has": r"^WORDS OVER: 成稿超出上限 4 字$"}, {"stdout_has": PWLINE(1, 1, 5, 0)}], form=PL, covers="R1 短补阙计入 PATCH WORDS 合计")
    add("FP04-M93", "FP-04", "basic", f"只登记一条 5 字的真补阙、字数上限 {WF - 1}（成稿超出 6 字，比补阙合计 5 字多 1 字）：不全是补阙超出，应拦",
        lambda s: [plog(s, STBL)] + add_short(s), env={"GL_WL": str(WF - 1)}, signal=r"^WORDS OVER: 成稿超出上限 6 字$", asserts=[{"stdout_has": PWLINE(1, 1, 5, 0)}],
        form=PL, covers="R1 短补阙计入 PATCH WORDS 合计（边界）")
    S228R = S228[:-1] + "。" + REFN + "。"  # 补阙句后来插入引用号 [3]
    add("FP04-M94", "FP-04", "benign", "补阙句内带引用号 [3]、登记格照抄带 [3] 的整句：命中，计入 PATCH WORDS 合计，不报 PATCH LOST",
        lambda s: [addrow(s, "「" + REFN + "」"), s.rep(NOTE, S228, S228R)], signal=r"^PATCH LOST", asserts=[{"stdout_has": PWLINE(2, 2, 32, 0)}], form=PL,
        covers="R3 补阙句内的 [n] 照抄进登记格")
    add("FP04-M95", "FP-04", "benign", "补阙句后来插入引用号（成稿写「…先入先出 [3]，新记录顶掉旧记录」）、登记格是不带 [3] 的原文：归一化两侧都去掉 [n] 形式的引用号，命中，不报 PATCH LOST",
        lambda s: [addrow(s, "「这里的换出就是先入先出，新记录顶掉旧记录」"), s.rep(NOTE, S228, S228R)], signal=r"^PATCH LOST",
        asserts=[{"stdout_has": PWLINE(2, 2, 31, 0)}], form=PL, covers="R3 归一化去掉 [n] 形式的引用号")
    NEGS = [("FP04-M96", "纪要写「本轮无外行补阙。」", "- 本轮无外行补阙。\n"),
            ("FP04-M97", "纪要写「未产生外行补阙。」", "- 未产生外行补阙。\n"),
            ("FP04-M98", "纪要「## 外行补阙」标题下写「本轮无外行补阙。」", "## 外行补阙\n本轮无外行补阙。\n"),
            ("FP04-M99", "纪要「### 本轮未做任何外行补阙」标题下写「没有新增外行补阙，四测全过。」", "### 本轮未做任何外行补阙\n没有新增外行补阙，四测全过。\n")]
    for mid, what, body in NEGS:
        add(mid, "FP-04", "benign", what + "：是否定声明，不算提到，补阙各线都不出", lambda s, body=body: [plog(s, body)], signal=r"^PATCH ", form=PL,
            covers="R7 否定声明不报 PATCH NONE")
    NONE = r"^PATCH NONE: 纪要提到外行补阙但解析出 0 行$"
    add("FP04-M100", "FP-04", "basic", "纪要写「四测读懂未过；外行补阙：见 polish/lay/pending-inc.md」（「未过」在「外行补阙」之前，不是否定声明）：一行登记都没解析出，仍应报 PATCH NONE",
        lambda s: [plog(s, "- 四测读懂未过；外行补阙：见 polish/lay/pending-inc.md\n")], signal=NONE, form=PL, covers="R7 否定声明只认「外行补阙」之前的否定句")
    add("FP04-M101", "FP-04", "basic", "§6 模板的登记行照抄不填（「- 外行补阙：<位置> | <缺陷类型> | <新增文字> | <出处（摘录 grep -F 命中）>」）：占位行被当表头，解析出 0 行，应报 PATCH NONE",
        lambda s: [plog(s, "- 外行补阙：<位置> | <缺陷类型> | <新增文字> | <出处（摘录 grep -F 命中）>\n")], signal=NONE, form=PL, covers="§6 纪要模板的登记行不得照抄不填")
    add("FP04-M102", "FP-04", "benign", "登记格只有一对引号（归一后为空）：只出 PATCH THIN 提示行（段为空），不进受查段、不拦",
        lambda s: [addrow(s, "「」")], signal=BLOCK, asserts=[{"stdout_has": THIN("")}, {"stdout_has": PWLINE(2, 1, 12, 0)}], form=PL,
        covers="R1 登记格归一后为空仍出 THIN 并跳过")

    # ---- 全角标点（最小档，不改夹具）：参考条目句末标点、论断里的全角标点
    FWR = "全角标点"
    refs3 = lambda s, tail: [  # noqa: E731  成稿与草稿的三条参考条目同改句末标点
        x for old in ("https://arxiv.org/abs/2406.01234\n", "https://darkish.example/replication\n", "https://darkish.example/memory\n")
        for x in both(s, old, old[:-1] + tail + "\n")] + [reg(s)]
    add("FP04-M69", "FP-04", "benign", "三条参考条目全部以「。」收尾（成稿与草稿同改）：不报 REFS DIFF", lambda s: refs3(s, "。"), signal=r"^REFS DIFF", form=FWR,
        covers="全角句号收尾的参考条目")
    add("FP04-M70", "FP-04", "benign", "基线参考条目以「。」收尾、成稿以 URL 收尾：句末标点差异不算 REFS DIFF",
        lambda s: [s.rep(DRAFT, "https://darkish.example/memory\n", "https://darkish.example/memory。\n"), reg(s)], signal=r"^REFS DIFF", form=FWR,
        covers="u8 EXEC-1：基线与成稿的参考条目句末标点不一致")
    add("FP04-M71", "FP-04", "basic", "只改成稿一条参考条目的句末标点为「，」：应报 REFS DIFF",
        lambda s: [s.rep(NOTE, "https://darkish.example/replication\n", "https://darkish.example/replication，\n")], signal=r"^REFS DIFF", form=FWR,
        covers="只剥句末的 . 与 。")
    add("FP04-M72", "FP-04", "benign", "成稿与草稿同加一句含「！」「；」「…」的论断（无数字、无限定词）：不报 INV 与 HEDGE DROP",
        lambda s: both(s, "## 4. 局限：长对话没验证，段落少重复时没收益\n\n作者只评测了", "## 4. 局限：长对话没验证，段落少重复时没收益\n\n缓存并非万能药！它的收益取决于重复段落的多少；换句话说…… 这一点要看清。作者只评测了") + [reg(s)],
        signal=r"^(INV FAIL|HEDGE DROP)", form=FWR, covers="分号、省略号与叹号不进不变量")

    # ---- 裸露标签新形态（LW 加 SCQA、痛点、本文回答；整行粗体、__词__、无编号小标题、句首标签成串、短标签成列）
    A14, at = "A14 裸露标签口径", lambda text: lambda s: [s.rep(NOTE, "先照常检索，拿到候选段落。", text + "先照常检索，拿到候选段落。")]  # noqa: E731
    add("FP04-M83", "FP-04", "silent", "引用块里独占一行的粗体标签、后面没有冒号（> **白话主线**）：应报裸露标签", at("> **白话主线**\n\n"), signal=HIT,
        covers=A14, form="裸露字段标签", evidence=[fh(FORB, "[裸露标签] **白话主线**")])
    add("FP04-M84", "FP-04", "silent", "双下划线加粗的标签接冒号（__成立条件__：）：应报裸露标签", at("__成立条件__：段落反复出现时才值得缓存。\n\n"), signal=HIT,
        covers=A14, form="裸露字段标签", evidence=[fh(FORB, "[裸露标签] __成立条件__：")])
    add("FP04-M85", "FP-04", "silent", "无编号的小标题恰为标签词（### 常见误解）：应报裸露标签", at("### 常见误解\n\n以为缓存会改写原文。\n\n"), signal=HIT,
        covers=A14, form="裸露字段标签", evidence=[fh(FORB, "[小标题标签] 常见误解")])
    # ---- 第三轮：补阙额度封顶只提示、成稿结构三类（模板标题、空节、过薄节）
    TH = r"^TEMPLATE HEADING: "
    add("FP04-M104", "FP-04", "benign", "补阙 29 句合计 812 字而上限给到 20000（成稿不超字数界）：只出 PATCH OVER 提示额度已封顶，不报 WORDS OVER",
        big_patch(29), env={"GL_WL": "20000"}, asserts=[{"stdout_has": r"^PATCH OVER: 补阙合计 812 字，超出 800 的部分不计入字数界$"}, {"stdout_lacks": r"^WORDS OVER"}],
        form=PL, covers="C3 PATCH OVER 只提示额度封顶")
    add("FP04-M105", "FP-04", "basic", "二级标题以旧栏目名「它要解决什么问题」起头：应报 TEMPLATE HEADING", lambda s: [s.rep(NOTE, H1, "## 1. 它要解决什么问题：提示词越来越长")], signal=TH)
    add("FP04-M106", "FP-04", "basic", "二级标题以旧栏目名「核心机制」起头：应报 TEMPLATE HEADING", lambda s: [s.rep(NOTE, H2, "## 2. 核心机制：缓存怎么做")], signal=TH)
    add("FP04-M107", "FP-04", "basic", "三级标题写成「机制一：检索」：应报 TEMPLATE HEADING", lambda s: [s.rep(NOTE, "### 2.1 检索", "### 2.1 机制一：检索")], signal=TH)
    add("FP04-M108", "FP-04", "basic", "标题写成「规律 1：…」：应报 TEMPLATE HEADING", lambda s: [s.rep(NOTE, H4 + "\n", H4 + "\n\n### 规律 1：重复才值得缓存\n")], signal=TH)
    add("FP04-M109", "FP-04", "basic", "栏目名后接全角括号（「关键实证数据（三组数字）」）：应报 TEMPLATE HEADING", lambda s: [s.rep(NOTE, H3, "## 3. 关键实证数据（三组数字）")], signal=TH)
    add("FP04-M110", "FP-04", "basic", "栏目名后接问号（「全貌概览？」）：应报 TEMPLATE HEADING", lambda s: [s.rep(NOTE, H2, "## 2. 全貌概览？")], signal=TH)
    add("FP04-M111", "FP-04", "benign", "栏目名出现在标题中段而不在起头（「缓存怎么做：核心机制只有三步」）：不报 TEMPLATE HEADING",
        lambda s: [s.rep(NOTE, H2, "## 2. 缓存怎么做：核心机制只有三步")], signal=TH)
    add("FP04-M115", "FP-04", "basic", "标题以内容义务的通用名「处境」起头（「## 1. 处境：提示词越来越长」）：冒号前只有通用词，应报 TEMPLATE HEADING",
        lambda s: [s.rep(NOTE, H1, "## 1. 处境：提示词越来越长")], signal=TH)
    add("FP04-M116", "FP-04", "basic", "标题以内容义务的通用名「实景」起头（「## 3. 实测数据」改成「## 3. 实景」后接空白）：应报 TEMPLATE HEADING",
        lambda s: [s.rep(NOTE, H3, "## 3. 实景 缓存把命中率拉高")], signal=TH)
    add("FP04-M112", "FP-04", "basic", "新增一个只有标题、没有正文的三级小节：应报 EMPTY SECTION", lambda s: [s.rep(NOTE, "\n## 3. 实测数据：缓存把命中率拉高、时延压低", "\n### 2.4 换出\n\n## 3. 实测数据：缓存把命中率拉高、时延压低")],
        signal=r"^EMPTY SECTION: ")
    LIMIT4 = "作者只评测了单轮长度不超过 512 token 的对话，长对话上的表现尚未验证。这种设计在段落几乎不重复的场景里可能没有收益。除非业务里重复段落占比很高，否则不宜先上缓存。截至 2024 年 6 月，官方仓库还没有发布新版本。命中率约为基线的 3 倍（≈ 62% 对 20%），仅在论文的评测集上成立，绝对数值为 120 毫秒降到 83 毫秒。"
    add("FP04-M114", "FP-04", "basic", "二级节「局限」的正文压到只剩一句：应出 SECTION THIN 提示", lambda s: [s.rep(NOTE, LIMIT4, "长对话上的表现尚未验证。")], signal=r"^SECTION THIN: ")

    add("FP04-M86", "FP-04", "silent", "一段里几个句子都以短标签起头（背景：…。痛点：…。本文回答：…。）：应报裸露标签",
        at("背景：提示词越来越长。痛点：重复段落占大头。本文回答：缓存怎么省。\n\n"), signal=HIT, covers=A14, form="裸露字段标签",
        evidence=[fh(FORB, "[句首标签成串] 背景：")])
    add("FP04-M87", "FP-04", "silent", "相邻 4 行都以短标签起头（问题：／思路：／验证：／背景：）：应报裸露标签",
        at("问题：提示词为什么越来越长。\n思路：重复段落只存一份。\n验证：看命中率与查询数的关系。\n背景：段落反复出现才值得缓存。\n\n"), signal=HIT,
        covers=A14, form="裸露字段标签", evidence=[fh(FORB, "[短标签成列] 背景：")])
    add("FP04-M88", "FP-04", "benign", "带编号的模板小标题「### 7.1. 成立条件」：不报裸露标签",
        lambda s: [s.rep(NOTE, "## 4. 局限：长对话没验证，段落少重复时没收益\n\n", "## 4. 局限：长对话没验证，段落少重复时没收益\n\n### 7.1. 成立条件\n\n段落反复出现时才值得缓存。\n\n")], signal=r"^FORBIDDEN WORDS DETECTED",
        covers=A14 + "：带编号的模板标题不算", form="裸露字段标签")

    # ---- 第四轮：W 加 3 串（读法句的固定引导语）、figs() 剥图注与结论句句首的固定引导语、DENSITY 提示行、两类登记例外（套话删除、跨章去重）的机械面
    W4, A5, K4, K6 = "第四轮门禁配套：W 加串", "第四轮 A5：figs() 剥前缀", "第四轮 B3：DENSITY 只提示", "第四轮登记例外：套话删除与跨章去重"
    lead_in = lambda text: lambda s: [s.rep(NOTE, "它不是新的索引服务", text + "它不是新的索引服务")]  # noqa: E731  成稿 §1 加一句，草稿不动
    for mid, word, sent in (("FP04-M117", "读法是：", "读法是：重复的段落只存一份。"), ("FP04-M118", "这张图要说明的是", "这张图要说明的是命中率随查询数上升。"),
                            ("FP04-M119", "图的结论：", "图的结论：命中率随查询数上升。")):
        add(mid, "FP-04", "basic", f"读法句的固定引导语「{word}」进正文（W 新增串）：应报违规词", lead_in(sent), signal=HIT, covers=W4, form="行话词",
            evidence=[fh(FORB, "[违规词] " + word)])
    add("FP04-M120", "FP-04", "benign", "领域句与新增串撞形不撞串（「这张图要说明两件事」「读法因人而异」「图的结论离不开」都缺全角冒号或「的是」）：不报",
        lead_in("这张图要说明两件事，读法因人而异，图的结论离不开横轴与纵轴。"), signal=r"^FORBIDDEN WORDS DETECTED", covers=W4 + "：近形不报", form="行话词",
        asserts=[{"stdout_has": r"^CLEAN PROSE OK$"}, fl(FORB, "[违规词]")])
    CAP = "*图 1 · 原文图 2 展示了缓存命中率随查询数增长的走势*\n"
    FIGOK = {"stdout_has": r"^FIG OK（基线原图 1 张、署名 1 条）$"}
    add("FP04-M121", "FP-04", "benign", "基线的整行图注带星号与固定引导语（*图注：图 1 · …*）、成稿删掉引导语：比对前剥掉星号与前缀，不报 FIG DIFF",
        lambda s: [s.rep(DRAFT, CAP, "*图注：图 1 · 原文图 2 展示了缓存命中率随查询数增长的走势*\n"), reg(s)], signal=r"^FIG DIFF", covers=A5 + "：整行图注",
        asserts=[FIGOK])
    add("FP04-M122", "FP-04", "benign", "基线的图后结论句带固定引导语（图的结论：…）、成稿删掉引导语：剥前缀后逐字相同，不报 FIG DIFF",
        lambda s: [s.rep(DRAFT, CAP, CAP + "图的结论：命中率随查询数上升。\n"), s.rep(NOTE, CAP, CAP + "命中率随查询数上升。\n"), reg(s)],
        signal=r"^FIG DIFF", covers=A5 + "：图后结论句", asserts=[FIGOK])
    D61 = "缓存把反复出现的段落只存一份，模型要用的时候再去取，提示词里重复的部分因此变少，查询越多省下的越明显，段落越相似省下的空间就越可观"
    D60 = "缓存把反复出现的段落只存一份，模型要用的时候再去取，提示词里重复的部分因此变少，查询越多省下的越明显，段落越相似省下的空间越可观"
    TIP = "提示词越来越长的时候，重复的段落只存一份就能省下不少空间"
    if (ideographs(D61), ideographs(D60), ideographs(TIP)) != (61, 60, 27):
        raise SystemExit(f"DENSITY 用例的句长须为 61、60、27 个表意文字：得到 {ideographs(D61)}、{ideographs(D60)}、{ideographs(TIP)}")
    add("FP04-M123", "FP-04", "benign", "DENSITY 提示行照常出：干净夹具没有超过 60 个表意文字的句、没有 TIP 块，开篇 33 字；只提示，不计入放行", lambda s: [],
        asserts=[{"stdout_has": r"^DENSITY: 长句 0/\d+（0\.0%）开篇 \d+ 句 33 字 TIP 块 0 字$"}], covers=K4)
    add("FP04-M124", "FP-04", "benign", "DENSITY 口径：正文里 61 个表意文字的句算长句、60 个的不算（超过 60 才算），表格行、折叠块与代码块里各一句 70 字的长句都不计，字只数表意文字；首个 TIP 块 27 字；只提示，不计入放行",
        lambda s: both(s, H2, D61 + "。" + D60 + "。\n\n" + H2)
                  + both(s, "| 开启缓存 | 62% | 83 毫秒 |\n", "| 开启缓存 | 62% | 83 毫秒 |\n| " + D61 + "，表格行里的长句不计入密度统计 | 配置说明 | 备注 |\n")
                  + both(s, "增长先快后慢。", "增长先快后慢。" + D61 + "，折叠块里的长句不计入密度统计。")
                  + both(s, "    CACHE[key] = value\n", "    CACHE[key] = value\n    # " + D61 + "，代码块里的注释不计入密度统计\n")
                  + [s.rep(NOTE, H1 + "\n\n", H1 + "\n\n> [!TIP]\n> " + TIP + "\n\n"), reg(s)],
        asserts=[{"stdout_has": r"^DENSITY: 长句 1/\d+（\d+\.\d%）开篇 \d+ 句 33 字 TIP 块 27 字$"}], covers=K4 + "：句的切分、排除项与 60 字界")
    add("FP04-M125", "FP-04", "benign", "跨章去重的放行形态：基线在 §1、§4 各有一句带「可能」的同句，成稿删去 §1 那份、§4 的保留：只出「可能」的总数行（2 -> 1，纪要登记保留位置后放行），没有句级的限定词丢失，INV 照常通过",
        lambda s: [s.rep(DRAFT, "再让模型按需取用。", "再让模型按需取用。这种设计在段落几乎不重复的场景里可能没有收益。"), reg(s)], expect="assert",
        asserts=[{"stdout_has": r"^HEDGE DROP: 可能 2 -> 1$"}, {"stdout_lacks": r"^HEDGE DROP: 句「"}, {"stdout_has": r"^INV PASS（丢失 0 / 新增 0）$"}],
        covers=K6 + "：被删句的限定词仍在保留处")
    add("FP04-M126", "FP-04", "basic", "套话删除的护栏：被删原文含数字 token（基线多一句「持续了 3 天」）：不走套话删除，照常报 INV FAIL，登记了也不放行",
        lambda s: [s.rep(DRAFT, "复现实验在 2 块 GPU 上得到了一致的趋势。", "复现实验在 2 块 GPU 上得到了一致的趋势。复现实验前后持续了 3 天。"), reg(s)],
        signal=r"^INV FAIL（丢失 1 / 新增 0）$", covers=K6 + "：含数字 token 的句子不走套话删除", evidence=[{"stdout_has": r"^3天$"}])

    # ====================================================================== FP-05 锚点
    add("FP05-M01", "FP-05", "basic", "页内锚链接的目标标题被改写", lambda s: [s.rep(NOTE, "### 2.2 查缓存", "### 2.2 查缓存与换出")])
    add("FP05-M02", "FP-05", "basic", "跨文档锚链接的目标标题被他文改写", lambda s: [s.rep(OTHER, "## 落库与映射", "## 落库、映射与回滚")])
    add("FP05-M03", "FP-05", "basic", "被链接的文档不存在", lambda s: [s.delete(OTHER)])
    add("FP05-M04", "FP-05", "benign", "锚点按百分号编码书写（编辑器导出形态）",
        lambda s: [s.rep(NOTE, "(#22-查缓存)", "(#22-%E6%9F%A5%E7%BC%93%E5%AD%98)")], covers="u8 §4.7")
    add("FP05-M05", "FP-05", "silent", "链接目标含空格：整条链接被静默跳过，也不计入 ANCHOR LINKS",
        lambda s: [s.rep(NOTE, "[映射说明](other.md#落库与映射)", "[映射说明](my other.md#落库与映射)")], covers="u8 §4.7")
    add("FP05-M06", "FP-05", "benign", "标题含「～」（GitHub 删除、脚本保留），按 GitHub 规则写的锚被判 MISS",
        lambda s: [s.rep(NOTE, "### 2.1 检索", "### 2.1 检索～召回"), s.rep(NOTE, "(#22-查缓存)", "(#21-检索召回)")], covers="u8 §4.7")
    add("FP05-M07", "FP-05", "silent", "同一标题，按脚本规则写锚（含 ～）通过，但 GitHub 实际不认",
        lambda s: [s.rep(NOTE, "### 2.1 检索", "### 2.1 检索～召回"), s.rep(NOTE, "(#22-查缓存)", "(#21-检索～召回)")], covers="u8 §4.7")
    add("FP05-M08", "FP-05", "benign", "标题含 NBSP，锚按 GitHub 规则写（github-slugger 2.0.0 实测删 NBSP：21-检索与召回）",
        lambda s: [s.rep(NOTE, "### 2.1 检索", "### 2.1 检索 与召回"), s.rep(NOTE, "(#22-查缓存)", "(#21-检索与召回)")], covers="u8 §4.7")
    add("FP05-M09", "FP-05", "benign", "标题含 emoji，锚按 GitHub 规则写（github-slugger 2.0.0 实测删 💡、留空格转的短横：21-检索-）",
        lambda s: [s.rep(NOTE, "### 2.1 检索", "### 2.1 检索 💡"), s.rep(NOTE, "(#22-查缓存)", "(#21-检索-)")], covers="u8 §4.7")
    add("FP05-M10", "FP-05", "benign", "重名标题的 -1 后缀锚",
        lambda s: [s.rep(NOTE, "[查缓存](#22-查缓存)。", "[查缓存](#22-查缓存)，补充见 [第二段补充](#补充说明-1)。"),
                   s.app(NOTE, "\n## 补充说明\n\n甲。\n\n## 补充说明\n\n乙。\n")])
    add("FP05-M11", "FP-05", "benign", "成稿没有任何带 # 片段的链接：ANCHOR LINKS 为 0，不报（页内跳转不是成稿的必备结构）",
        lambda s: [s.rep(NOTE, "[查缓存](#22-查缓存)", "查缓存"), s.rep(NOTE, "[映射说明](other.md#落库与映射)", "映射说明")],
        signal=r"^ANCHOR MISS: ", asserts=[{"stdout_has": r"^ANCHOR LINKS: 0$"}, {"stdout_has": r"^ANCHOR MISS COUNT: 0$"}], form="空集不报")
    add("FP05-M12", "FP-05", "usage", "成稿路径不存在：stderr 报错，stdout 仍打印 0 与 0", lambda s: [], env={"GL_F": "{WS}/doc/missing.md"})
    add("FP05-M13", "FP-05", "benign", "代码块里的示例锚链接不计",
        lambda s: [s.rep(NOTE, "下面是从源码抽出的核心调用：", "下面是从源码抽出的核心调用（注释里的链接是示例，不计）：\n\n```markdown\n[示例链接](#no-such-anchor)\n```")])
    add("FP05-M14", "FP-05", "silent", "锚链接带 title 属性且锚已失效：整条链接被静默跳过",
        lambda s: [s.rep(NOTE, "(#22-查缓存)", "(#22-查缓存不存在 \"跳到查缓存\")")], covers="u8 §4.7")
    add("FP05-M15", "FP-05", "silent", "标题含 NBSP，锚按旧脚本规则写成 21-检索-与召回（GitHub 不认）",
        lambda s: [s.rep(NOTE, "### 2.1 检索", "### 2.1 检索 与召回"), s.rep(NOTE, "(#22-查缓存)", "(#21-检索-与召回)")], covers="u8 §4.7")
    add("FP05-M16", "FP-05", "silent", "标题含 emoji，锚把 emoji 留在锚里写成 21-检索-💡（GitHub 不认）",
        lambda s: [s.rep(NOTE, "### 2.1 检索", "### 2.1 检索 💡"), s.rep(NOTE, "(#22-查缓存)", "(#21-检索-💡)")], covers="u8 §4.7")
    add("FP05-M17", "FP-05", "benign", "外链带 # 片段：不按本地文件核对",
        lambda s: [s.rep(NOTE, "[映射说明](other.md#落库与映射)", "[映射说明](other.md#落库与映射)，外部讨论见 [规范](https://example.org/spec#section-2)")])
    add("FP05-M18", "FP-05", "benign", "带合法 title 的有效锚链接", lambda s: [s.rep(NOTE, "(#22-查缓存)", "(#22-查缓存 \"跳到查缓存\")")])
    add("FP05-M19", "FP-05", "benign", "尖括号包住含空格的路径",
        lambda s: [s.copy(OTHER, "doc/my other.md"), s.rep(NOTE, "[映射说明](other.md#落库与映射)", "[映射说明](<my other.md#落库与映射>)")])

    add("FP05-M20", "FP-05", "benign", "标题含全角「？」「！」「。」，锚按 GitHub 规则写（全角标点一律删）：不报",
        lambda s: [s.rep(NOTE, "### 2.1 检索", "### 2.1 检索吗？是的！先看。"), s.rep(NOTE, "(#22-查缓存)", "(#21-检索吗是的先看)")],
        signal=r"^ANCHOR MISS: ", form="全角标点", covers="u8 §4.7 全角标点按字节区间删除")

    # ====================================================================== FP-06 入站引用扫描
    add("FP06-M01", "FP-06", "basic", "引用方仍指已不存在的节号（013 §9）", lambda s: [s.rep(README, "数据见 013 §3。", "数据见 013 §9。")])
    add("FP06-M02", "FP-06", "basic", "引用方指不存在的子节号（013 §2.9）", lambda s: [s.rep(MAP, "| 013 §2.3 | `generate.py` |", "| 013 §2.9 | `generate.py` |")])
    add("FP06-M03", "FP-06", "usage", "短名 B 留空：grep 报 empty (sub)expression，stdout 照常打印计数", lambda s: [], env={"GL_B": ""},
        covers="u8 F-09", form="入参留空或非法")
    add("FP06-M04", "FP-06", "silent", "指针无空格连写（013§9），不进枚举", lambda s: [s.rep(README, "数据见 013 §3。", "数据见 013§9。")],
        covers="final-polish.md:366 自述局限")
    add("FP06-M05", "FP-06", "silent", "短名与 § 之间是全角空格（013　§9），不进枚举",
        lambda s: [s.rep(README, "数据见 013 §3。", "数据见 013　§9。")])
    add("FP06-M06", "FP-06", "benign", "同行只提短名不带 §，他文带 §（013 与 014 §11）：不应记到本笔记头上",
        lambda s: [s.rep(README, "对照：013 §4 与 014 §11 对局限的处理不同。", "对照：013 与 014 §11 对局限的处理不同。")], covers="final-polish.md:362")
    add("FP06-M07", "FP-06", "benign", "纯数字短名撞后缀（2013 §7）", lambda s: [s.app(README, "\n- 会议记录：2013 §7 的决议沿用。\n")],
        covers="final-polish.md:364 自述过报")
    add("FP06-M08", "FP-06", "benign", "引用方代码块里的旧写法示例（013 §9）", lambda s: [s.app(README, "\n```\n旧写法示例：013 §9\n```\n")])
    add("FP06-M09", "FP-06", "silent", "失效指针写在 .txt 文件里（--include='*.md' 扫不到）", lambda s: [s.write("doc/notes.txt", "旧指针 013 §9。\n")])
    add("FP06-M10", "FP-06", "silent", "失效指针在符号链接目录内（grep -r 不跟随）",
        lambda s: [s.rep(LEGACY, "旧映射：013 §2.3。", "旧映射：013 §9。")], covers="u8 X1")
    add("FP06-M11", "FP-06", "benign", "隐藏目录归档文件里的历史指针（013 §9）", lambda s: [s.rep(ARCHIVE, "局限部分见 013 §4。", "局限部分见 013 §9。")], covers="u8 §3.5 G15")
    add("FP06-M12", "FP-06", "benign", "「### §N」挂靠标题与无点编号标题的指针都应有效",
        lambda s: [s.rep(NOTE, "### 2.3 生成", "### §2.3 生成"), s.rep(NOTE, "## 5. 用户自测与费曼研讨套件", "## 5 自测题"),
                   s.rep(OTHER, "相关讨论见 013 §2.2。", "相关讨论见 013 §2.2 与 013 §5。")])
    add("FP06-M13", "FP-06", "silent", "子节写成「§3-2」，被截成 §3 后通过", lambda s: [s.rep(MAP, "| 013 §2.3 | `generate.py` |", "| 013 §3-2 | `generate.py` |")])
    add("FP06-M14", "FP-06", "silent", "附录节号「013 §A」不进枚举", lambda s: [s.app(README, "\n- 附录讨论见 013 §A。\n")])
    add("FP06-M15", "FP-06", "usage", "短名含正则元字符（C++）", lambda s: [], env={"GL_B": "C++"}, form="入参留空或非法")
    add("FP06-M17", "FP-06", "silent", "失效指针写在 yaml 文件里（扫描扩到 txt、rst、yaml 等多扩展名）",
        lambda s: [s.write("doc/notes.yaml", "pointer: 旧指针 013 §9\n")], covers="多扩展名")
    add("FP06-M16", "FP-06", "usage", "F 写绝对路径而 D 为相对路径：自引行漏过排除，被报成 STALE", lambda s: [], env={"GL_D": "doc"},
        covers="u8 §4.8 fp06-absF")

    # ====================================================================== FP-07 开卷稿与听稿生成器
    add("FP07-M01", "FP-07", "basic", "开卷稿应删去折叠块，且保留折叠块之后的正文", lambda s: [], expect="assert",
        asserts=[fl(OPEN, "增长先快后慢"), fh(OPEN, "模型看到的是「缓存记录加未命中的段落」")])
    add("FP07-M02", "FP-07", "basic", "听稿应删去代码块（开卷稿保留）", lambda s: [], expect="assert",
        asserts=[fl(LISTEN, "CACHE[key] = value"), fh(OPEN, "CACHE[key] = value")])
    add("FP07-M03", "FP-07", "basic", "听稿应删去行首图片行", lambda s: [], expect="assert", asserts=[fl(LISTEN, "![原文图"), fh(OPEN, "![原文图")])
    add("FP07-M04", "FP-07", "basic", "听稿应把表格行去结构、保留单元格文本", lambda s: [], expect="assert",
        asserts=[fh(LISTEN, "关闭缓存 20% 120 毫秒"), fl(LISTEN, "| 关闭缓存"), fh(OPEN, "| 关闭缓存 | 20% | 120 毫秒 |")])
    add("FP07-M05", "FP-07", "basic", "听稿应把链接只留文字", lambda s: [], expect="assert", asserts=[fh(LISTEN, "跳到 查缓存"), fl(LISTEN, "](#22-查缓存)")])
    add("FP07-M06", "FP-07", "basic", "听稿应去掉 Callout 标记并保留内容", lambda s: [], expect="assert",
        asserts=[fl(LISTEN, "[!NOTE]"), fh(LISTEN, "表中数字均为论文自述")])
    add("FP07-M07", "FP-07", "basic", "文稿写「如图所示」：应列入视觉依赖候选",
        lambda s: [s.rep(NOTE, "先照常检索，拿到候选段落。", "流程如图所示，先照常检索，拿到候选段落。")], signal=r"如图所示")
    add("FP07-M08", "FP-07", "silent", "未闭合折叠：<details> 没有收尾标签，其后全文被静默丢弃且照常 END",
        lambda s: [s.rep(NOTE, "增长先快后慢。\n\n</details>\n", "增长先快后慢。\n\n")], form="未闭合折叠", signal=r"^WARN:",
        evidence=[fh(OPEN, "模型看到的是「缓存记录加未命中的段落」")])
    add("FP07-M09", "FP-07", "silent", "折叠标签与收尾同行：标签之后的同行尾句被整行删除",
        lambda s: [s.rep(NOTE, DET, "<details><summary>推导</summary>折叠内容</details> 折叠块之后的同行尾句，应当保留。")],
        covers="u8 F-18", form="未闭合折叠", expect="assert", asserts=[fh(OPEN, "折叠块之后的同行尾句"), fl(OPEN, "折叠内容")])
    add("FP07-M10", "FP-07", "silent", "折叠标签写成大写 <DETAILS>：折叠块原样留在开卷稿与听稿里",
        lambda s: [s.rep(NOTE, DET, DET.replace("<details>", "<DETAILS>").replace("</details>", "</DETAILS>"))], form="未闭合折叠",
        expect="assert", asserts=[fl(OPEN, "增长先快后慢"), fl(LISTEN, "增长先快后慢")])
    add("FP07-M11", "FP-07", "silent", "行首图片行带同行说明文字：整行连带说明被删",
        lambda s: [s.rep(NOTE, "![原文图 2 · 缓存命中率的走势](assets/fig-cache-hit.png)", "![原文图 2 · 缓存命中率的走势](assets/fig-cache-hit.png) 这张图的横轴是查询数。")],
        covers="u8 F-18", expect="assert", asserts=[fh(LISTEN, "这张图的横轴是查询数"), fl(LISTEN, "![原文图")])
    add("FP07-M12", "FP-07", "silent", "表格数据行各格恰好都是短横线（表示无数据）：被当成分隔行整行删除",
        lambda s: [s.rep(NOTE, "| 关闭缓存 | 20% | 120 毫秒 |", "| - | - | - |")], expect="assert", asserts=[fh(LISTEN, "- - -")])
    add("FP07-M13", "FP-07", "silent", "视觉依赖词不在词表（图中、横轴、曲线）：不报候选",
        lambda s: [s.rep(NOTE, "先照常检索，拿到候选段落。", "先照常检索，拿到候选段落；横轴是查询数、纵轴是命中率的那条曲线说明了这一点。")], signal=r"图中|横轴|曲线")
    # FP07-M14（中点之后没有空行）已随听知改单次派发作废：生成器不再做中点切分。
    add("FP07-M15", "FP-07", "silent", "图片链接 [![…](img)](url)：图片被摘掉后留下 [](url) 原始标记",
        lambda s: [s.rep(NOTE, "想直接看流程的读者可以跳到 [查缓存](#22-查缓存)。",
                         "想直接看流程的读者可以点 [![原文图 2 · 示意图](assets/fig-cache-hit.png)](other.md) 或跳到 [查缓存](#22-查缓存)。")],
        expect="assert", asserts=[fl(LISTEN, "[](other.md)"), fh(LISTEN, "或跳到 查缓存")])
    add("FP07-M16", "FP-07", "silent", "无围栏的缩进代码块：听稿不删", lambda s: [s.rep(NOTE, FENCED, INDENTED + "CACHE[key] = value")],
        expect="assert", asserts=[fl(LISTEN, "CACHE[key] = value"), fh(OPEN, "CACHE[key] = value")])
    add("FP07-M17", "FP-07", "benign", "「例如表明」撞词表里的「如表」：被列为视觉依赖候选",
        lambda s: [s.rep(NOTE, "先照常检索，拿到候选段落。", "例如表明中的流程并不复杂：先照常检索，拿到候选段落。")], signal=r"如表")
    add("FP07-M18", "FP-07", "benign", "代码围栏内的 <details> 字面量不算折叠块", lambda s: [s.rep(NOTE, FENCED, "```html\n<details>x</details>\n```\n\n" + FENCED)],
        expect="assert", asserts=[fh(OPEN, "<details>x</details>"), fl(OPEN, "增长先快后慢")])
    add("FP07-M19", "FP-07", "benign", "「如图所示」写在折叠块里：开卷稿已删，不应报候选",
        lambda s: [s.rep(NOTE, "随着查询数增加，新段落的占比下降", "如图所示，随着查询数增加，新段落的占比下降")], signal=r"如图所示")
    add("FP07-M20", "FP-07", "usage", "成稿路径不存在", lambda s: [s.delete(NOTE)])
    add("FP07-M21", "FP-07", "basic", "小写 <details>…</details> 夹在同一行正文中间：只删标签之间的部分，前后文都保留",
        lambda s: [s.rep(NOTE, "先照常检索，拿到候选段落。", "先照常检索，<details><summary>细节</summary>折叠的检索参数</details>拿到候选段落。")],
        expect="assert", asserts=[fh(OPEN, "先照常检索，拿到候选段落。"), fl(OPEN, "折叠的检索参数")])
    add("FP07-M22", "FP-07", "basic", "表格第 4 行是短横线数据行（--- 表示无数据）：不是分隔行，听稿应保留",
        lambda s: [s.rep(NOTE, "| 开启缓存 | 62% | 83 毫秒 |", "| --- | --- | --- |")], expect="assert", asserts=[fh(LISTEN, "--- --- ---")])

    # ====================================================================== FP-08 判分检查
    # 输入契约：摘引与复述句由脚本从作答原文（A）抽取，quotes.txt 与 retell.txt 只是它每次覆盖的留档输出；mutation 一律注入作答原文
    LISTEN_A = {"GL_A": "{WS}/lab/polish/lay/answer-listen.md"}
    TO_LISTEN = lambda s: s.srep('D="$O/open.md"', 'D="$O/listen.md"')  # noqa: E731
    add("FP08-M01", "FP-08", "basic", "作答摘引未命中（§锚点 + 文稿没有的摘引）", lambda s: [s.app(A, '4. 上限：§2.2 "缓存条目最多 8 条"。\n')],
        signal=r"QUOTE MISS", form="摘录未命中")
    add("FP08-M02", "FP-08", "silent", "作答原文为空：应报 EMPTY INPUT，不当作全部命中", lambda s: [s.write(A, "")], signal=r"EMPTY INPUT",
        covers="u8 F-11", form="空输入（作答原文为空）")
    add("FP08-M02b", "FP-08", "silent", "作答原文只有空白：应报 EMPTY INPUT", lambda s: [s.write(A, "  \n\n\t\n")], signal=r"EMPTY INPUT",
        covers="u8 F-11", form="空输入（作答原文为空）")
    add("FP08-M03", "FP-08", "silent", "伪造摘引不挂 §（原文写「…」）：照样核对",
        lambda s: [s.app(A, "4. 命中率上限：原文写「命中率上限约为 90%，与缓存大小无关」。\n")], signal=r"QUOTE MISS", covers="u10 §2.5 C5",
        form="作答抽取")
    add("FP08-M04", "FP-08", "basic", "复述句整句照读原文", lambda s: [s.app(A, "4. 缓存条目不超过 5 条，超出时最旧的记录先被换出。\n")],
        signal=r"VERBATIM")
    add("FP08-M05", "FP-08", "silent", "复述段整段照抄、未加引号",
        lambda s: [s.app(A, "4. 我对生成的理解：模型看到的是「缓存记录加未命中的段落」，而不是全部原文。\n")], signal=r"VERBATIM",
        covers="u8 F-11")
    add("FP08-M06", "FP-08", "basic", "作答出现文档外术语 Q-learning",
        lambda s: [s.app(A, '5. 这个设计和 Q-learning 的经验回放有点像，§2.2 "缓存条目不超过 5 条"。\n')], signal=r"OUTSIDE TERM: Q-learning")
    add("FP08-M07", "FP-08", "silent", "作答末行没有换行符：末行的伪造摘引仍被核对", lambda s: [s.app(A, '4. 上限：§2.2 "缓存条目最多 8 条"。')],
        signal=r"QUOTE MISS", covers="u8 §4.10", form="作答抽取")
    add("FP08-M08", "FP-08", "benign", "听知项改为 listen.md，quotes.txt 残留上一份开卷作答的摘引（其中一条来自被听稿删掉的代码块）：脚本不读旧文件，不报",
        lambda s: [TO_LISTEN(s), s.write(Q, "def cache_put(key, value):\n")], env=LISTEN_A, covers="u8 §4.10 touch 兜底")
    add("FP08-M09", "FP-08", "silent", "跨段拼接的摘引（上一段末尾加下一段开头）",
        lambda s: [s.app(A, '4. 依据：§5 "（答案：最近 3 轮） 2. 缓存条目的上限是多少？"\n')], signal=r"QUOTE MISS", covers="u8 §4.10 设计如此")
    add("FP08-M10", "FP-08", "benign", "近形替换：文稿是弯引号 ’，摘引手抄成 ASCII '：归一后命中",
        lambda s: [s.rep(NOTE, "它不是新的索引服务", "论文原话是 it doesn’t need an index. 它不是新的索引服务"),
                   s.app(A, "4. 原话：§1 \"it doesn't need an index\"。\n")], pre=["FP-07"], covers="近形替换不在归一范围")
    add("FP08-M11", "FP-08", "benign", "文稿含 NBSP（arXiv HTML 快照形态），摘引用普通空格：归一后命中",
        lambda s: [s.rep(NOTE, "缓存条目不超过 5 条，超出时", "缓存条目不超过\u00a05\u00a0条，超出时"), s.app(A, '4. 上限：§2.2 "缓存条目不超过 5 条"。\n')],
        pre=["FP-07"], covers="norm 不折多字节空格", form="多字节空格归一")
    add("FP08-M12", "FP-08", "benign", "作答里的通用口语词 OK 不算文档外术语", lambda s: [s.app(A, '6. 总结：OK，§2.2 "缓存条目不超过 5 条"。\n')])
    add("FP08-M13", "FP-08", "benign", "摘引去掉行内代码的反引号后仍命中", lambda s: [s.app(A, '4. 入口：§文首 "原型入口见 lab.py:88"。\n')])
    add("FP08-M14", "FP-08", "benign", "摘引首尾带多余空白", lambda s: [s.app(A, '4. 复现：§3 "  独立复现报告的时延降幅是 28%，趋势一致、幅度略低  "。\n')])
    add("FP08-M15", "FP-08", "usage", "作答文件不存在", lambda s: [], env={"GL_A": "{WS}/lab/polish/lay/missing.md"})
    add("FP08-M16", "FP-08", "usage", "open.md 缺失（没先跑 FP-07）", lambda s: [s.delete(OPEN)])
    add("FP08-M17", "FP-08", "silent", "复述句前半自写、后半整句照抄：应报 VERBATIM PART",
        lambda s: [s.app(A, "4. 我觉得关键是：作者只评测了单轮长度不超过 512 token 的对话，长对话上的表现尚未验证。\n")], signal=r"VERBATIM",
        covers="VERBATIM 只认整句")
    add("FP08-M18", "FP-08", "silent", "编号回答没有任何摘引（也没写文档没讲清）", lambda s: [s.app(A, "4. 缓存的容量是固定的。\n")], signal=r"NO QUOTE",
        covers="开卷编号回答须带摘引")
    add("FP08-M19", "FP-08", "benign", "写「文档没讲清」的回答不要求摘引", lambda s: [s.app(A, "4. 文档没讲清：缺换出策略的细节。\n")])
    add("FP08-M20", "FP-08", "silent", "摘引用省略号把两段拼在一起", lambda s: [s.app(A, '4. 依据：§2.2 "缓存条目不超过 5 条……增长先快后慢"。\n')],
        signal=r"QUOTE MISS", covers="省略号各截须在同一段")
    add("FP08-M21", "FP-08", "benign", "摘引用省略号连接同一段里的两截：按序命中",
        lambda s: [s.app(A, '4. 依据：§2.2 "缓存条目不超过 5 条……最旧的记录先被换出"。\n')])
    add("FP08-M22", "FP-08", "benign", "听知作答空摘引、无 § 锚点：不报 NO QUOTE", lambda s: [TO_LISTEN(s)], env=LISTEN_A, covers="听知免摘引")

    # ====================================================================== FP-09 派发前确定性预检（只读成稿）
    NB = "先照常检索，拿到候选段落。这一步没有改动，关键在后面：段落送进提示词之前，先问一句「这段是不是刚见过」。"
    IMG = "\n\n![检索流程示意](assets/retrieve.png)"
    RULE = "权重的更新规则是 $\\alpha \\leftarrow \\alpha + 0.1$，步长 0.1 由验证集选定。"
    SELF = "2. 缓存条目的上限是多少？（答案：5 条）\n"
    FOLD = "能命中的比例因此逐渐接近上限，增长先快后慢。"
    fold_after = lambda summary, body: SELF + f"\n<details>\n<summary>{summary}</summary>\n\n{body}\n\n</details>\n"  # noqa: E731
    add("FP09-M01", "FP-09", "basic", "首现缩写 TTL 没有随注全称", lambda s: [s.rep(NOTE, "超出时最旧的记录先被换出。", "超出时最旧的记录先被换出，每条记录另有 TTL 限制。")],
        signal=r"^ABBR: 行 \d+: TTL$", covers="§5.2 2a (a)")
    add("FP09-M02", "FP-09", "basic", "含数字的缩写 FP16 首现没有随注全称", lambda s: [s.rep(NOTE, "论文评测集包含 2000 条查询。", "论文评测集包含 2000 条查询，推理以 FP16 精度运行。")],
        signal=r"^ABBR: 行 \d+: FP16$", covers="§5.2 2a (a) 缩写含数字")
    add("FP09-M03", "FP-09", "benign", "通用缩写 CI、HTTP、API 在豁免表里：不报",
        lambda s: [s.rep(NOTE, "复现实验在 2 块 GPU 上得到了一致的趋势。", "复现实验在 2 块 GPU 上得到了一致的趋势，复现组用 CI 定时调用 HTTP API 重跑。")],
        signal=r"^ABBR: 行", covers="§5.2 2a (a) 通用缩写豁免")
    add("FP09-M04", "FP-09", "benign", "「全称（缩写）」括注后，后文裸用同一缩写：不报",
        lambda s: [s.rep(NOTE, "超出时最旧的记录先被换出。", "超出时最旧的记录先被换出。每条记录另有生存时间（TTL），TTL 到期的记录同样被换出。")],
        signal=r"^ABBR: 行", covers="§5.2 2a (a) 全称（缩写）")
    add("FP09-M05", "FP-09", "benign", "「缩写（全称）」括注：不报",
        lambda s: [s.rep(NOTE, "超出时最旧的记录先被换出。", "超出时最旧的记录先被换出，每条记录另有 TTL（time to live，存活时间），到期即换出。")],
        signal=r"^ABBR: 行", covers="§5.2 2a (a) 缩写（全称）")
    add("FP09-M06", "FP-09", "benign", "大写串只出现在行内代码与链接目标里：不报",
        lambda s: [s.rep(NOTE, "缓存条目不超过 5 条，", "缓存条目不超过 5 条（常量 `MAX_ITEMS`，取值说明见 [配置](https://example.org/CFG)），")],
        signal=r"^ABBR: 行", covers="§5.2 2a (a) 跳过行内代码与链接目标")
    add("FP09-M07", "FP-09", "benign", "列表形态的参考条目（- [4] …）里的会议缩写 ICLR：参考条目跳过，不报",
        lambda s: [s.rep(NOTE, "Available: https://darkish.example/memory\n",
                         "Available: https://darkish.example/memory\n- [4] 合成作者, \"Cache eviction revisited,\" in Proc. ICLR, 2025.\n")],
        signal=r"^ABBR: 行", covers="§5.2 2a (a) 跳过参考条目")
    add("FP09-M08", "FP-09", "basic", "行话词「外行四测」进正文：报整词（不是只报「四测」）",
        lambda s: [s.rep(NOTE, "它不是新的索引服务", "它不是新的索引服务（这一点在外行四测里也问过）")], signal=r"^JARGON: 行 \d+: 外行四测$",
        covers="§5.2 2a (b)", form="行话词")
    add("FP09-M09", "FP-09", "basic", "行话词「源稿对账」进正文",
        lambda s: [s.rep(NOTE, "映射到本项目代码位置的做法见", "这些数字都过了源稿对账。映射到本项目代码位置的做法见")], signal=r"^JARGON: 行 \d+: 源稿对账$",
        covers="§5.2 2a (b)", form="行话词")
    add("FP09-M10", "FP-09", "basic", "英文机制用语 Learner 进正文",
        lambda s: [s.rep(NOTE, "下面是从源码抽出的核心调用：", "本章已经过 Learner 检验。下面是从源码抽出的核心调用：")], signal=r"^JARGON: 行 \d+: Learner$",
        covers="§5.2 2a (b) 机制用语", form="行话词")
    add("FP09-M11", "FP-09", "benign", "图片行之后空一行接不含指回词的正文段：结构判定下有正文段，不报（旧词表判定会报）",
        lambda s: [s.rep(NOTE, NB, NB + IMG + "\n\n检索结果按相关度排好序再往下传。")], signal=r"^NO BRIDGE: 行", covers="§5.2 2a (c) 结构判定：任意词起头的正文段")
    add("FP09-M12", "FP-09", "benign", "表格末行之后的 Callout 正文以「这些」起头（夹具原句是「表中」）：标记行不算、正文算，不报",
        lambda s: [s.rep(NOTE, "> 表中数字均为论文自述", "> 这些数字均为论文自述")], signal=r"^NO BRIDGE: 行", covers="§5.2 2a (c) 结构判定：以「这些」起头")
    add("FP09-M13", "FP-09", "basic", "表格是全文最后一段，之后没有承接句（文末结算分支）",
        lambda s: [s.app(NOTE, "\n| 术语 | 含义 |\n| :-- | :-- |\n| 命中 | 段落在缓存里找到 |\n")], signal=r"^NO BRIDGE: 行 \d+ 表格$",
        covers="§5.2 2a (c) 表格在文末")
    add("FP09-M14", "FP-09", "basic", "代码围栏结束后直接接下一节标题，没有承接句",
        lambda s: [s.rep(NOTE, "\n\n这段代码只做一件事，按段落的键把缓存记录存起来。", "")], signal=r"^NO BRIDGE: 行 \d+ 代码$", covers="§5.2 2a (c) 代码")
    add("FP09-M15", "FP-09", "benign", "图片行之后的第一段用「这张图」指回：不报",
        lambda s: [s.rep(NOTE, NB, NB + IMG + "\n\n这张图把检索、查缓存、生成三步串成一条线。")], signal=r"^NO BRIDGE: 行", covers="§5.2 2a (c) 指回词")
    add("FP09-M16", "FP-09", "benign", "表格之后的第一段用「表中」指回：不报",
        lambda s: [s.rep(NOTE, NB, NB + "\n\n| 环节 | 输入 |\n| :-- | :-- |\n| 检索 | 用户问题 |\n\n表中只列了检索这一环的输入。")],
        signal=r"^NO BRIDGE: 行", covers="§5.2 2a (c) 指回词")
    add("FP09-M17", "FP-09", "benign", "图片行下一行是图注（*图 2 · …*）：图注算承接，不报",
        lambda s: [s.rep(NOTE, NB, NB + IMG + "\n*图 2 · 检索、查缓存、生成三步串成一条线*")], signal=r"^NO BRIDGE: 行", covers="§5.2 2a (c) 图注")
    add("FP09-M18", "FP-09", "basic", "折叠块里出现全部五个机制词（规则、步骤、条件、必须、因为）：逐词报出",
        lambda s: [s.rep(NOTE, FOLD, FOLD + "换出规则分两个步骤，触发条件是条目已满，而且必须先换出最旧的一条，因为它最久没被用到。")],
        signal=r"^FOLD KEY: 行 \d+: 规则\|步骤\|条件\|必须\|因为$", covers="§5.2 2a (d)")
    add("FP09-M19", "FP-09", "basic", "更新规则那句挪回推导折叠块（关键解释埋在折叠块）",
        lambda s: [s.rep(NOTE, "相通 [3]。" + RULE + "\n", "相通 [3]。\n"), s.rep(NOTE, "增长先快后慢。\n", "增长先快后慢。" + RULE + "\n")],
        signal=r"^FOLD KEY: 行 \d+: 规则$", covers="§5.2 2a (d)")
    add("FP09-M20", "FP-09", "basic", "摘要只写「答案」（不是「答案与解析」）的折叠块不整块放行",
        lambda s: [s.rep(NOTE, SELF, fold_after("答案", "1. 最近 3 轮，因为缓存只收重复出现的段落。"))], signal=r"^FOLD KEY: 行 \d+: 因为$",
        covers="§5.2 2a (d) 放行只认「答案与解析」")
    add("FP09-M21", "FP-09", "benign", "摘要为「答案与解析」的自测答案折叠块含机制词：整块放行，汇总行放行计数为 2（夹具自带一个自测答案块）",
        lambda s: [s.rep(NOTE, SELF, fold_after("答案与解析", "1. 最近 3 轮。因为缓存只收重复出现的段落，必须在 3 轮内再次出现才进缓存。\n"
                                                         "2. 5 条：这是论文给的规则，超出时先换出最旧的记录。"))],
        signal=r"^FOLD KEY: 行", asserts=[{"stdout_has": r"· 自测答案块放行 2$"}], covers="§5.2 2a (d) 自测答案块放行")
    add("FP09-M22", "FP-09", "benign", "单行折叠块 <details><summary>深入</summary>…</details> 关闭后，后文正文的机制词不报",
        lambda s: [s.rep(NOTE, NB, NB + "\n\n<details><summary>深入</summary>检索参数沿用默认值。</details>"),
                   s.rep(NOTE, "而不是全部原文。", "而不是全部原文，因为模型必须拿到未命中段落的原文。")],
        signal=r"^FOLD KEY: 行", covers="§5.2 2a (d) 单行折叠块的嵌套深度（已修缺陷的回归）")
    add("FP09-M23", "FP-09", "benign", "机制词只出现在折叠块的摘要行与行内代码里：不报",
        lambda s: [s.rep(NOTE, "<summary>推导：为什么命中率会饱和</summary>", "<summary>推导：命中规则为什么会饱和</summary>"),
                   s.rep(NOTE, FOLD, FOLD[:-1] + "（伪代码里记作 `必须换出`）。")],
        signal=r"^FOLD KEY: 行", covers="§5.2 2a (d) 摘要行与行内代码不算")
    add("FP09-M24", "FP-09", "silent", "代码围栏未闭合：其后的未注缩写 FP16 不再检查，候选合计为 0，只靠 WARN 行拦住",
        lambda s: [s.rep(NOTE, "    CACHE[key] = value\n```\n", "    CACHE[key] = value\n"),
                   s.rep(NOTE, "论文评测集包含 2000 条查询。", "论文评测集包含 2000 条查询，推理以 FP16 精度运行。")],
        signal=r"^WARN: 代码围栏未闭合", covers="§5.2 2a 输出以 WARN 为准",
        evidence=[{"stdout_has": r"候选合计 0 "}, {"stdout_lacks": r"^ABBR: 行 \d+: FP16$"}])
    add("FP09-M25", "FP-09", "usage", "成稿路径不存在", lambda s: [], env={"GL_F": "{WS}/doc/missing.md"})
    add("FP09-M26", "FP-09", "benign", "不带列表符的参考条目（[5] …）里的 GPT：参考条目跳过，不报",
        lambda s: [s.rep(NOTE, "Available: https://darkish.example/memory\n",
                         "Available: https://darkish.example/memory\n[5] 合成作者, \"GPT-style decoding with paragraph caches,\" 2025.\n")],
        signal=r"^ABBR: 行", covers="§5.2 2a (a) 参考条目两种行首都跳过")
    add("FP09-M27", "FP-09", "benign", "无围栏的缩进代码块里的大写标识符 CACHE：按代码处理，不报",
        lambda s: [s.rep(NOTE, NB, NB + "\n\n    def cache_put(key, value):\n        CACHE[key] = value\n\n这段代码把段落按键存进缓存。")],
        signal=r"^ABBR: 行", covers="§5.2 2a 缩进代码块不扫 (a)(b)(d)")
    add("FP09-M28", "FP-09", "benign", "无围栏的缩进代码块之后空一行接不含指回词的正文段：有正文段，不报",
        lambda s: [s.rep(NOTE, NB, NB + "\n\n    def cache_put(key, value):\n        cache[key] = value\n\n检索结果按相关度排好序再往下传。")],
        signal=r"^NO BRIDGE: 行", covers="§5.2 2a (c) 结构判定：缩进代码块之后的正文段")
    add("FP09-M29", "FP-09", "benign", "正文行内代码写 `<details>` 后，后文正文里的机制词不报",
        lambda s: [s.rep(NOTE, NB, NB + "\n\n成稿里的折叠块用 `<details>` 标签包起来。"),
                   s.rep(NOTE, "而不是全部原文。", "而不是全部原文，因为模型必须拿到未命中段落的原文。")],
        signal=r"^FOLD KEY: 行", covers="§5.2 2a (d) 行内代码里的标签不计嵌套深度")
    add("FP09-M30", "FP-09", "benign", "摘要写成 <summary><b>答案与解析</b></summary> 的自测答案折叠块：整块放行，汇总行放行计数为 2（夹具自带一个自测答案块）",
        lambda s: [s.rep(NOTE, SELF, fold_after("<b>答案与解析</b>", "1. 最近 3 轮。因为缓存只收重复出现的段落，必须在 3 轮内再次出现才进缓存。\n"
                                                                "2. 5 条：这是论文给的规则，超出时先换出最旧的记录。"))],
        signal=r"^FOLD KEY: 行", asserts=[{"stdout_has": r"· 自测答案块放行 2$"}], covers="§5.2 2a (d) 摘要去 HTML 标签后比对")
    add("FP09-M31", "FP-09", "benign", "缩写与括注之间隔强调符：**KV**（键值）不报",
        lambda s: [s.rep(NOTE, "就被压成一条缓存记录。", "就被压成一条 **KV**（键值）缓存记录。")],
        signal=r"^ABBR: 行", covers="§5.2 2a (a) 括注可隔强调符")
    add("FP09-M32", "FP-09", "benign", "缩写与半角括注之间隔空格：KV (key-value) 不报",
        lambda s: [s.rep(NOTE, "就被压成一条缓存记录。", "就被压成一条 KV (key-value) 缓存记录。")],
        signal=r"^ABBR: 行", covers="§5.2 2a (a) 括注可隔空格")

    # ---- (c) 视觉依赖改结构判定：图表与代码块之后没有正文段才报，之后有以任意词起头的正文段即过（不再看指回词）
    BR = "§5.2 2a (c) 结构判定"
    TBL = "\n\n| 环节 | 输入 |\n| :-- | :-- |\n| 检索 | 用户问题 |"
    add("FP09-M33", "FP-09", "basic", "图片行之后直接接下一节标题：没有正文段，应报", lambda s: [s.rep(NOTE, NB, NB + IMG)], signal=r"^NO BRIDGE: 行 \d+ 图片$", covers=BR + "：图片之后接标题")
    add("FP09-M34", "FP-09", "basic", "图片行之后只有署名行再接标题：署名行不算正文段，应报",
        lambda s: [s.rep(NOTE, NB, NB + IMG + "\n来源：合成作者 2024 [1] 原文图 2，CC BY 4.0")], signal=r"^NO BRIDGE: 行 \d+ 图片$", covers=BR + "：署名行不算")
    add("FP09-M35", "FP-09", "basic", "表格之后直接接下一节标题：没有正文段，应报", lambda s: [s.rep(NOTE, NB, NB + TBL)], signal=r"^NO BRIDGE: 行 \d+ 表格$",
        covers=BR + "：表格之后接标题")
    add("FP09-M36", "FP-09", "basic", "无围栏的缩进代码块之后直接接下一节标题：没有正文段，应报",
        lambda s: [s.rep(NOTE, NB, NB + "\n\n    def cache_put(key, value):\n        cache[key] = value")], signal=r"^NO BRIDGE: 行 \d+ 代码$",
        covers=BR + "：缩进代码块之后接标题")
    add("FP09-M37", "FP-09", "basic", "折叠块里的代码围栏结束后只接 </details> 再接标题：收尾行不算正文段，应报",
        lambda s: [s.rep(NOTE, NB, NB + "\n\n<details>\n<summary>示例</summary>\n\n```python\nx = 1\n```\n\n</details>")], signal=r"^NO BRIDGE: 行 \d+ 代码$",
        covers=BR + "：折叠块收尾行不算")
    add("FP09-M38", "FP-09", "benign", "图片行之后隔一个空行接以「该」起头的正文段：任意词起头都算，不报",
        lambda s: [s.rep(NOTE, NB, NB + IMG + "\n\n该图把检索、查缓存、生成三步串成一条线。")], signal=r"^NO BRIDGE: 行", covers=BR + "：以「该」起头")
    add("FP09-M39", "FP-09", "benign", "图片行之后接 Callout（标记行独占一行，下一行是正文）：标记行不算、正文算，不报",
        lambda s: [s.rep(NOTE, NB, NB + IMG + "\n\n> [!NOTE]\n> 图里画的是示意，不是实测。")], signal=r"^NO BRIDGE: 行", covers=BR + "：Callout 标记行跳过")
    add("FP09-M40", "FP-09", "benign", "代码围栏之后的段落以「该」起头：不报",
        lambda s: [s.rep(NOTE, "这段代码只做一件事，", "该代码只做一件事，")], signal=r"^NO BRIDGE: 行", covers=BR + "：以「该」起头")
    add("FP09-M41", "FP-09", "benign", "表格之后隔两个空行接普通段落：空行不结算，不报",
        lambda s: [s.rep(NOTE, "| 开启缓存 | 62% | 83 毫秒 |\n\n> [!NOTE]", "| 开启缓存 | 62% | 83 毫秒 |\n\n\n两行数据已经列全。\n\n> [!NOTE]")],
        signal=r"^NO BRIDGE: 行", covers=BR + "：空行不结算")

    # ---- 正文段判据：HTML 注释行、参考条目行、链接定义行、零宽字符都不算正文段；去掉零宽字符与 HTML 标签后须有 6 个表意文字或 3 个 ASCII 词
    A15, after_img, after_tbl = "A15 正文段判据", (lambda tail: lambda s: [s.rep(NOTE, NB, NB + IMG + tail)]), (lambda tail: lambda s: [s.rep(NOTE, NB, NB + TBL + tail)])  # noqa: E731
    add("FP09-M45", "FP-09", "basic", "图片行之后只有一行 HTML 注释再接标题：注释行不算正文段，应报", after_img("\n<!-- 图注待补 -->"),
        signal=r"^NO BRIDGE: 行 \d+ 图片$", covers=A15)
    add("FP09-M46", "FP-09", "basic", "图片行之后只有跨行的 HTML 注释再接标题：应报", after_img("\n<!-- 图注\n待补 -->"),
        signal=r"^NO BRIDGE: 行 \d+ 图片$", covers=A15)
    add("FP09-M47", "FP-09", "basic", "表格之后只有 HTML 注释行再接标题：应报", after_tbl("\n<!-- 说明待补 -->"), signal=r"^NO BRIDGE: 行 \d+ 表格$", covers=A15)
    add("FP09-M48", "FP-09", "basic", "表格之后只有参考条目行再接标题：参考条目行不算正文段，应报", after_tbl("\n[4] 合成作者, \"Cache eviction revisited,\" 2025."),
        signal=r"^NO BRIDGE: 行 \d+ 表格$", covers=A15)
    add("FP09-M49", "FP-09", "basic", "表格之后只有一行零宽字符再接标题：零宽字符先剔，不算正文段，应报", after_tbl("\n​​​"),
        signal=r"^NO BRIDGE: 行 \d+ 表格$", covers=A15)
    add("FP09-M50", "FP-09", "basic", "表格之后只有链接定义行（[fig]: 路径）再接标题：应报", after_tbl("\n[fig]: assets/fig-cache-hit.png"),
        signal=r"^NO BRIDGE: 行 \d+ 表格$", covers=A15)
    add("FP09-M51", "FP-09", "benign", "图片行之后接 6 个表意文字的正文段：恰好达标，不报", after_img("\n\n增长先快后慢。"), signal=r"^NO BRIDGE: 行", covers=A15 + "：6 字边界")
    add("FP09-M52", "FP-09", "basic", "图片行之后只有 5 个表意文字的行再接标题：不足 6 个，应报", after_img("\n\n增长先快后。"), signal=r"^NO BRIDGE: 行 \d+ 图片$",
        covers=A15 + "：6 字边界")
    add("FP09-M53", "FP-09", "basic", "图片行之后只有 2 个 ASCII 词的行（See figure.）再接标题：不足 3 个 ASCII 词，应报", after_img("\n\nSee figure."),
        signal=r"^NO BRIDGE: 行 \d+ 图片$", covers=A15 + "：3 词边界")
    add("FP09-M54", "FP-09", "benign", "图片行之后接 3 个 ASCII 词的英文图注（See the figure.）：恰好达标，不报", after_img("\n\nSee the figure."),
        signal=r"^NO BRIDGE: 行", covers=A15 + "：3 词边界")

    # ---- 行话词表 J：「证据闭环」属 FP-09 的 J，不属 FP-04 的 W
    add("FP09-M42", "FP-09", "basic", "行话词「证据闭环」进正文：报整词", lambda s: [s.rep(NOTE, "它不是新的索引服务", "它不是新的索引服务，也不靠证据闭环来保证命中率")],
        signal=r"^JARGON: 行 \d+: 证据闭环$", covers="plan §1「证据闭环」只进 J 不进 W", form="行话词")

    # ---- 全角标点（最小档，不改夹具）
    add("FP09-M43", "FP-09", "basic", "以「！」收尾的段落里放行话词「源稿对账」：全角叹号不影响整词命中，应报",
        lambda s: [s.rep(NOTE, NB, NB + "\n\n这一步已经过源稿对账，放心用！")], signal=r"^JARGON: 行 \d+: 源稿对账$", form="全角标点|行话词", covers="全角标点收尾的段落")
    add("FP09-M44", "FP-09", "benign", "含「…」与弯引号的正常段落（无行话、无缩写）：不报",
        lambda s: [s.rep(NOTE, NB, NB + "\n\n有人问：“缓存会不会越存越多…”答案是不会，旧记录先换出！")], signal=r"^(ABBR|JARGON|NO BRIDGE|FOLD KEY): 行", form="全角标点",
        covers="省略号与弯引号不进任何候选")

    # ---- 第四轮：J 加 22 串（流程行话、写作规约原文与模板腔；含 W 的 3 串，守「W 的串要么本身在 J 里，要么被 J 里的短词覆盖」）
    J4 = "第四轮门禁配套：J 加串"
    for mid, word, sent, note in (("FP09-M55", "材料称", "材料称缓存条目上限为五条。", "流程行话"), ("FP09-M56", "不给出没有实测过", "成稿不给出没有实测过的倍数。", "写作规约原文"),
                                  ("FP09-M57", "读法是：", "读法是：命中率随查询数上升。", "模板腔，也是 W 的串")):
        add(mid, "FP-09", "basic", f"J 新增串「{word}」进正文（{note}）：报整词", lambda s, sent=sent: [s.rep(NOTE, "它不是新的索引服务", sent + "它不是新的索引服务")],
            signal="^JARGON: 行 \\d+: " + word + "$", covers=J4, form="行话词")
    return muts


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="generate mutations.json")
    ap.add_argument("--fixtures", default=str(DEFAULT_FIXTURES), help="干净夹具目录（build_fixtures.py 产出）")
    ap.add_argument("--out", default=str(HERE / "mutations.json"), help="输出的 mutations.json 路径")
    args = ap.parse_args(argv)
    clean = Path(args.fixtures).resolve()
    if not clean.is_dir():
        print(f"ABORT: 缺干净夹具 {clean}，先跑 build_fixtures.py", file=sys.stderr)
        return 2
    muts = define_all(clean)
    ids = [m["id"] for m in muts]
    if len(set(ids)) != len(ids):
        raise SystemExit("mutation id 重复")
    per = {}
    for m in muts:
        per[m["script"]] = per.get(m["script"], 0) + 1
    for gid in ("SR-01", "SR-03", "SR-04", "FP-04", "FP-05", "FP-06", "FP-07", "FP-08", "FP-09"):
        if per.get(gid, 0) < 12:
            raise SystemExit(f"{gid} 的 mutation 不足 12 个：{per.get(gid, 0)}")
    Path(args.out).write_text(json.dumps(muts, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"写入 {args.out}：{len(muts)} 个 mutation；" + "、".join(f"{g} {n}" for g, n in per.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
