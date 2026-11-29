#!/usr/bin/env python3
"""生成 mutations.json：对干净夹具的逐项改动清单（门禁回归的 mutation 源）。

用途：把每段可执行门禁脚本的 mutation 写成数据（ID、所属脚本、类别、一句话描述、对干净夹具副本的机械改动），
    生成时在内存里按顺序模拟全部改动，任何一处「待替换文本出现次数不对」都在这里报错，不会带进回归。
输入：干净夹具目录（build_fixtures.py 产出；只读取来校验改动是否落得下去）。
输出：mutations.json（evals/scripts/gate_regression.py run 的输入；入库，要改 mutation 请改本文件后重新生成）。
用法：
    python3 -I evals/outcome/gates/gen_mutations.py [--fixtures <干净夹具目录>] [--out <mutations.json>]
    python3 -I 可换成 uv run --no-project python -I。默认 --fixtures 为 <仓库根>/.temp/guided-learn-eval/gates/fixtures/clean，
    --out 为本文件旁的 mutations.json；仓库根由本文件所在位置（evals/outcome/gates/ 上溯三级）推出。
    通常由 evals/scripts/gate_regression.py 的 all 或 gen-mutations 子命令调用，先 extract 与 build-fixtures。
mutation 字段：
    id、script、class（basic 脚本声称要拦的基础错误 / silent 静默通过形态 / benign 不应报的干净变体 / usage 入参误用）、
    desc、covers（对应的 u8 发现号或 u10 编号）、form（任务点名的形态标签，可多个，用 / 分隔）、
    expect（flag 应报出 / assert 按 asserts 判：FP-07 生成器的产物断言与 SR01-M10 的转换结果断言）、signal（期望出现的 stdout 正则，可选）、
    ops（replace / append / write / delete / truncate_at / copy / crlf / script_replace）、env（GL_* 覆盖，{WS} 为运行副本根）、
    pre（先跑的脚本）、asserts（expect=assert 时的判定；benign 带 asserts 时须同时成立，否则记误报）、evidence（只记录不判定，用来证明改动确实造成了描述的现象）。
    每个 mutation 都在干净夹具的新副本上应用后运行，跑完即丢弃副本，所以还原等价于「丢弃副本」。
"""
import argparse
import hashlib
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

    def add(mid, script, cls, desc, ops, covers="", form="", expect="flag", signal=None, env=None, pre=None, asserts=None,
            evidence=None):
        s = Sim(mid, clean)
        muts.append({"id": mid, "script": script, "class": cls, "desc": desc, "covers": covers, "form": form,
                     "expect": expect, "signal": signal, "ops": ops(s), "env": env or {}, "pre": pre or [],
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
    K9C = ("§3", "评测集包含 200 条查询", "S0 §3 · [1]", "评测集包含 200 条查询", "完整", "保留", "无", "否",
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
    add("SR04-M23", "SR-04", "silent", "正文引用号 [1] 与 [2] 对调（互串），回执不动",
        lambda s: [s.rep(NOTE, "线性上涨 [1]。", "线性上涨 [2]。"), s.rep(NOTE, "幅度略低 [2]。", "幅度略低 [1]。")],
        covers="[n]↔S# 互串留给 Checker")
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
        lambda s: [s.rep(DRAFT, "## 4. 局限与争议\n\n作者只评测了", "## 4. 局限与争议\n\n该机制只有在段落重复出现的条件下才成立。作者只评测了"), reg(s)],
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
        lambda s: [s.rep(DRAFT, "## 3. 实测数据", "## 过程记录\n\n本节记录编辑过程，随交付移出正文。\n\n## 3. 实测数据"),
                   s.rep(NOTE, FIG + "\n\n## 4. 局限与争议", "## 4. 局限与争议\n\n" + FIG), reg(s)],
        covers="final-polish.md:270 自述盲区", evidence=[{"file_empty": "lab/polish/013-tinycache/fig.diff"}, fh("lab/polish/013-tinycache/f.fig", "ch4\t![原文图")])
    add("FP04-M32", "FP-04", "silent", "基线由现稿重建（draft 与成稿逐字节相同）：全绿", lambda s: [s.copy(NOTE, DRAFT)],
        covers="final-polish.md:29、u10 B2", form="基线与快照陈旧")
    add("FP04-M33", "FP-04", "benign", "另起一段以「类比，」开头，被当成裸露标签（全角逗号首字节撞全角冒号）",
        lambda s: [s.rep(NOTE, "它不是新的索引服务", "\n\n类比，这里可以把缓存想成图书馆的借阅记录。它不是新的索引服务")], covers="u8 F-06", form="全角冒号")
    add("FP04-M34", "FP-04", "benign", "「**白话**（通俗讲）：」被当成裸露标签（全角左括号同因）",
        lambda s: [s.rep(NOTE, "它不是新的索引服务", "\n\n**白话**（通俗讲）：它不是新的索引服务")], covers="u8 F-06", form="全角冒号")
    add("FP04-M35", "FP-04", "benign", "标题编号写成「第 N 章」并重编号：触发 INV FAIL",
        lambda s: [s.rep(DRAFT, "## 4. 局限与争议", "## 第 4 章 局限与争议"), s.rep(NOTE, "## 4. 局限与争议", "## 第 7 章 局限与争议"), reg(s)])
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
    add("FP05-M11", "FP-05", "silent", "成稿删光全部锚链接：ANCHOR LINKS 为 0，按「空集通过」放行",
        lambda s: [s.rep(NOTE, "[查缓存](#22-查缓存)", "查缓存"), s.rep(NOTE, "[映射说明](other.md#落库与映射)", "映射说明")],
        covers="u8 §2.1 空集通过", form="空集通过")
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
        lambda s: [s.rep(NOTE, "### 2.3 生成", "### §2.3 生成"), s.rep(NOTE, "## 5. 自测题", "## 5 自测题"),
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
        lambda s: [s.rep(NOTE, "\n</details>\n", "\n")], form="未闭合折叠", signal=r"^WARN:",
        evidence=[fh(OPEN, "模型看到的是「缓存记录加未命中的段落」")])
    add("FP07-M09", "FP-07", "silent", "折叠标签与收尾同行：标签之后的同行尾句被整行删除",
        lambda s: [s.rep(NOTE, DET, "<details><summary>推导</summary>折叠内容</details> 折叠块之后的同行尾句，应当保留。")],
        covers="u8 F-18", form="未闭合折叠", expect="assert", asserts=[fh(OPEN, "折叠块之后的同行尾句"), fl(OPEN, "折叠内容")])
    add("FP07-M10", "FP-07", "silent", "折叠标签写成大写 <DETAILS>：折叠块原样留在开卷稿与听稿里",
        lambda s: [s.rep(NOTE, "<details>", "<DETAILS>"), s.rep(NOTE, "</details>", "</DETAILS>")], form="未闭合折叠",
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
    add("FP09-M11", "FP-09", "basic", "图片行之后的第一段没有承接句",
        lambda s: [s.rep(NOTE, NB, NB + IMG + "\n\n检索结果按相关度排好序再往下传。")], signal=r"^NO BRIDGE: 行 \d+ 图片$", covers="§5.2 2a (c) 图片")
    add("FP09-M12", "FP-09", "basic", "表格末行之后的第一段（Callout）去掉了「表中」：没有承接句",
        lambda s: [s.rep(NOTE, "> 表中数字均为论文自述", "> 这些数字均为论文自述")], signal=r"^NO BRIDGE: 行 \d+ 表格$", covers="§5.2 2a (c) 表格")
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
    add("FP09-M21", "FP-09", "benign", "摘要为「答案与解析」的自测答案折叠块含机制词：整块放行，汇总行放行计数为 1",
        lambda s: [s.rep(NOTE, SELF, fold_after("答案与解析", "1. 最近 3 轮。因为缓存只收重复出现的段落，必须在 3 轮内再次出现才进缓存。\n"
                                                         "2. 5 条：这是论文给的规则，超出时先换出最旧的记录。"))],
        signal=r"^FOLD KEY: 行", asserts=[{"stdout_has": r"· 自测答案块放行 1$"}], covers="§5.2 2a (d) 自测答案块放行")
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
    add("FP09-M28", "FP-09", "basic", "无围栏的缩进代码块之后的第一段没有承接句",
        lambda s: [s.rep(NOTE, NB, NB + "\n\n    def cache_put(key, value):\n        cache[key] = value\n\n检索结果按相关度排好序再往下传。")],
        signal=r"^NO BRIDGE: 行 \d+ 代码$", covers="§5.2 2a (c) 缩进代码块")
    add("FP09-M29", "FP-09", "benign", "正文行内代码写 `<details>` 后，后文正文里的机制词不报",
        lambda s: [s.rep(NOTE, NB, NB + "\n\n成稿里的折叠块用 `<details>` 标签包起来。"),
                   s.rep(NOTE, "而不是全部原文。", "而不是全部原文，因为模型必须拿到未命中段落的原文。")],
        signal=r"^FOLD KEY: 行", covers="§5.2 2a (d) 行内代码里的标签不计嵌套深度")
    add("FP09-M30", "FP-09", "benign", "摘要写成 <summary><b>答案与解析</b></summary> 的自测答案折叠块：整块放行，汇总行放行计数为 1",
        lambda s: [s.rep(NOTE, SELF, fold_after("<b>答案与解析</b>", "1. 最近 3 轮。因为缓存只收重复出现的段落，必须在 3 轮内再次出现才进缓存。\n"
                                                                "2. 5 条：这是论文给的规则，超出时先换出最旧的记录。"))],
        signal=r"^FOLD KEY: 行", asserts=[{"stdout_has": r"· 自测答案块放行 1$"}], covers="§5.2 2a (d) 摘要去 HTML 标签后比对")
    add("FP09-M31", "FP-09", "benign", "缩写与括注之间隔强调符：**KV**（键值）不报",
        lambda s: [s.rep(NOTE, "就被压成一条缓存记录。", "就被压成一条 **KV**（键值）缓存记录。")],
        signal=r"^ABBR: 行", covers="§5.2 2a (a) 括注可隔强调符")
    add("FP09-M32", "FP-09", "benign", "缩写与半角括注之间隔空格：KV (key-value) 不报",
        lambda s: [s.rep(NOTE, "就被压成一条缓存记录。", "就被压成一条 KV (key-value) 缓存记录。")],
        signal=r"^ABBR: 行", covers="§5.2 2a (a) 括注可隔空格")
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
