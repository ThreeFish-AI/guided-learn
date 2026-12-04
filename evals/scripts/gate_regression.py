#!/usr/bin/env python3
"""门禁回归：抽出 references 内嵌的门禁脚本，在合成夹具上逐个 mutation 实跑，量出拦住、放过与误报。

用途：改版前后与每轮修复后各跑一次，对照基线看静默通过形态是否拦住、干净夹具是否仍全绿、误报清单有无变化。
子命令：
    extract          按「文件 + 所在小节标题 + 小节内代码围栏序号」定位并抽出 11 段 bash 围栏（其中 9 段可执行）；任何一段定位不上即报错退出。
    build-fixtures   生成合成 lab 干净夹具（内容全部合成，不含真实用户数据）；夹具上先跑一次 SR-01 写覆盖表冻结件并把 COV FROZEN 行登记进 progress.md（Phase 0 出口的真实流程）。
    gen-mutations    在干净夹具上模拟全部 mutation，重写 evals/outcome/gates/mutations.json（内容不变时逐字节相同）。
    run              先跑内置断言（SR-04 与 FP-04 抽取产物的字数口径须相同，且与评测的 judge_pairwise.word_count 相同），再跑干净夹具（应全绿），然后逐个「应用 mutation → 跑脚本 → 丢弃副本」；SR-04 另在 GNU sed 下对照跑一遍。
    sr06-unit        SR-06 选进程逻辑的单测：从抽出的 SR-06.sh 里取 scan() 的 awk 程序，只喂合成进程表与登记表，不调用 ps、kill、pkill、rm。
    all              依次执行 extract、build-fixtures、gen-mutations、run、sr06-unit。SR-05（起 Chrome）与 SR-06（含 kill/pkill/rm -f）的整段脚本只抽取不执行。
输入：<repo>/references/*.md（只读）；evals/outcome/gates/ 下的 build_fixtures.py、gen_mutations.py、mutations.json；字数口径取 evals/scripts/judge_pairwise.py 的 word_count。
输出（--out 目录，默认 <仓库根>/.temp/guided-learn-eval/gates）：
    index.json、<ID>.sh        抽取清单与围栏正文（占位符已换成 "$GL_<名>" 环境变量引用）
    sr06-unit/                 SR-06 单测的 awk 程序、合成进程表、登记表与 result.json（不入库）
    fixtures/clean/            干净夹具与 fixtures/clean.fingerprint（由脚本生成，不入库）
    results.json、summary.md   逐次运行记录（不入库）；数字表、内置断言、逐脚本静默通过与误报明细、与旧结果的对比
用法：
    python3 -I evals/scripts/gate_regression.py all [--out <目录>] [--repo <仓库根>] [--compare <旧 results.json>]
    python3 -I evals/scripts/gate_regression.py run [--only SR-01,FP-04] [--clean-only] [--keep] [--no-gsed] [--mutations <文件>]
    python3 -I evals/scripts/gate_regression.py all --awk /opt/homebrew/bin/mawk --out <目录> --compare <默认 awk 的输出目录>/results.json
    python3 -I evals/scripts/gate_regression.py extract [--list-fences]
    python3 -I evals/scripts/gate_regression.py build-fixtures [--out <目录>] | gen-mutations [--mutations <文件>] | sr06-unit [--out <目录>]
    python3 -I 可换成 uv run --no-project python -I。全量约 7 到 8 分钟，建议 nohup 放后台落日志后分次查看。
约定：
    1. 仓库根由本文件所在位置推出（evals/scripts/ 上溯两级），不依赖当前目录；宿主侧工具链一律绝对路径。
    2. 行号会随编辑漂移，只作记录；定位键在 SPECS。改了小节标题或在同小节增删代码围栏后，extract 报错并列出现有围栏的定位键。
    3. run 只认与当前 references 一致的抽取产物和未被改动的夹具，否则报错退出；判定只看 stdout 的标签与计数，口径见各 parse_* 函数与 summarize。
    4. --compare 逐 mutation 对比两次运行的结论，列出由放过变拦住、由拦住变放过、误报新增与消失的条目；它不影响退出码，退出码只在夹具或脚本出错（含内置断言不成立）时非零。
    5. 基线数字记在 evals/README.md 的门禁回归一节，本文件不另存一份。
    6. --awk 换一种 awk 整轮重跑：shim 目录里放 awk → 指定的可执行文件并前置进 PATH；记录仍按 sed 工具链分 bsd 与 gsed 两条，--compare 拿它与默认 awk 的基线逐条对比。
"""
import argparse
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

SCRIPT_REPO = Path(__file__).resolve().parents[2]  # evals/scripts/gate_regression.py 上溯两级即仓库根
GATES_DIR = SCRIPT_REPO / "evals" / "outcome" / "gates"
MUTATIONS_JSON = GATES_DIR / "mutations.json"
DEFAULT_OUT = SCRIPT_REPO / ".temp" / "guided-learn-eval" / "gates"
JP_SCRIPT = SCRIPT_REPO / "evals" / "scripts" / "judge_pairwise.py"  # 字数口径的单一事实源（word_count）
BASH, GREP, SED, AWK_BSD = "/bin/bash", "/usr/bin/grep", "/usr/bin/sed", "/usr/bin/awk"  # AWK_BSD 只是 --awk 的默认值，实际用哪个运行期定
GSED = next((p for p in ("/opt/homebrew/bin/gsed", "/usr/local/bin/gsed") if Path(p).exists()), "")  # GNU sed 对照；未安装则只跑 BSD
PATH_BASE = "/usr/bin:/bin"  # 钉给脚本的基础 PATH；换了 awk 或跑 GNU sed 对照时，前面再放对应的 shim 子目录
NOTE_NAME = "013-tinycache.md"
END_MARK = "6. 结论与展望"
EXECUTABLE = ["SR-01", "SR-03", "SR-04", "FP-04", "FP-05", "FP-06", "FP-07", "FP-08", "FP-09"]
NEVER_RUN = ["SR-05", "SR-06"]
RUN_TIMEOUT = 90


class Abort(Exception):
    """前置条件不成立：打印原因后以退出码 2 结束。"""


class MutationError(Exception):
    pass


# ------------------------------------------------------------------ 入参（GL_* 环境变量）
def base_env(gid: str, ws: Path) -> dict:
    lab, doc = ws / "lab", ws / "doc" / NOTE_NAME
    return {
        "SR-01": {"GL_L": str(lab), "GL_T": "md", "GL_R": str(ws / "orig" / "paper.md"), "GL_E": END_MARK},
        "SR-03": {"GL_L": str(lab)},
        "SR-04": {"GL_L": str(lab), "GL_F": str(doc), "GL_WL": "10000", "GL_WLS": "default", "GL_INC": "0"},  # 夹具按论文类（无类型行，单元名带节号兜底判论文类），默认档 10000
        "FP-04": {"GL_L": str(lab), "GL_S": NOTE_NAME, "GL_F": str(doc), "GL_WL": "10000", "GL_R": "draft"},
        "FP-05": {"GL_F": str(doc)},
        "FP-06": {"GL_D": str(ws / "doc"), "GL_F": str(doc), "GL_B": "013"},
        "FP-07": {"GL_L": str(lab), "GL_F": str(doc)},
        "FP-08": {"GL_L": str(lab), "GL_A": str(lab / "polish" / "lay" / "answer-open.md")},
        "FP-09": {"GL_F": str(doc)},
    }[gid]


def first_run(ws: Path) -> None:
    """SR-01 首次运行形态：删掉 S0 快照与单元清单、清空信源表 S0 行的 sha256 格。

    夹具里的 S0.txt 是 md 原件的副本且已登记 sha；html 分支若直接沿用，脚本会按「重跑不得覆盖已登记快照」报 SNAPSHOT DIFF，
    那是 SR01-M09 要拦的形态，不是干净输入。
    """
    lab = ws / "lab"
    for rel in ("sources/S0.txt", "units.txt"):
        (lab / rel).unlink()
    src = lab / "sources.md"
    rows = src.read_text(encoding="utf-8").split("\n")
    hits = [i for i, l in enumerate(rows) if re.match(r"^\| *S0 *\|", l)]
    if len(hits) != 1:
        raise MutationError(f"sources.md 中 S0 行有 {len(hits)} 行（期望 1 行）")
    cells = rows[hits[0]].split("|")
    cells[-2] = " "
    rows[hits[0]] = "|".join(cells)
    src.write_text("\n".join(rows), encoding="utf-8")


PREPS = {"first_run": first_run}
# (用例名, GL_* 覆盖, 运行前预处理)；预处理名见 PREPS
CLEAN_CASES = {
    "SR-01": [("md", {}, ""), ("html", {"GL_T": "html", "GL_R": "{WS}/orig/paper.html"}, "first_run"),
              ("list", {"GL_T": "list", "GL_R": ""}, "")],
    "SR-04": [("final", {}, ""), ("draft", {"GL_F": "{WS}/lab/draft/" + NOTE_NAME}, "")],
}
TOOLCHAINS = {"SR-04": ["bsd", "gsed"]}

# ------------------------------------------------------------------ stdout 解析：verdict 取 PASS / FAIL / ABORT
_KEYS_SR03 = ("PROBE NOT ON TOP", "OVER BUDGET", "OPEN:", "OVER CAP", "SOURCE MISUSE", "PRIVACY HIT")


def _sections(out: str) -> dict:
    """按「== 标题 ==」切节：返回 {标题: [非空行…]}。"""
    secs, cur = OrderedDict(), None
    for line in out.split("\n"):
        if line.startswith("== ") and line.endswith("=="):
            cur, secs[cur] = line.strip("= "), []
            secs[cur] = []
        elif cur is not None and line.strip():
            secs[cur].append(line)
    return secs


def parse_sr01(out: str) -> dict:
    s, sig = {"verdict": "ABORT", "signals": {}}, {}
    s["signals"] = sig
    L = out.split("\n")
    if any(l.startswith("ABORT") for l in L):
        sig["abort"] = next(l for l in L if l.startswith("ABORT"))
        return s
    if "== 单元对账 ==" not in L or "== 去向为空 ==" not in L:
        return s
    i1, i2 = L.index("== 单元对账 =="), L.index("== 去向为空 ==")
    idx = [i for i, l in enumerate(L) if re.fullmatch(r"UNIT MISS: \d+", l)]
    if not idx:
        return s
    iu = idx[-1]
    sig["cov_diff"] = [l for l in L[i1 + 1:i2] if l.strip()]
    mid = [l for l in L[i2 + 1:iu] if l.strip()]
    sig["unit_miss_items"] = [l for l in mid if l.startswith("UNIT MISS: ")]
    sig["cov_frozen"] = [l for l in mid if l.startswith("COV FROZEN: ")]  # 首跑写冻结件的登记行，不是不通过
    sig["dest_empty"] = [l for l in mid if not l.startswith(("UNIT MISS: ", "COV FROZEN: "))]
    sig["unit_miss"] = int(re.search(r"\d+", L[iu]).group())
    tail = [l for l in L[iu + 1:] if l.strip()]
    sig["end"] = "OK" if "END OK" in tail else ("MISS" if any(l.startswith("END MISS") for l in tail) else "N/A")
    sig["sha"] = next((l.split()[0] for l in reversed(tail) if re.match(r"^[0-9a-f]{7,64}", l)), "")
    ok = not sig["cov_diff"] and not sig["dest_empty"] and sig["unit_miss"] == 0 and sig["end"] == "OK" and sig["sha"]
    s["verdict"] = "PASS" if ok else "FAIL"
    return s


def parse_sr03(out: str) -> dict:
    L = [l for l in out.split("\n") if l.strip()]
    if any(l.startswith("ABORT") for l in L):
        return {"verdict": "ABORT", "signals": {"abort": next(l for l in L if l.startswith("ABORT"))}}
    labels = {}
    for l in L:
        key = next((k for k in _KEYS_SR03 if l.startswith(k)), "OTHER")
        labels.setdefault(key, []).append(l)
    return {"verdict": "PASS" if not L else "FAIL", "signals": labels}


_COUNTS = ("不支持", "部分", "限定丢失", "失真", "照搬", "时效无日期", "未命中", "局限未映射")
_COUNT_RE = re.compile(r"不支持 (\d+) / 部分 (\d+) / 限定丢失 (\d+) / 失真 (\d+) / 照搬 (\d+) / 时效无日期 (\d+) "
                       r"/ 摘录/数字未命中 (\d+) / 局限未映射 (\d+)")
_COVERAGE = ("in_recon", "missing", "partial", "distorted", "skip", "rejudged", "open")
_COVERAGE_VERDICTS = ("missing", "partial", "distorted")  # 判定三项（漏写、部分、失真）：终态须全 0，首轮数由 Mentor 追加在 sources.md 对账回执行的 COVERAGE 行末
_COVERAGE_RE = re.compile(r"COVERAGE: 进对账 (\d+) / 漏写 (\d+) / 部分 (\d+) / 失真 (\d+) / 不讲 (\d+)（其中对账期改判 (\d+)）/ 未闭合 (\d+)")  # 不锚行尾
# 行末追加的首轮三项，没有即 None。这段追加只写在 sources.md 的对账回执行里，脚本 stdout 从不输出，harness 只喂 stdout，所以全量运行里恒为 None；只对直接解析回执行有意义
_COVERAGE_FIRST_RE = re.compile(r"^COVERAGE: .* / 首轮 漏写 (\d+) 部分 (\d+) 失真 (\d+)$", re.M)
_WORDS_SR_RE = re.compile(r"^WORDS: 草稿 (\d+) / 上限 (\S+) / 余量 (-?\d+)$", re.M)  # WL 为 -（不计字数）时脚本不出字数行
_WORDS_OVER_RE = re.compile(r"^WORDS OVER: (?:草稿|成稿)超出上限 (\d+) 字$", re.M)
# (信号名, 行首标签)。计入 COUNTS 摘录/数字未命中的：NUMBER DRIFT、REF MISS、REF UNANCHORED、QUAL BARE NONE、QUAL BAD NONE；计入 COVERAGE 未闭合的见 _SR04_OPEN 与未登记的 COV CHANGED；
# QUAL WARN 是增量回执（INC=1）里 QUAL BARE NONE 的降级提示，两处都不计；coverage_cols_abort 是覆盖表 U 行列数不为 4 的 ABORT 行；
# 计入 Phase 4 出口放行的：FIRST MISSING、TIER MISMATCH；只提示的：MECH SHRUNK、COV NOFREEZE、MECH NONE（WORDS FIRST、MECH WORDS 是信息行）
_SR04_TAGS = (("excerpt_miss", "EXCERPT MISS"), ("number_miss", "NUMBER MISS"), ("url_unreg", "URL UNREG"),
              ("number_drift", "NUMBER DRIFT"), ("ref_miss", "REF MISS"), ("ref_unanchored", "REF UNANCHORED"),
              ("qual_bare_none", "QUAL BARE NONE"), ("qual_bad_none", "QUAL BAD NONE"), ("qual_warn", "QUAL WARN"),
              ("coverage_miss", "COVERAGE MISS"), ("landing_miss", "LANDING MISS"), ("landing_thin", "LANDING THIN"),
              ("landing_reused", "LANDING REUSED"), ("unresolved", "UNRESOLVED"),
              ("coverage_cols_abort", "ABORT: 覆盖表行列数不对"), ("first_missing", "FIRST MISSING"), ("mech_shrunk", "MECH SHRUNK"),
              ("cov_changed", "COV CHANGED"), ("cov_nofreeze", "COV NOFREEZE"), ("tier_mismatch", "TIER MISMATCH"), ("mech_none", "MECH NONE"))
_SR04_OPEN = ("coverage_miss", "landing_miss", "landing_thin", "landing_reused", "unresolved")  # 计入 COVERAGE 未闭合的五类明细行（另加未登记的 COV CHANGED）
_WORDS_FIRST_RE = re.compile(r"^WORDS FIRST: 首稿 (\d+)$", re.M)
_MECH_WORDS_RE = re.compile(r"^MECH WORDS: 首稿 (\d+) / 出口 (\d+)$", re.M)


def parse_sr04(out: str) -> dict:
    s, sig = {"verdict": "ABORT", "signals": {}}, {}
    s["signals"] = sig
    L = out.split("\n")
    for key, tag in _SR04_TAGS:
        sig[key] = [l for l in L if l.startswith(tag)]
    sig["abort"] = next((l for l in L if l.startswith("ABORT")), "")
    wf, mw = _WORDS_FIRST_RE.search(out), _MECH_WORDS_RE.search(out)
    sig["words_first"] = int(wf.group(1)) if wf else None
    sig["mech_words"] = {"first": int(mw.group(1)), "exit": int(mw.group(2))} if mw else None
    sig["cov_changed_open"] = [l for l in sig["cov_changed"] if "计入未闭合" in l]  # 登记了「覆盖表更正 U#」的 COV CHANGED 不计未闭合
    m, r, h = _COUNT_RE.search(out), re.search(r"REFS (\d+) / 在用 (\d+) / 锚点 (\d+)", out), re.search(r"REUSE HITS: (\d+)", out)
    cv, w, o = _COVERAGE_RE.search(out), _WORDS_SR_RE.search(out), _WORDS_OVER_RE.search(out)
    if not (m and r and h and cv):  # COVERAGE 行在第 3 段末，脚本中途 ABORT 时不出
        return s
    sig["counts"] = dict(zip(_COUNTS, map(int, m.groups())))
    sig["refs"], sig["inuse"], sig["anchor"] = (int(x) for x in r.groups())
    sig["reuse_hits"] = int(h.group(1))
    sig["coverage"] = dict(zip(_COVERAGE, map(int, cv.groups())))
    cf = _COVERAGE_FIRST_RE.search(out)
    sig["coverage_first"] = dict(zip(_COVERAGE_VERDICTS, map(int, cf.groups()))) if cf else None
    sig["words"] = {"draft": int(w.group(1)), "limit": w.group(2), "left": int(w.group(3))} if w else None
    sig["words_over"] = int(o.group(1)) if o else 0
    # 未闭合按条累计，应等于 _SR04_OPEN 五类明细行数之和
    sig["coverage_consistent"] = sig["coverage"]["open"] == sum(len(sig[k]) for k in _SR04_OPEN) + len(sig["cov_changed_open"])
    # NUMBER DRIFT、REF MISS、REF UNANCHORED、QUAL BARE NONE、QUAL BAD NONE 都计入 COUNTS 的未命中，由 counts 全 0 把关；
    # 判定三项终态须为 0（复判通过的行把判定改写成已覆盖；首轮数只是记录，不参与判定）；FIRST MISSING 与 TIER MISMATCH 计入 Phase 4 出口放行，
    # MECH SHRUNK、COV NOFREEZE 只提示；WORDS FIRST 只在 WL 不为 - 且 INC 为 0 时出，解析器不知道入参，是否应出由干净夹具的提示性信号与带断言的 mutation 把关
    ok = (not sig["excerpt_miss"] and not sig["number_miss"] and not sig["url_unreg"] and not sig["words_over"]
          and not sig["first_missing"] and not sig["tier_mismatch"]
          and all(v == 0 for v in sig["counts"].values()) and sig["refs"] == sig["inuse"] + sig["anchor"]
          and sig["coverage"]["open"] == 0 and all(sig["coverage"][k] == 0 for k in _COVERAGE_VERDICTS))
    s["verdict"] = "PASS" if ok else "FAIL"
    return s


_BASELINE_RE = re.compile(r"^BASELINE: (.+)/([^/]+) sha256 [0-9a-f]{12}（已在进度清单登记）$", re.M)  # 基线带所在目录：<R>/<文稿>
_WORDS_FP_RE = re.compile(r"^WORDS: 基线 (\d+) / 成稿 (\d+) / 上限 (\S+) / 余量 (-?\d+)$", re.M)
_PATCH_WORDS_RE = re.compile(r"^PATCH WORDS: 登记 (\d+) 行 / 受查 (\d+) 段 / 合计 (\d+) 字 / 未命中 (\d+) 段$", re.M)
PATCH_CAP = 800  # 补阙合计的封顶字数：字数界＝上限加补阙（最多按 800 计），超出 800 的部分不计入字数界（PATCH OVER 只提示这件事）
# (信号名, 行首标签)。THIN 只提示（登记格过短），不计入放行条件，该行照常查 NOT NEW 与 LOST，所以一行登记可同时报 THIN 与 NOT NEW 或 LOST；
# PATCH OVER 在合计大于 PATCH_CAP 时另出一行，只提示额度已封顶（不是放行条件，超界与否由 WORDS OVER 对字数界判）；PATCH NONE 出现时 PATCH WORDS 不出
_FP04_PATCH_TAGS = (("patch_lost", "PATCH LOST"), ("patch_thin", "PATCH THIN"), ("patch_not_new", "PATCH NOT NEW"),
                    ("patch_over", "PATCH OVER"), ("patch_none", "PATCH NONE"))
_FP04_BLOCK_TAGS = tuple((k, t) for k, t in _FP04_PATCH_TAGS if k not in ("patch_thin", "patch_over"))  # 进放行条件的三类（final-polish §4.3）；THIN 与 OVER 只提示
# 成稿结构三类：TEMPLATE HEADING 与 EMPTY SECTION 进放行条件，SECTION THIN 只提示；末行是三类的处数汇总
_FP04_STRUCT_TAGS = (("template_heading", "TEMPLATE HEADING: "), ("empty_section", "EMPTY SECTION: "), ("section_thin", "SECTION THIN: "))
_STRUCT_RE = re.compile(r"^== 模板标题 (\d+) 处 · 空节 (\d+) 处 · 过薄节 (\d+) 处 ==$", re.M)
# 密度提示行：长句（超过 60 个表意文字的句）a 句、全文 b 句、占比保留一位小数；开篇（首个二级标题之前的正文）c 句 d 字；首个 TIP 块 e 字。只提示，不计入放行
_DENSITY_RE = re.compile(r"^DENSITY: 长句 (\d+)/(\d+)（(\d+\.\d)%）开篇 (\d+) 句 (\d+) 字 TIP 块 (\d+) 字$", re.M)


def parse_fp04(out: str) -> dict:
    s, sig = {"verdict": "ABORT", "signals": {}}, {}
    s["signals"] = sig
    L = out.split("\n")
    # ABORT 只认行首：PATCH THIN、PATCH NOT NEW、PATCH LOST 行会把登记格的自由文本回显进 stdout，登记文字里的大写 ABORT 不算
    if any(l.startswith("ABORT") for l in L) or "== END ==" not in L:
        sig["abort"] = next((l for l in L if l.startswith("ABORT")), "输出缺 == END ==（疑似截断）")
        return s
    secs = _sections(out)
    b = _BASELINE_RE.search(out)
    sig["baseline"] = b.group(0) if b else next((l for l in L if l.startswith("BASELINE: ")), "")
    sig["baseline_dir"] = b.group(1) if b else ""
    sig["num_moved"] = [l for l in L if l.startswith("NUM MOVED")]
    sig["lost"] = secs.get("丢失（须为空）", [])
    sig["added"] = secs.get("新增（须为空）", [])
    f = re.search(r"== 频次变化 (\d+) 行", out)
    sig["freq_lines"] = int(f.group(1)) if f else None
    sig["fence"] = "OK" if "FENCE OK" in out else "DIFF"
    sig["refs"] = "RENUMBERED" if "REFS RENUMBERED" in out else ("OK" if "REFS OK" in out else "DIFF")
    sig["fig"] = "DIFF" if "FIG DIFF" in out else ("OK" if "FIG OK" in out else "N/A")
    fg = re.search(r"FIG OK（基线原图 (\d+) 张、署名 (\d+) 条）", out)
    sig["fig_counts"] = [int(fg.group(1)), int(fg.group(2))] if fg else None
    sig["fig_chapter_only"] = "FIG CHAPTER ONLY" in out
    sig["hedge_drop"] = [l for l in L if l.startswith("HEDGE DROP")]
    iv = re.search(r"INV (PASS|FAIL)（丢失 (\d+) / 新增 (\d+)）", out)
    sig["inv"] = list(iv.groups()) if iv else None
    fw = re.search(r"FORBIDDEN WORDS DETECTED: (\d+) 处违规", out)
    # 违规词与裸露标签的各形态（含整行粗体、__词__、无编号小标题、句首标签成串、短标签成列）都计入这一行的处数，形态明细只在 forbidden.hits
    sig["forbidden"] = int(fw.group(1)) if fw else (0 if "CLEAN PROSE OK" in out else None)
    w, o = _WORDS_FP_RE.search(out), _WORDS_OVER_RE.search(out)
    sig["words"] = {"base": int(w.group(1)), "final": int(w.group(2)), "limit": w.group(3), "left": int(w.group(4))} if w else None
    sig["words_over"] = int(o.group(1)) if o else 0
    for key, tag in _FP04_PATCH_TAGS + _FP04_STRUCT_TAGS:
        sig[key] = [l for l in L if l.startswith(tag)]
    st = _STRUCT_RE.search(out)
    sig["struct"] = [int(x) for x in st.groups()] if st else None  # 汇总行应等于三类明细行数，干净夹具上由提示性信号核对
    # DENSITY 只提示，不进放行条件；占比须是 a/b 的百分比保留一位小数（差容半个单位，容掉 awk 与 Python 浮点末位的差；b 为 0 时占比记 0.0）
    dn = _DENSITY_RE.search(out)
    sig["density"] = None
    sig["density_consistent"] = False
    if dn:
        a, b, pc, c, d, e = dn.groups()
        a, b = int(a), int(b)
        sig["density"] = {"long": a, "sent": b, "pct": pc, "open_sent": int(c), "open_chars": int(d), "tip_chars": int(e)}
        sig["density_consistent"] = abs(float(pc) - (100 * a / b if b else 0)) < 0.05 + 1e-9
    pw = _PATCH_WORDS_RE.search(out)
    sig["patch_words"] = dict(zip(("rows", "frags", "total", "miss"), map(int, pw.groups()))) if pw else None  # 纪要无登记行或 PATCH NONE 时不出
    # 只因补阙超出的照常出闸（final-polish §5.3）：首轮（基线目录 draft）超出不多于 PATCH WORDS 的合计即算补阙超出，合计最多按 PATCH_CAP 计；
    # 回 Phase 4 重跑（基线目录 draft-r<n>）时已登记补阙已在基线内、WL 填的就是字数界，报出 WORDS OVER 即 FAIL
    sig["over_is_patch"] = (sig["baseline_dir"] == "draft"
                            and 0 < sig["words_over"] <= min((sig["patch_words"] or {}).get("total", 0), PATCH_CAP))
    ok = (sig["baseline_dir"] != "" and not sig["num_moved"] and sig["inv"] is not None and sig["inv"][0] == "PASS"
          and sig["fence"] == "OK" and sig["refs"] == "OK" and sig["fig"] == "OK" and not sig["hedge_drop"]
          and sig["forbidden"] == 0 and not any(sig[k] for k, _ in _FP04_BLOCK_TAGS)
          and not sig["template_heading"] and not sig["empty_section"]
          and (not sig["words_over"] or sig["over_is_patch"]))
    s["verdict"] = "PASS" if ok else "FAIL"
    return s


def parse_fp05(out: str) -> dict:
    s, sig = {"verdict": "ABORT", "signals": {}}, {}
    s["signals"] = sig
    a, m = re.search(r"ANCHOR LINKS: (\d+)", out), re.search(r"ANCHOR MISS COUNT: (\d+)", out)
    if not (a and m):
        return s
    sig["links"], sig["miss"] = int(a.group(1)), int(m.group(1))
    sig["miss_items"] = [l for l in out.split("\n") if l.startswith("ANCHOR MISS: ")]
    s["verdict"] = "PASS" if sig["miss"] == 0 else "FAIL"
    return s


def parse_fp06(out: str) -> dict:
    s, sig = {"verdict": "ABORT", "signals": {}}, {}
    s["signals"] = sig
    c = re.search(r"INBOUND LINES: (\d+) · ANCHORS: (\d+)", out)
    if not c:
        return s
    sig["inbound"], sig["anchors"] = int(c.group(1)), int(c.group(2))
    sig["stale"] = [l for l in out.split("\n") if l.startswith("STALE INBOUND ")]
    s["verdict"] = "PASS" if not sig["stale"] else "FAIL"
    return s


def parse_fp07(out: str) -> dict:
    s, sig = {"verdict": "ABORT", "signals": {}}, {}
    s["signals"] = sig
    if "ABORT" in out or "== END ==" not in out:
        sig["abort"] = next((l for l in out.split("\n") if "ABORT" in l), "输出缺 == END ==（疑似截断）")
        return s
    m = re.search(r"open (\d+) 行 · listen (\d+) 行", out)
    if not m:
        return s
    sig["open"], sig["listen"] = int(m.group(1)), int(m.group(2))
    cand = _sections(out).get("视觉依赖候选（逐条确认同段已用文字说出结论）", [])
    sig["candidates"] = [l for l in cand if l != "（无）"]
    sig["none_reported"] = "（无）" in cand
    sig["warn"] = [l for l in out.split("\n") if l.startswith("WARN")]
    # 生成器：跑到 == END == 且无 WARN 即视为完成，内容由 asserts 判；WARN（未闭合折叠块）判 FAIL
    s["verdict"] = "FAIL" if sig["warn"] else "PASS"
    return s


def parse_fp08(out: str) -> dict:
    s, sig = {"verdict": "ABORT", "signals": {}}, {}
    s["signals"] = sig
    if "ABORT" in out or "== END ==" not in out:
        sig["abort"] = next((l for l in out.split("\n") if "ABORT" in l), "输出缺 == END ==（疑似截断）")
        return s
    secs = _sections(out)
    sig["quote_miss"] = secs.get("摘引未命中（该答不通过）", [])
    sig["outside_term"] = secs.get("文档外术语候选（逐个确认）", [])
    sig["verbatim"] = secs.get("照读句（不计入覆盖）", [])
    ok = not (sig["quote_miss"] or sig["outside_term"] or sig["verbatim"])
    s["verdict"] = "PASS" if ok else "FAIL"
    return s


_PRECHECK_RE = re.compile(r"^PRE-CHECK: 扫描 (\d+) 行 · 缩写 (\d+) · 行话 (\d+) · 无正文段 (\d+) · 折叠块机制词 (\d+) · 候选合计 (\d+) "
                          r"· 自测答案块放行 (\d+)$", re.M)  # (c) 的汇总项：图片、表格、代码之后没有正文段（去零宽字符与 HTML 标签后仍不足 6 个表意文字或 3 个 ASCII 词的行不算）
_PRECHECK_KEYS = ("lines", "abbr", "jargon", "no_bridge", "fold_key", "total", "answer_blocks")
_FP09_TAGS = (("abbr", "ABBR: "), ("jargon", "JARGON: "), ("no_bridge", "NO BRIDGE: "), ("fold_key", "FOLD KEY: "))


def parse_fp09(out: str) -> dict:
    s, sig = {"verdict": "ABORT", "signals": {}}, {}
    s["signals"] = sig
    L = out.split("\n")
    # ABORT 只认行首：成稿里的大写词 ABORT 会出现在「ABBR: 行 n: ABORT」这类候选行里
    if any(l.startswith("ABORT") for l in L) or "== END ==" not in L:
        sig["abort"] = next((l for l in L if l.startswith("ABORT")), "输出缺 == END ==（疑似截断）")
        return s
    m = _PRECHECK_RE.search(out)
    if not m:
        sig["abort"] = "缺 PRE-CHECK 汇总行"
        return s
    c = sig["counts"] = dict(zip(_PRECHECK_KEYS, map(int, m.groups())))
    for key, tag in _FP09_TAGS:
        sig[key + "_items"] = [l[len(tag):] for l in L if l.startswith(tag) and l != tag + "（无）"]
    sig["warn"] = [l for l in L if l.startswith("WARN")]
    # 汇总行与明细应自洽：各项计数等于该节候选行数，候选合计等于四项之和
    sig["consistent"] = (all(c[k] == len(sig[k + "_items"]) for k, _ in _FP09_TAGS)
                         and c["total"] == sum(c[k] for k, _ in _FP09_TAGS))
    # 放行：跑到 == END ==、候选合计为 0；WARN（代码围栏未闭合，其后三项未检）或残留候选行同样不放行
    ok = c["total"] == 0 and not sig["warn"] and not any(sig[k + "_items"] for k, _ in _FP09_TAGS)
    s["verdict"] = "PASS" if ok else "FAIL"
    return s


PARSERS = {"SR-01": parse_sr01, "SR-03": parse_sr03, "SR-04": parse_sr04, "FP-04": parse_fp04, "FP-05": parse_fp05,
           "FP-06": parse_fp06, "FP-07": parse_fp07, "FP-08": parse_fp08, "FP-09": parse_fp09}
# 干净夹具上「全绿」之外还应成立的条件（提示性信号）
ADVISORY_CLEAN = {"SR-01": lambda p: p["signals"].get("unit_miss_items") == [] and not p["signals"].get("cov_diff"),
                  "SR-04": lambda p: (p["signals"].get("reuse_hits") == 0 and p["signals"].get("words") is not None
                                      and p["signals"].get("coverage_consistent") is True
                                      and p["signals"].get("words_first") is not None and p["signals"].get("mech_words") is not None
                                      and not p["signals"].get("mech_shrunk") and not p["signals"].get("cov_changed")
                                      and not p["signals"].get("cov_nofreeze")),
                  "FP-07": lambda p: p["signals"].get("none_reported") is True,
                  "FP-09": lambda p: p["signals"].get("consistent") is True,
                  "FP-04": lambda p: ((p["signals"].get("freq_lines") or 0) == 0 and p["signals"].get("words") is not None
                                      and p["signals"].get("density") is not None and p["signals"].get("density_consistent") is True
                                      and not p["signals"].get("patch_thin") and p["signals"].get("struct") == [0, 0, 0]
                                      and (p["signals"].get("patch_words") or {}).get("miss", 0) == len(p["signals"].get("patch_lost", [])))}

# ------------------------------------------------------------------ 工具链与运行
def make_shim(root: Path, awk: str) -> Path:
    """按需建 shim 子目录：<root>/sed 放 sed → gsed（装了才有），<root>/awk 放 awk → --awk 指定的可执行文件（不是默认的才有）。"""
    for name, target in (("sed", GSED), ("awk", awk if awk != AWK_BSD else "")):
        if target:
            (root / name).mkdir(parents=True, exist_ok=True)
            (root / name / name).symlink_to(target)
    return root


def pinned_path(shim: Path, toolchain: str) -> str:
    """钉给脚本的 PATH：换了 awk 时两条 sed 工具链都前置 <shim>/awk，GNU sed 对照另加 <shim>/sed（分开放，BSD 一侧不会连带换掉 sed）。"""
    pre = [str(shim / "awk")] if (shim / "awk").is_dir() else []
    pre += [str(shim / "sed")] if toolchain == "gsed" and (shim / "sed").is_dir() else []
    return ":".join(pre + [PATH_BASE])


def toolchain_info(shim: Path, awk: str) -> dict:
    def ver(cmd):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
            return (r.stdout or r.stderr).strip().split("\n")[0][:120]
        except Exception as exc:  # noqa: BLE001
            return f"unavailable ({exc.__class__.__name__})"
    r = subprocess.run([awk, "--version"], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    awk_ver = (r.stdout or r.stderr).strip().split("\n")[0][:120] if r.returncode == 0 else ""
    if not awk_ver:  # 老构建的 mawk 不认 --version，只认 -W version
        awk_ver = ver([awk, "-W", "version"])
    path = pinned_path(shim, "bsd")
    resolved = {}
    for tool in ("grep", "sed", "awk", "comm", "sort", "tr", "cut", "head", "tail", "diff", "shasum", "wc", "tee"):
        r = subprocess.run([BASH, "-c", f"command -v {tool}"], env={"PATH": path}, capture_output=True, text=True)
        resolved[tool] = r.stdout.strip()
    return {"bash": ver([BASH, "--version"]), "grep": ver([GREP, "--version"]), "sed": f"BSD sed {resolved['sed']}（无 --version；宿主侧绝对路径 {SED}）",
            "awk": awk_ver, "awk_path": awk, "gsed": ver([GSED, "--version"]) if GSED and Path(GSED).exists() else "未安装",
            "gsed_shim": str(shim / "sed") if (shim / "sed").is_dir() else "", "awk_shim": str(shim / "awk") if (shim / "awk").is_dir() else "",
            "path_bsd": path, "path_gsed": pinned_path(shim, "gsed"),
            "resolved_under_pinned_path": resolved, "macos": platform.mac_ver()[0], "python": platform.python_version()}


def make_env(ws: Path, gl: dict, toolchain: str, shim: Path) -> dict:
    env = {"PATH": pinned_path(shim, toolchain), "HOME": str(ws / "_home")}
    env.update({k: str(v) for k, v in gl.items()})
    return env


def run_script(path: Path, ws: Path, env: dict, timeout: int = RUN_TIMEOUT) -> dict:
    try:
        r = subprocess.run([BASH, str(path)], cwd=str(ws), env=env, capture_output=True, stdin=subprocess.DEVNULL,
                           timeout=timeout)
        out = r.stdout.decode("utf-8", errors="replace")
        err = r.stderr.decode("utf-8", errors="replace")
        return {"rc": r.returncode, "stdout": out, "stderr": err, "timeout": False}
    except subprocess.TimeoutExpired as exc:
        return {"rc": -1, "stdout": (exc.stdout or b"").decode("utf-8", errors="replace"),
                "stderr": (exc.stderr or b"").decode("utf-8", errors="replace"), "timeout": True}


# ------------------------------------------------------------------ mutation 应用
def _inside(ws: Path, rel: str) -> Path:
    p = (ws / rel).resolve()
    if ws.resolve() not in p.parents and p != ws.resolve():
        raise MutationError(f"路径越界：{rel}")
    return p


def _read(ws: Path, rel: str) -> str:
    p = _inside(ws, rel)
    if not p.is_file():
        raise MutationError(f"文件不存在：{rel}")
    return p.read_text(encoding="utf-8")


def apply_ops(ws: Path, m: dict, script_text: str) -> str:
    for op in m.get("ops", []):
        kind = op["op"]
        if kind == "replace":
            text = _read(ws, op["file"])
            n, want = text.count(op["old"]), op.get("count", 1)
            if n != want:
                raise MutationError(f"{op['file']} 中待替换文本出现 {n} 次（期望 {want}）：{op['old'][:60]!r}")
            if op["old"] == op["new"]:
                raise MutationError(f"{op['file']} 的 replace 新旧文本相同")
            _inside(ws, op["file"]).write_text(text.replace(op["old"], op["new"]), encoding="utf-8")
        elif kind == "append":
            p = _inside(ws, op["file"])
            _read(ws, op["file"])
            p.write_text(p.read_text(encoding="utf-8") + op["text"], encoding="utf-8")
        elif kind == "write":
            p = _inside(ws, op["file"])
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(op["content"], encoding="utf-8")
        elif kind == "delete":
            p = _inside(ws, op["file"])
            if not p.exists():
                raise MutationError(f"待删除文件不存在：{op['file']}")
            p.unlink()
        elif kind == "truncate_at":
            text = _read(ws, op["file"])
            lines = text.split("\n")
            cut = next((i for i, l in enumerate(lines) if op["marker"] in l), None)
            if cut is None:
                raise MutationError(f"{op['file']} 找不到截断标记 {op['marker']!r}")
            _inside(ws, op["file"]).write_text("\n".join(lines[:cut]), encoding="utf-8")
        elif kind == "copy":
            shutil.copyfile(_inside(ws, op["from"]), _inside(ws, op["to"]))
        elif kind == "crlf":
            text = _read(ws, op["file"])
            _inside(ws, op["file"]).write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
        elif kind == "script_replace":
            if script_text.count(op["old"]) != 1:
                raise MutationError(f"脚本中待替换文本出现次数≠1：{op['old'][:60]!r}")
            script_text = script_text.replace(op["old"], op["new"])
        else:
            raise MutationError(f"未知 op：{kind}")
    return script_text


def check_asserts(asserts: list, stdout: str, ws: Path) -> dict:
    rows, ok = [], True
    for a in asserts or []:
        if "file_has" in a:
            rel, needle = a["file_has"]
            hit = _inside(ws, rel).is_file() and needle in _inside(ws, rel).read_text(encoding="utf-8")
            desc = f"{rel} 含 {needle[:40]!r}"
        elif "file_lacks" in a:
            rel, needle = a["file_lacks"]
            hit = not (_inside(ws, rel).is_file() and needle in _inside(ws, rel).read_text(encoding="utf-8"))
            desc = f"{rel} 不含 {needle[:40]!r}"
        elif "file_absent" in a:
            hit = not _inside(ws, a["file_absent"]).exists()
            desc = f"{a['file_absent']} 不存在"
        elif "stdout_has" in a:
            hit = re.search(a["stdout_has"], stdout, re.M) is not None
            desc = f"stdout 匹配 {a['stdout_has'][:40]!r}"
        elif "stdout_lacks" in a:
            hit = re.search(a["stdout_lacks"], stdout, re.M) is None
            desc = f"stdout 不匹配 {a['stdout_lacks'][:40]!r}"
        elif "file_empty" in a:
            fp = _inside(ws, a["file_empty"])
            hit = fp.is_file() and fp.stat().st_size == 0
            desc = f"{a['file_empty']} 为空文件"
        else:
            raise MutationError(f"未知 assert：{a}")
        ok = ok and hit
        rows.append({"assert": desc, "holds": hit})
    return {"all_ok": ok, "rows": rows}


def evaluate(m: dict, parsed: dict, stdout: str, ws: Path) -> dict:
    cls, expect, verdict = m.get("class", "basic"), m.get("expect", "flag"), parsed["verdict"]
    hit = bool(re.search(m["signal"], stdout, re.M)) if m.get("signal") else False
    asserts = check_asserts(m.get("asserts", []), stdout, ws)
    if expect == "assert":
        outcome = "ok" if asserts["all_ok"] else "assert_fail"
    elif cls == "benign":  # 干净变体可另带 asserts（如 FP-09 的放行计数），不成立同记误报：该变体没被按预期处理
        outcome = "ok" if (verdict == "PASS" and not hit and asserts["all_ok"]) else "false_alarm"
    elif cls == "usage":
        outcome = {"ABORT": "abort", "FAIL": "misjudge", "PASS": "silent_pass"}[verdict]
    else:
        outcome = "caught" if (verdict == "FAIL" or hit) else ("abort" if verdict == "ABORT" else "silent_pass")
    return {"outcome": outcome, "signal_hit": hit, "asserts": asserts}


def pct(a: int, b: int) -> str:
    return f"{a / b:.0%}" if b else "无应报项"


def clip(text: str, n: int) -> str:
    text = text.rstrip("\n")
    return text if len(text) <= n else text[:n] + f"…（截断，共 {len(text)} 字符）"


KEY_LINES = {
    "SR-01": r"^(?![0-9a-f]{40})(?!==)", "SR-03": r".",
    "SR-04": r"MISS|DRIFT|UNREG|UNANCHORED|UNRESOLVED|COUNTS|COVERAGE|QUAL|LANDING|^WORDS|^ABORT|REFS|REUSE|^MECH|^COV|^TIER|^FIRST",
    "FP-04": r"BASELINE|NUM MOVED|INV |FENCE|REFS|FIG|HEDGE|FORBIDDEN|CLEAN|^WORDS|^PATCH|== END|ABORT|^TEMPLATE|^EMPTY|^SECTION|== 模板|^DENSITY",
    "FP-05": r"ANCHOR",
    "FP-06": r"STALE|INBOUND", "FP-07": r"^open |^WARN|^[0-9]+:|（无）|== END|ABORT",
    "FP-08": r"CHECKED|EMPTY|NO QUOTE|QUOTE MISS|OUTSIDE TERM|VERBATIM|== END|ABORT",
    "FP-09": r"PRE-CHECK|ABBR|JARGON|NO BRIDGE|FOLD KEY|^WARN|== END|^ABORT",
}


def snippet(script: str, stdout: str, stderr: str, limit: int = 240) -> str:
    """挑出带标签的关键行拼成一句；stderr 非空时附首行。"""
    pat = KEY_LINES.get(script, r".")
    rows = [l.strip() for l in stdout.split("\n") if l.strip() and re.search(pat, l.strip())]
    text = " ⏎ ".join(rows)
    if len(text) > limit:
        text = text[:limit] + "…"
    err = next((l for l in stderr.split("\n") if l.strip()), "")
    if err:
        text += f" ｜stderr: {err.strip()[:120]}"
    return text or "（stdout 为空）"


def evidence_text(r: dict) -> str:
    rows = r.get("evidence") or []
    if not rows:
        return ""
    return "证据：" + "；".join(f"{x['assert']}（{'成立' if x['holds'] else '不成立'}）" for x in rows) + "。"


# ------------------------------------------------------------------ 抽取：定位键 = 文件 + 所在小节标题 + 小节内代码围栏序号
# subs 元组：(围栏正文内以该前缀起头的唯一一行, [(占位符原文, 替换文本), ...])。行号会随编辑漂移，不作定位依据。
SPECS = [
    dict(id="SR-01", file="source-reading.md", heading="2. 通读与快照", fence=1, executable=True,
         purpose="通读门禁：转快照、取单元、覆盖表对账、去向、UNIT MISS、收尾标记、sha256",
         subs=[("L=<lab 目录>; T=", [
             ("<lab 目录>", '"$GL_L"'),
             ("<md|html|tex|repo|list>", '"$GL_T"'),
             ("<原件或仓库根；list 留空>", '"$GL_R"'),
             (r"<收尾标记：</html>、\end{document} 或末单元名>", '"$GL_E"')])]),
    dict(id="SR-03", file="source-reading.md", heading="6. 何时停", fence=1, executable=True,
         purpose="登记检查：探针置顶、缺口单预算与上限、信源表用法、私有词",
         subs=[("L=<lab 目录>; C=8", [("<lab 目录>", '"$GL_L"')])]),
    dict(id="SR-04", file="source-reading.md", heading="9. 源稿对账", fence=1, executable=True,
         purpose="源稿对账：候选句、草稿字数、摘录命中与数字、限定与参考号锚点、COUNTS、URL 登记、参考条目数、覆盖对账（含类型行、落点摘引过短与复用）、同语种复用",
         subs=[("L=<lab 目录>; F=", [("<lab 目录>", '"$GL_L"'), ("<docs 下精读笔记>", '"$GL_F"'),
                                  ("<字数上限：用户给定的数值，未给定时按材料类型，论文类填 10000、其余填 6000；对《机制映射报告》填 ->", '"$GL_WL"'),
                                  ("<default|user>", '"$GL_WLS"'), ("<0|1>", '"$GL_INC"')])]),
    dict(id="SR-05", file="browser-hygiene.md", heading="11. 浏览器使用纪律", fence=1, executable=False,
         purpose="无头抓取启动脚本：占位值校验、后台起 Chrome、把 PID 与 user-data-dir 登记进 browsers.md",
         reason="任务约束：浏览器相关脚本不执行",
         subs=[("L=<lab 目录绝对路径>; C=", [
             ("<lab 目录绝对路径>", '"$GL_L"'), ("<Chrome 可执行文件>", "$GL_CHROME"), ("<URL>", "$GL_URL"), ("<n>", "${GL_N}")])]),
    dict(id="SR-06", file="browser-hygiene.md", heading="11. 浏览器使用纪律", fence=2, executable=False,
         purpose="浏览器终扫与孤儿进程回收",
         reason="任务约束：含 pkill/kill -KILL/rm -f，只抽取与语法检查，不执行",
         subs=[("L=<lab 目录绝对路径>; D=", [("<lab 目录绝对路径>", '"$GL_L"')])]),
    dict(id="FP-04", file="final-polish.md", heading="4.1 不变量、代码块、参考条目与限定词", fence=1, executable=True,
         purpose="保真核对：不变量、代码块、参考条目、原图、限定词、违规词与裸露字段、成稿字数、补阙登记行（丢失、非新增、超 800、零登记；过短只提示）",
         subs=[("L=<lab 目录绝对路径>; S=", [("<lab 目录绝对路径>", '"$GL_L"'), ("<文稿文件名>.md", '"$GL_S"'),
                                                  ("<docs 下成稿绝对路径>", '"$GL_F"'),
                                                  ("<字数上限：用户给定的数值，未给定时按材料类型，论文类填 10000、其余填 6000；对《机制映射报告》填 ->", '"$GL_WL"'),
                                                  ("<基线所在目录名：首轮填 draft，按 §5.3 回 Phase 4 重拍后填该轮的 draft-r<n>>", '"$GL_R"')])]),
    dict(id="FP-05", file="final-polish.md", heading="4.2 锚点", fence=1, executable=True,
         purpose="锚点：出站锚链接对近似 GitHub slug",
         subs=[("F=<docs 下成稿绝对路径>", [("<docs 下成稿绝对路径>", '"$GL_F"')])]),
    dict(id="FP-06", file="final-polish.md", heading="4.4 入站引用全量扫描（整篇重写 / 重排编号时）", fence=1, executable=True,
         purpose="入站引用全量扫描：短名 §N 指针对账",
         subs=[("D=<项目 docs 根>", [("<项目 docs 根>", '"$GL_D"')]),
               ("F=<被重写/重排编号的笔记路径>", [("<被重写/重排编号的笔记路径>", '"$GL_F"')]),
               ("B=<笔记短名>", [("<笔记短名>", '"$GL_B"')])]),
    dict(id="FP-07", file="final-polish.md", heading="5.2 外行四测施测", fence=1, executable=True,
         purpose="生成器：开卷稿、听稿、视觉依赖候选",
         subs=[("L=<lab 目录绝对路径>; F=", [("<lab 目录绝对路径>", '"$GL_L"'), ("<docs 下成稿绝对路径>", '"$GL_F"')])]),
    dict(id="FP-08", file="final-polish.md", heading="5.2 外行四测施测", fence=2, executable=True,
         purpose="判分检查：摘引命中、文档外术语、照读句",
         subs=[("O=<lab 目录绝对路径>/polish/lay", [("<lab 目录绝对路径>", '"$GL_L"')]),
               ("A=<本份作答文件>; Q=", [("<本份作答文件>", '"$GL_A"')])]),
    dict(id="FP-09", file="final-polish.md", heading="5.2 外行四测施测", fence=3, executable=True,
         purpose="派发前确定性预检：首现缩写、行话词、视觉依赖（图片、表格、代码之后无正文段）、折叠块内机制词",
         subs=[("F=<docs 下成稿绝对路径>", [("<docs 下成稿绝对路径>", '"$GL_F"')])]),
]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_ATX = re.compile(r"^ {0,3}#{1,6}(?:[ \t]+|$)")


def norm_heading(text: str) -> str:
    """ATX 标题文字归一：去掉闭合井号与首尾空白，内部空白压成一个空格；不区分标题层级。"""
    text = re.sub(r"[ \t]+#+[ \t]*$", "", text.strip())
    return re.sub(r"\s+", " ", text).strip()


def scan_fences(lines: list) -> list:
    """按 CommonMark 围栏规则列出文件里全部代码围栏（不区分语言），标出所在标题与在该小节内的序号。

    所在小节取围栏之前最近的一个 ATX 标题；序号从 1 起，遇到下一个标题（任意层级）重新计数。

    只认行首缩进不超过 3 个空格的围栏与 ATX 标题，围栏内的行不当标题；收尾围栏须与开头同字符、不短于开头、不带信息串。
    未闭合的围栏按 CommonMark 延伸到文件末尾，记 closed=False。
    """
    fences, cur, ordinal = [], None, 0
    heading = heading_line = ""
    for no, ln in enumerate(lines, 1):
        m = _FENCE_OPEN.match(ln)
        if cur is not None:
            if m and m.group(1)[0] == cur["char"] and len(m.group(1)) >= cur["len"] and not m.group(2).strip():
                cur["end"], cur["closed"] = no, True
                fences.append(cur)
                cur = None
            else:
                cur["body"].append(ln)
            continue
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            ordinal += 1
            cur = {"char": m.group(1)[0], "len": len(m.group(1)), "lang": m.group(2).strip().split(" ")[0], "start": no,
                   "end": None, "closed": False, "heading": heading, "heading_line": heading_line,
                   "ordinal": ordinal, "body": []}
            continue
        if _ATX.match(ln):
            heading, heading_line, ordinal = norm_heading(ln.lstrip("#")), ln, 0
    if cur is not None:
        fences.append(cur)
    return fences


def read_fences(path: Path) -> list:
    return scan_fences(path.read_text(encoding="utf-8").split("\n"))


def inventory(rel: str, fences: list, ids: dict = None) -> str:
    """把一个文件的围栏列成定位键清单；定位失败的报错与 --list-fences 共用。ids 把定位键映射到脚本 ID。"""
    ids = ids or {}
    if not fences:
        return f"{rel} 里没有代码围栏。"
    rows = [f"{rel} 的代码围栏（序号在各自小节内从 1 起）："]
    for f in fences:
        tag = ids.get((rel, f["heading"], f["ordinal"]))
        rows.append(f"  「{f['heading'] or '（首个标题之前）'}」#{f['ordinal']}  lang={f['lang'] or '无'}  "
                    f"行 {f['start']}-{f['end'] or '未闭合'}" + (f"  [{tag}]" if tag else ""))
    return "\n".join(rows)


class ExtractError(Exception):
    """某一段脚本定位或抽取失败。"""


def locate(spec: dict, cache: dict, repo: Path) -> tuple:
    """按定位键找出围栏；找不到、找到多处、未闭合或语言不符都报错。cache 按文件缓存扫描结果。"""
    rel = "references/" + spec["file"]
    src = repo / rel
    if not src.is_file():
        raise ExtractError(f"{spec['id']}：找不到 {rel}")
    if rel not in cache:
        cache[rel] = read_fences(src)
    fences = cache[rel]
    want = norm_heading(spec["heading"])
    hits = [f for f in fences if f["heading"] == want and f["ordinal"] == spec["fence"]]
    if not hits:
        raise ExtractError(f"{spec['id']}：{rel} 里没有定位键「{want}」下第 {spec['fence']} 个代码围栏。\n{inventory(rel, fences)}")
    if len(hits) > 1:
        raise ExtractError(f"{spec['id']}：定位键「{want}」下第 {spec['fence']} 个代码围栏在 {rel} 里有 {len(hits)} 处：标题文字重复，"
                           f"定位键无法唯一指向一段，给重复的小节改成不重复的标题。\n{inventory(rel, fences)}")
    fence = hits[0]
    if not fence["closed"]:
        raise ExtractError(f"{spec['id']}：{rel} 第 {fence['start']} 行的围栏未闭合")
    if fence["lang"] != spec.get("lang", "bash"):
        raise ExtractError(f"{spec['id']}：定位到的围栏语言是 {fence['lang']!r}，期望 {spec.get('lang', 'bash')!r}")
    return src, fence


def bash_n(text: str, label: str) -> dict:
    """只做语法检查（bash -n），不执行。"""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "check.sh"
        p.write_bytes(text.encode("utf-8"))
        res = subprocess.run([BASH, "-n", str(p)], capture_output=True, text=True, timeout=30)
    return {"label": label, "ok": res.returncode == 0, "stderr": res.stderr.strip()[:400]}


def extract_one(spec: dict, src: Path, fence: dict) -> dict:
    """抽出一段围栏：替换占位行、做 bash -n 语法检查，返回 index.json 的一条记录（_emitted 是围栏正文）。"""
    sid = spec["id"]
    body = list(fence["body"])
    raw_body = "\n".join(body) + "\n"
    subs_done = []
    for prefix, pairs in spec["subs"]:
        idx = [i for i, line in enumerate(body) if line.startswith(prefix)]
        if len(idx) != 1:
            raise ExtractError(f"{sid}：围栏内以 {prefix!r} 起头的行有 {len(idx)} 行（期望 1 行）")
        original = body[idx[0]]
        new_line = original
        for placeholder, replacement in pairs:
            if new_line.count(placeholder) != 1:
                raise ExtractError(f"{sid}：{original!r} 中占位符 {placeholder!r} 出现次数≠1")
            new_line = new_line.replace(placeholder, replacement)
        value_part = new_line.split(" #", 1)[0]
        if "<" in value_part:
            raise ExtractError(f"{sid}：替换后值区仍含尖括号：{value_part!r}")
        body[idx[0]] = new_line
        subs_done.append({"line": fence["start"] + 1 + idx[0], "offset": idx[0], "prefix": prefix,
                          "placeholders": [p for p, _ in pairs], "before": original, "after": new_line})
    emitted = "\n".join(body) + "\n"
    heredoc = body[0] == "bash <<'SH'"
    if heredoc != spec.get("heredoc", True) or (heredoc and body[-1] != "SH"):
        raise ExtractError(f"{sid}：围栏形态与预期不符（heredoc={heredoc}）")
    inner = ("\n".join(body[1:-1]) if heredoc else "\n".join(body)) + "\n"
    checks = [bash_n(emitted, "outer"), bash_n(inner, "inner")]
    if not spec["executable"] and not any(k in inner for k in ("pkill", "kill ", "rm -f")) and sid != "SR-05":
        print(f"WARN: {sid} 标记为不执行但未检出 kill/pkill/rm -f", file=sys.stderr)
    return {
        "id": sid, "file": "references/" + spec["file"], "heading": fence["heading_line"],
        "key": {"file": spec["file"], "heading": fence["heading"], "fence": fence["ordinal"], "lang": fence["lang"]},
        "fence_lines": [fence["start"], fence["end"]], "purpose": spec["purpose"], "executable": spec["executable"],
        "reason": spec.get("reason", ""), "shell_keywords_static": sorted(set(re.findall(r"\b(?:pkill|kill|rm)\b", inner))),
        "body_lines": len(body), "raw_body_sha256": sha256_bytes(raw_body.encode("utf-8")),
        "emitted_sha256": sha256_bytes(emitted.encode("utf-8")), "source_file_sha256": sha256_bytes(src.read_bytes()),
        "substitutions": subs_done, "bash_n": checks, "_emitted": emitted,
    }


def git_head(repo: Path) -> str:
    """只读取短提交号；取不到记 unknown。"""
    try:
        r = subprocess.run(["/usr/bin/git", "-C", str(repo), "rev-parse", "--short", "HEAD"], capture_output=True,
                           text=True, timeout=20)
        return r.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"unknown ({exc.__class__.__name__})"


def cmd_extract(args) -> int:
    repo, out = args.repo, args.out
    ids = {("references/" + s["file"], norm_heading(s["heading"]), s["fence"]): s["id"] for s in SPECS}
    if args.list_fences:
        for src in sorted((repo / "references").glob("*.md")):
            print(inventory("references/" + src.name, read_fences(src), ids) + "\n")
        return 0
    cache, entries, errors = {}, [], []
    for spec in SPECS:
        try:
            src, fence = locate(spec, cache, repo)
            entries.append(extract_one(spec, src, fence))
        except ExtractError as exc:
            errors.append(str(exc))
    if errors:
        for e in errors:
            print(f"ABORT: {e}", file=sys.stderr)
        print(f"ABORT: {len(errors)}/{len(SPECS)} 段定位或抽取失败，未写入任何产物。用 extract --list-fences 列出现有围栏的定位键，"
              f"核对后改本文件的 SPECS。", file=sys.stderr)
        return 1
    out.mkdir(parents=True, exist_ok=True)
    for e in entries:
        path = out / f"{e['id']}.sh"
        path.write_text(e.pop("_emitted"), encoding="utf-8")
        e["path"] = str(path)
    index = {"generated_at": datetime.now().astimezone().isoformat(timespec="seconds"), "repo": str(repo),
             "repo_head": git_head(repo),
             "locator": "文件 + 所在小节标题 + 小节内代码围栏序号（fence_lines 只作记录，行号会漂移）", "scripts": entries}
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for e in entries:
        k = e["key"]
        print(f"{e['id']}  {e['file']}:{e['fence_lines'][0]}-{e['fence_lines'][1]}  「{k['heading']}」#{k['fence']}  "
              f"executable={e['executable']}  subs={len(e['substitutions'])}  "
              f"bash_n={'ok' if all(c['ok'] for c in e['bash_n']) else 'FAIL'}")
    broken = [e["id"] for e in entries if not all(c["ok"] for c in e["bash_n"])]
    print(f"写入 {out / 'index.json'}：脚本 {len(entries)}/{len(SPECS)}；bash -n 未通过 {len(broken)} 段"
          f"{'（' + '、'.join(broken) + '）' if broken else ''}")
    return 0


# ------------------------------------------------------------------ 生成器（evals/outcome/gates/）
def _load(name: str):
    """按文件路径加载 evals/outcome/gates/ 下的模块并登记到 sys.modules；python3 -I 下脚本目录与当前目录都不在 sys.path。

    关掉字节码落盘：仓库不忽略 __pycache__，不能让一次回归在 evals/outcome/gates/ 下留下未跟踪文件。
    """
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(name, GATES_DIR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def cmd_build_fixtures(args) -> int:
    shim = args.out / "runs" / "_shim"  # 夹具生成在夹具上跑 FP-07，PATH 与 run 的 BSD 一侧相同
    shutil.rmtree(shim, ignore_errors=True)
    make_shim(shim, args.awk)
    try:
        return _load("build_fixtures").main(["--out", str(args.out), "--path", pinned_path(shim, "bsd")])
    finally:
        shutil.rmtree(shim, ignore_errors=True)


def cmd_gen_mutations(args) -> int:
    _load("build_fixtures")  # 先登记，gen_mutations 里的 import build_fixtures 拿到的是同一份模块
    return _load("gen_mutations").main(["--fixtures", str(args.out / "fixtures" / "clean"), "--out", str(args.mutations)])


# ------------------------------------------------------------------ 运行
def reset_runs(root: Path) -> None:
    """清掉上次残留的运行副本：只删本工具命名的条目（NNN_<标签> 与 _shim），见到别的条目即停，防 --out 指错。"""
    if root.is_symlink():
        raise Abort(f"{root} 是符号链接，拒绝清理")
    if not root.exists():
        return
    for p in sorted(root.iterdir()):
        if p.name == "_shim" or re.fullmatch(r"\d+_.+", p.name):
            if p.is_symlink() or p.is_file():
                p.unlink()
            else:
                shutil.rmtree(p)
        else:
            raise Abort(f"{root} 里有非本工具的条目 {p.name}，拒绝清理；确认后换一个 --out")


def scrub(text: str, ws: Path, out: Path, repo: Path) -> str:
    """把本机路径换成占位：results.json 与 summary.md 不带机器路径。只动留档副本，判定用的是原始 stdout。"""
    for raw, tag in ((str(ws), "{WS}"), (str(out), "{out}"), (str(repo), "{repo}")):
        text = text.replace(raw, tag)
    return text


def scrub_obj(obj, ws: Path, out: Path, repo: Path):
    if isinstance(obj, str):
        return scrub(obj, ws, out, repo)
    if isinstance(obj, list):
        return [scrub_obj(x, ws, out, repo) for x in obj]
    if isinstance(obj, dict):
        return {k: scrub_obj(v, ws, out, repo) for k, v in obj.items()}
    return obj


# ------------------------------------------------------------------ 内置断言：SR-04 与 FP-04 的字数口径
WORD_FILES = {"成稿": f"doc/{NOTE_NAME}", "基线草稿": f"lab/draft/{NOTE_NAME}"}  # 夹具里的两份文稿


def _block(text: str, head: str, tail: str) -> str:
    """取抽取产物里以 head 起头、到 tail 行为止的连续区块（首尾各须恰有一行）。"""
    L = text.split("\n")
    a = [i for i, l in enumerate(L) if l.startswith(head)]
    z = [i for i, l in enumerate(L) if l.startswith(tail)]
    if len(a) != 1 or len(z) != 1 or z[0] < a[0]:
        raise Abort(f"抽取产物里以 {head!r} 起头 {len(a)} 行、以 {tail!r} 起头 {len(z)} 行，字数函数或 WL 校验区块定位不上")
    return "\n".join(L[a[0]:z[0] + 1]) + "\n"


def _count_with(word_fn: str, path: Path, env: dict):
    """用抽取产物里的字数函数数一份文件：函数区块拼成一段 bash（LC_ALL=C，同门禁脚本）后跑 words；跑不出整数时返回一句失败原因。"""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "count.sh"
        p.write_text("set -u; export LC_ALL=C\n" + word_fn + 'words "$1"\n', encoding="utf-8")
        r = subprocess.run([BASH, str(p), str(path)], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, env=env)
    out = r.stdout.strip()
    if r.returncode != 0 or not re.fullmatch(r"\d+", out):
        return f"运行失败 rc={r.returncode}：{(r.stderr.strip() or out)[:120]}"
    return int(out)


def jp_word_count():
    """按路径加载 evals/scripts/judge_pairwise.py 取 word_count；该模块顶层只有常量与函数定义，不会调模型。"""
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("judge_pairwise", JP_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["judge_pairwise"] = mod
    spec.loader.exec_module(mod)
    return mod.word_count


def invariant_checks(out: Path, clean: Path, shim: Path) -> list:
    """SR-04 与 FP-04 的字数口径是同一把尺子，且与评测的 judge_pairwise.word_count 相同。每条 {id, script, assert, holds}，计数断言另带 got 与 want。"""
    text = {g: (out / f"{g}.sh").read_text(encoding="utf-8") for g in ("SR-04", "FP-04")}
    fn = {g: _block(t, "wcjk() {", "words() {") for g, t in text.items()}
    chk = {g: _block(t, 'case "$WL" in -) ;;', '[ "$WL" = - ] || WL=$((10#$WL))') for g, t in text.items()}
    entries = {s["id"]: s for s in json.loads((out / "index.json").read_text(encoding="utf-8"))["scripts"]}
    ph = {g: next((p for sub in entries[g]["substitutions"] for p in sub["placeholders"] if p.startswith("<字数上限")), "") for g in text}
    wc = jp_word_count()
    want = {k: wc((clean / rel).read_text(encoding="utf-8")) for k, rel in WORD_FILES.items()}
    env = {"PATH": pinned_path(shim, "bsd"), "LC_ALL": "C"}
    got = {g: {k: _count_with(fn[g], clean / rel, env) for k, rel in WORD_FILES.items()} for g in text}
    three = all(all(t.count(name + "() {") == 1 for name in ("wcjk", "wlat", "words")) for t in text.values())
    rows = [{"id": "INV-01", "script": "SR-04", "assert": "SR-04 与 FP-04 抽取产物里的字数函数（wcjk、wlat、words）逐字相同",
             "holds": fn["SR-04"] == fn["FP-04"] and three},
            {"id": "INV-02", "script": "SR-04", "assert": "两段的 WL 占位符原文逐字相同", "holds": ph["SR-04"] == ph["FP-04"] and ph["SR-04"] != ""},
            {"id": "INV-03", "script": "SR-04", "assert": "两段的 WL 占位值校验（三行）逐字相同", "holds": chk["SR-04"] == chk["FP-04"]}]
    rows += [{"id": f"INV-0{i + 4}", "script": g, "assert": f"{g} 的字数函数对夹具成稿与基线草稿的计数等于 judge_pairwise.word_count",
              "holds": got[g] == want, "got": got[g], "want": want} for i, g in enumerate(text)]
    return rows


def cmd_run(args) -> int:
    out, repo = args.out, args.repo
    index_path = out / "index.json"
    if not index_path.is_file():
        raise Abort(f"缺 {index_path}，先跑 extract")
    index = json.loads(index_path.read_text(encoding="utf-8"))
    listed = {s["id"]: s for s in index["scripts"]}
    for gid in EXECUTABLE + NEVER_RUN:
        s, path = listed.get(gid), out / f"{gid}.sh"
        if s is None or not path.is_file():
            raise Abort(f"缺 {path}，先跑 extract")
        if sha256_bytes(path.read_bytes()) != s.get("emitted_sha256"):
            raise Abort(f"{path.name} 与 index.json 登记的 sha256 不一致，先重跑 extract")
        if sha256_bytes((repo / s["file"]).read_bytes()) != s.get("source_file_sha256"):
            raise Abort(f"{s['file']} 在抽取之后有改动，先重跑 extract")
    broken = [g for g in EXECUTABLE if not all(c["ok"] for c in listed[g].get("bash_n") or [{"ok": True}])]
    if broken:
        raise Abort(f"{'、'.join(broken)} 未通过 bash -n 语法检查（见 index.json 的 bash_n），先修脚本；其余脚本可用 --only 单跑")
    only = [x.strip() for x in args.only.split(",") if x.strip()]
    unknown = [g for g in only if g not in EXECUTABLE]
    if unknown:
        raise Abort(f"--only 里有不可执行的 ID {'、'.join(unknown)}（{'、'.join(NEVER_RUN)} 只抽取不执行）")
    scripts = only or EXECUTABLE
    toolchains = {g: (v if GSED else ["bsd"]) for g, v in TOOLCHAINS.items()}
    mutations = []
    if not args.clean_only:
        if not args.mutations.is_file():
            raise Abort(f"缺 {args.mutations}，先跑 gen-mutations")
        mutations = json.loads(args.mutations.read_text(encoding="utf-8"))
        never = [m["id"] for m in mutations if m.get("script") in NEVER_RUN]
        if never:
            raise Abort(f"mutation {never[0]} 指向不执行的脚本")
        mutations = [m for m in mutations if m["script"] in scripts]
        if len({m["id"] for m in mutations}) != len(mutations):
            raise Abort("mutation id 重复")
    clean, marker = out / "fixtures" / "clean", out / "fixtures" / "clean.fingerprint"
    if not clean.is_dir() or not marker.is_file():
        raise Abort(f"缺干净夹具 {clean}，先跑 build-fixtures")
    fixture = _load("build_fixtures")  # 夹具指纹只用这一份定义
    fp_before = fixture.fingerprint(clean)
    if fp_before != marker.read_text(encoding="utf-8").strip():
        raise Abort(f"干净夹具与 {marker.name} 登记的指纹不一致（被改动或上次生成中断），先重跑 build-fixtures")

    runs_root = out / "runs"
    reset_runs(runs_root)
    runs_root.mkdir(parents=True, exist_ok=True)
    shim = make_shim(runs_root / "_shim", args.awk)
    results = {"meta": {"generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                        "repo": str(repo), "repo_head": git_head(repo), "extracted_at": index.get("generated_at", ""),
                        "scripts_run": scripts, "clean_only": bool(args.clean_only),
                        "toolchain": toolchain_info(shim, args.awk), "fixture_fingerprint_before": fp_before,
                        "fixture_fingerprint_on_disk": marker.read_text(encoding="utf-8").strip(),
                        "never_run": {g: listed[g]["reason"] for g in NEVER_RUN},
                        "script_sha256": {g: listed[g]["emitted_sha256"] for g in listed}},
               "invariants": [], "clean": [], "mutations": []}
    seq = 0
    started = time.time()
    script_text = {g: (out / f"{g}.sh").read_text(encoding="utf-8") for g in EXECUTABLE}

    def new_ws(tag: str) -> Path:
        nonlocal seq
        seq += 1
        ws = runs_root / f"{seq:03d}_{tag}"
        shutil.copytree(clean, ws, symlinks=True)
        (ws / "_home").mkdir()
        return ws

    def execute(gid: str, ws: Path, env_gl: dict, toolchain: str, text: str) -> dict:
        path = out / f"{gid}.sh"
        if text != script_text[gid]:
            path = ws / f"_patched_{gid}.sh"
            path.write_text(text, encoding="utf-8")
        run = run_script(path, ws, make_env(ws, env_gl, toolchain, shim))
        parsed = PARSERS[gid](run["stdout"])
        run.update({"verdict": parsed["verdict"], "signals": parsed["signals"], "script": gid, "toolchain": toolchain})
        return run

    def keep(rec: dict, run: dict, ws: Path, n_out: int, n_err: int) -> None:
        """把一次运行留档到 rec：结论与信号原样取，文本里的本机路径换成占位。"""
        rec.update({k: run[k] for k in ("verdict", "rc", "timeout")})
        rec["signals"] = scrub_obj(run["signals"], ws, out, repo)
        rec["stdout"] = clip(scrub(run["stdout"], ws, out, repo), n_out)
        rec["stderr"] = clip(scrub(run["stderr"], ws, out, repo), n_err)

    def finish(ws: Path) -> None:
        if not args.keep and runs_root in ws.parents:
            shutil.rmtree(ws, ignore_errors=True)

    # 0) 内置断言：不依赖 mutation 清单，只看抽取产物与夹具文稿
    print("== 内置断言（SR-04 与 FP-04 抽取产物的字数口径）==", flush=True)
    if "SR-04" in scripts and "FP-04" in scripts:
        results["invariants"] = invariant_checks(out, clean, shim)
        for r in results["invariants"]:
            print(f"  {'OK' if r['holds'] else 'XX'}  {r['id']} {r['assert']}" + ("" if r["holds"] else f"：得到 {r['got']!r}，期望 {r['want']!r}"), flush=True)
    else:
        print("  未跑（要同时跑 SR-04 与 FP-04）", flush=True)

    # 1) 干净夹具
    print("== 干净夹具 ==", flush=True)
    clean_pass = {}
    for gid in scripts:
        clean_pass[gid] = True
        for case, override, prep in CLEAN_CASES.get(gid, [("default", {}, "")]):
            for toolchain in toolchains.get(gid, ["bsd"]):
                if toolchain == "gsed" and args.no_gsed:
                    continue
                ws = new_ws(f"clean-{gid}-{case}-{toolchain}")
                gl = dict(base_env(gid, ws))
                gl.update({k: v.replace("{WS}", str(ws)) for k, v in override.items()})
                rec = {"script": gid, "case": case, "toolchain": toolchain,
                       "env": {k: v for k, v in gl.items() if k in override} or "default"}
                if prep:
                    rec["prep"] = prep
                try:
                    if prep:
                        PREPS[prep](ws)
                    run = execute(gid, ws, gl, toolchain, script_text[gid])
                    keep(rec, run, ws, 6000, 2000)
                    rec["advisory_ok"] = ADVISORY_CLEAN[gid](run) if gid in ADVISORY_CLEAN else True
                    if gid == "FP-07":  # 夹具里预置的 polish/lay 应与本次生成逐字节一致
                        same = all((ws / "lab" / "polish" / "lay" / n).read_bytes()
                                   == (clean / "lab" / "polish" / "lay" / n).read_bytes()
                                   for n in ("open.md", "listen.md"))
                        rec["fixture_lay_in_sync"] = same
                        clean_pass[gid] = clean_pass[gid] and same
                except Exception as exc:  # noqa: BLE001
                    rec.update({"verdict": "HARNESS_ERROR", "error": scrub(f"{exc.__class__.__name__}: {exc}", ws, out, repo)})
                finish(ws)
                if rec["verdict"] != "PASS" or not rec.get("advisory_ok", True):
                    clean_pass[gid] = False
                results["clean"].append(rec)
                print(f"  {gid:5} {case:6} {toolchain:4} verdict={rec['verdict']} advisory_ok={rec.get('advisory_ok')} "
                      f"rc={rec.get('rc')}  {snippet(gid, rec.get('stdout', ''), rec.get('stderr', ''))[:150]}", flush=True)

    # 2) mutation
    if not args.clean_only:
        print(f"== mutation（{len(mutations)} 个）==", flush=True)
        for m in mutations:
            gid = m["script"]
            for toolchain in toolchains.get(gid, ["bsd"]):
                if toolchain == "gsed" and args.no_gsed:
                    continue
                ws = new_ws(m["id"].replace("/", "_"))
                rec = OrderedDict([("id", m["id"]), ("script", gid), ("toolchain", toolchain), ("class", m.get("class", "basic")),
                                   ("expect", m.get("expect", "flag")), ("desc", m["desc"]), ("covers", m.get("covers", "")),
                                   ("form", m.get("form", ""))])
                try:
                    gl = dict(base_env(gid, ws))
                    gl.update({k: v.replace("{WS}", str(ws)) for k, v in m.get("env", {}).items()})
                    rec["env"] = m.get("env", {})
                    text = apply_ops(ws, m, script_text[gid])
                    for pre in m.get("pre", []):
                        if pre not in EXECUTABLE:
                            raise MutationError(f"pre 脚本不可执行：{pre}")
                        execute(pre, ws, base_env(pre, ws), toolchain, script_text[pre])
                    run = execute(gid, ws, gl, toolchain, text)
                    ev = evaluate(m, run, run["stdout"], ws)
                    rec["outcome"] = ev["outcome"]
                    rec["signal_hit"] = ev["signal_hit"]
                    rec["asserts"] = ev["asserts"]
                    rec["evidence"] = check_asserts(m.get("evidence", []), run["stdout"], ws)["rows"]
                    keep(rec, run, ws, 4000, 1500)
                    if m.get("signal"):
                        rec["signal"] = m["signal"]
                except MutationError as exc:
                    rec["outcome"], rec["error"] = "MUTATION_NOT_APPLIED", scrub(str(exc), ws, out, repo)
                except Exception as exc:  # noqa: BLE001
                    rec["outcome"], rec["error"] = "HARNESS_ERROR", scrub(f"{exc.__class__.__name__}: {exc}", ws, out, repo)
                finish(ws)
                results["mutations"].append(dict(rec))
                print(f"  {m['id']:10} {toolchain:4} {rec.get('verdict', '-'):5} -> {rec['outcome']}", flush=True)

    results["meta"]["fixture_fingerprint_after"] = fixture.fingerprint(clean)
    results["meta"]["fixture_untouched"] = results["meta"]["fixture_fingerprint_after"] == fp_before
    results["meta"]["elapsed_sec"] = round(time.time() - started, 1)
    if not args.keep:
        shutil.rmtree(shim, ignore_errors=True)
    if not args.keep and runs_root.is_dir() and not any(runs_root.iterdir()):
        runs_root.rmdir()
    results["summary"] = summarize(results, clean_pass)
    cmp = compare_results(results, load_old(Path(args.compare))) if args.compare else None
    if cmp is not None:
        results["compare"] = cmp
    (out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    write_summary(out / "summary.md", results, cmp)
    print(f"写入 {out / 'results.json'} 与 {out / 'summary.md'}；耗时 {results['meta']['elapsed_sec']}s；"
          f"干净夹具未被改动={results['meta']['fixture_untouched']}；awk {results['meta']['toolchain']['awk_path']}", flush=True)
    if cmp is not None:
        print_compare(cmp)
    inv_ok = all(r["holds"] for r in results["invariants"])
    return 0 if inv_ok and all(r.get("outcome") not in ("MUTATION_NOT_APPLIED", "HARNESS_ERROR") for r in results["mutations"]) else 1


OUTCOME_CN = {"caught": "拦住", "abort": "ABORT 拦住", "silent_pass": "放过", "misjudge": "误判", "ok": "符合预期",
              "false_alarm": "误报", "assert_fail": "断言不成立"}


def summarize(results: dict, clean_pass: dict) -> dict:
    bsd = [r for r in results["mutations"] if r["toolchain"] == "bsd"]
    gsed = [r for r in results["mutations"] if r["toolchain"] == "gsed"]
    per = OrderedDict()

    def blank():
        return {"total": 0, "by_class": {}, "should": 0, "caught": 0, "silent": 0, "benign": 0, "false_alarm": 0, "usage": 0, "abort": 0,
                "misjudge": 0, "transform": 0, "transform_ok": 0, "errors": 0}
    for r in bsd:
        p = per.setdefault(r["script"], blank())
        p["total"] += 1
        cls, oc, exp = r.get("class", "basic"), r.get("outcome", ""), r.get("expect", "flag")
        p["by_class"][cls] = p["by_class"].get(cls, 0) + 1
        if oc in ("MUTATION_NOT_APPLIED", "HARNESS_ERROR"):
            p["errors"] += 1
        elif exp == "assert":
            p["transform"] += 1
            p["transform_ok"] += oc == "ok"
        elif cls == "benign":
            p["benign"] += 1
            p["false_alarm"] += oc == "false_alarm"
        else:
            p["should"] += 1
            p["caught"] += oc in ("caught", "abort")
            p["silent"] += oc == "silent_pass"
            if cls == "usage":
                p["usage"] += 1
                p["abort"] += oc == "abort"
                p["misjudge"] += oc == "misjudge"
    for iv in results.get("invariants", []):  # 内置断言按变换断言计入所属脚本
        p = per.setdefault(iv["script"], blank())
        p["transform"] += 1
        p["transform_ok"] += iv["holds"]
    keys = ("total", "should", "caught", "silent", "benign", "false_alarm", "usage", "abort", "misjudge", "transform",
            "transform_ok", "errors")
    tot = {k: int(sum(p[k] for p in per.values())) for k in keys}
    tot["clean_all_green"] = all(clean_pass.values())
    forms = OrderedDict()
    for r in bsd:
        for form in [f.strip() for f in r.get("form", "").split("|") if f.strip()]:
            forms.setdefault(form, OrderedDict())
            forms[form][r["outcome"]] = forms[form].get(r["outcome"], 0) + 1
    by_g = {r["id"]: r for r in gsed}
    diffs = []
    for r in bsd:
        g = by_g.get(r["id"])
        if g and (r.get("verdict"), r.get("outcome")) != (g.get("verdict"), g.get("outcome")):
            diffs.append({"id": r["id"], "bsd": [r.get("verdict"), r.get("outcome")],
                          "gsed": [g.get("verdict"), g.get("outcome")]})
    return {"per_script": per, "totals": tot, "forms": forms, "gsed_runs": len(gsed), "gsed_differences": diffs,
            "invariants": {"total": len(results.get("invariants", [])), "ok": sum(1 for r in results.get("invariants", []) if r["holds"])},
            "clean_pass": clean_pass, "clean_runs": len(results["clean"])}


# ------------------------------------------------------------------ 与旧结果对比
_STATE = {"caught": "拦住", "abort": "ABORT 拦住", "silent_pass": "放过", "false_alarm": "误报", "ok": "符合预期",
          "assert_fail": "断言不成立", "misjudge": "误判", "MUTATION_NOT_APPLIED": "运行错误", "HARNESS_ERROR": "运行错误"}
BLOCKED, PASSED = ("拦住", "ABORT 拦住"), ("放过",)
CMP_GROUPS = (("now_caught", "由放过变拦住"), ("now_passed", "由拦住变放过"), ("false_alarm_added", "误报新增"),
              ("false_alarm_gone", "误报消失"), ("other_changes", "其他变化（误判、变换断言、运行错误等）"))


def state_of(rec: dict) -> str:
    return _STATE.get(rec.get("outcome"), "未知")


def infer_outcome(rec: dict) -> None:
    """精简记录只有 verdict 时，按 class、expect 与 verdict 补出 outcome（与 evaluate 的分支一致）。"""
    cls, verdict = rec.get("class", "basic"), rec.get("verdict")
    if cls == "benign":
        rec["outcome"] = "ok" if verdict == "PASS" else "false_alarm"
    elif rec.get("expect") == "assert":
        rec["outcome"] = "ok" if verdict == "PASS" else "assert_fail"
    elif cls == "usage":
        rec["outcome"] = {"FAIL": "misjudge", "ABORT": "abort"}.get(verdict, "silent_pass")
    else:
        rec["outcome"] = {"FAIL": "caught", "ABORT": "abort"}.get(verdict, "silent_pass")


def load_old(path: Path) -> dict:
    """读入对照用的旧结果：results.json（mutations 为逐条记录）或精简 JSON（顶层为记录列表，或 mutations 为记录列表 / {id: 记录}）。

    只取 BSD sed 一侧的记录；记录缺 outcome 时按 verdict 推。
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        doc = data if isinstance(data, dict) else {}
        raw = data if isinstance(data, list) else doc.get("mutations", [])
        rows = [dict(rec, id=mid) for mid, rec in raw.items()] if isinstance(raw, dict) else list(raw)
        meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
        clean_rows = [c for c in doc.get("clean", []) if isinstance(c, dict)]
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise Abort(f"读不了对照文件 {path}（要 results.json 或带 mutations 的精简 JSON）：{exc}")
    rows = [r for r in rows if isinstance(r, dict) and "id" in r and r.get("toolchain", "bsd") != "gsed"]
    for r in rows:
        for key, default in (("toolchain", "bsd"), ("expect", "flag"), ("form", ""), ("class", "basic"), ("desc", "")):
            r.setdefault(key, default)
        if "outcome" not in r:
            infer_outcome(r)
    try:
        shown = str(path.resolve().relative_to(SCRIPT_REPO))
    except ValueError:
        shown = str(path)
    return {"path": shown, "head": meta.get("repo_head", ""), "script_sha256": meta.get("script_sha256", {}),
            "rows": rows, "clean": clean_rows}


def compare_results(results: dict, old: dict) -> dict:
    """逐 mutation 对比两次运行的结论：由放过变拦住、由拦住变放过、误报新增、误报消失，其余变化单列，最后给出差异条数。

    本次只跑了部分脚本（--only）或只跑了干净夹具（--clean-only）时，只比本次跑到的范围。
    """
    ran = results["meta"].get("scripts_run", list(EXECUTABLE))
    full, clean_only = len(ran) == len(EXECUTABLE), results["meta"].get("clean_only", False)
    old_rows = [r for r in old["rows"] if full or r["script"] in ran] if not clean_only else []
    old_clean = [c for c in old["clean"] if full or c.get("script") in ran]
    old_pass = {}
    for c in old_clean:
        g = c.get("script")
        old_pass[g] = old_pass.get(g, True) and c.get("verdict") == "PASS" and bool(c.get("advisory_ok", True))
    new_by = {r["id"]: r for r in results["mutations"] if r["toolchain"] == "bsd"}
    old_by = {r["id"]: r for r in old_rows}
    cmp = {"base": old["path"], "base_head": old["head"], "base_runs": len(old_rows), "scope": "all" if full else "、".join(ran),
           "mutations_compared": not clean_only, "clean_compared": bool(old_clean),
           "only_old": sorted(set(old_by) - set(new_by)), "only_new": sorted(set(new_by) - set(old_by)),
           "now_caught": [], "now_passed": [], "false_alarm_added": [], "false_alarm_gone": [], "other_changes": [],
           "path_changes": [], "clean_changes": [], "old_headline": None}
    cmp["common"] = len(set(new_by) & set(old_by))
    for mid in sorted(set(new_by) & set(old_by)):
        n, o = new_by[mid], old_by[mid]
        ns, os_ = state_of(n), state_of(o)
        if ns == os_:
            if n.get("verdict") != o.get("verdict"):
                cmp["path_changes"].append(mid)
            continue
        item = {"id": mid, "script": n["script"], "class": n.get("class", "basic"), "desc": n["desc"],
                "old": f"{os_}（{o.get('verdict', '-')}）", "new": f"{ns}（{n.get('verdict', '-')}）"}
        if os_ in PASSED and ns in BLOCKED:
            cmp["now_caught"].append(item)
        elif os_ in BLOCKED and ns in PASSED:
            cmp["now_passed"].append(item)
        elif ns == "误报":
            cmp["false_alarm_added"].append(item)
        elif os_ == "误报":
            cmp["false_alarm_gone"].append(item)
        else:
            cmp["other_changes"].append(item)
    if cmp["clean_compared"]:
        key = lambda c: (c.get("script"), c.get("case"), c.get("toolchain", "bsd"))  # noqa: E731
        new_clean = {key(c): c for c in results["clean"]}
        old_keys = {key(c) for c in old_clean}
        for c in old_clean:
            n = new_clean.get(key(c))
            if n is None or (n.get("verdict"), bool(n.get("advisory_ok", True))) != (c.get("verdict"), bool(c.get("advisory_ok", True))):
                cmp["clean_changes"].append({"run": "/".join(key(c)), "old": c.get("verdict"),
                                             "new": n.get("verdict") if n else "本次未运行"})
        for k in sorted(set(new_clean) - old_keys):
            cmp["clean_changes"].append({"run": "/".join(k), "old": "旧结果未运行", "new": new_clean[k].get("verdict")})
    old_sha, new_sha = old["script_sha256"], results["meta"]["script_sha256"]
    cmp["scripts_compared"] = bool(old_sha)
    cmp["script_changed"] = sorted(g for g in new_sha if g in old_sha and old_sha[g] != new_sha[g])
    cmp["script_same"] = sorted(g for g in new_sha if g in old_sha and old_sha[g] == new_sha[g])
    old_green = f"{len(old_clean)} 次，{'全绿' if old_clean and all(old_pass.values()) else '未全绿'}" if old_clean else "未记录"
    if clean_only:
        cmp["old_headline"] = OrderedDict((k, "未比") for k in HEADLINE_KEYS)
        cmp["old_headline"]["干净运行数"] = old_green
    elif old_rows or old_clean:
        cmp["old_headline"] = headline(summarize({"mutations": old_rows, "clean": old_clean}, old_pass))
        cmp["old_headline"]["干净运行数"] = old_green
    cmp["difference_count"] = sum(len(cmp[k]) for k in ("now_caught", "now_passed", "false_alarm_added", "false_alarm_gone",
                                                        "other_changes", "only_old", "only_new", "clean_changes"))
    return cmp


# ------------------------------------------------------------------ 报告
NAMED_FORMS = ["空回执", "判定格留空", "摘录含竖线", "收尾标记为空", "空输入（作答原文为空）", "全角冒号", "未闭合折叠", "表格胶连"]
HEADLINE_KEYS = ("干净运行数", "mutation 总数", "应报", "拦住", "检出率", "静默通过", "不应报", "误报")


def headline(S: dict) -> "OrderedDict[str, str]":
    """summary.md 开头的数字表，固定八项；S 是 summarize 的返回值。"""
    T = S["totals"]
    return OrderedDict([
        ("干净运行数", f"{S['clean_runs']} 次，{'全绿' if T['clean_all_green'] else '未全绿'}"),
        ("mutation 总数", str(T["total"])), ("应报", str(T["should"])), ("拦住", str(T["caught"])),
        ("检出率", pct(T["caught"], T["should"])), ("静默通过", str(T["silent"])), ("不应报", str(T["benign"])),
        ("误报", str(T["false_alarm"]))])


def write_summary(path: Path, results: dict, cmp: dict) -> None:
    S, per, T = results["summary"], results["summary"]["per_script"], results["summary"]["totals"]
    meta, tc = results["meta"], results["meta"]["toolchain"]
    ms = [r for r in results["mutations"] if r["toolchain"] == "bsd"]
    cp = S["clean_pass"]
    silent = [r for r in ms if r.get("outcome") == "silent_pass"]
    fa = [r for r in ms if r.get("outcome") == "false_alarm"]
    usage = [r for r in ms if r.get("class") == "usage"]
    forms_of = lambda r: [x.strip() for x in r.get("form", "").split("|") if x.strip()]  # noqa: E731

    def ok_caught(r):
        return r.get("outcome") in ("caught", "abort") or (r.get("expect") == "assert" and r.get("outcome") == "ok")

    def dist(rows):
        return "、".join(f"{g} {sum(1 for r in rows if r['script'] == g)} 个" for g in per
                       if any(r["script"] == g for r in rows)) or "无"

    def item(r):
        ev = (" " + evidence_text(r)) if r.get("evidence") else ""
        return (f"- `{r['id']}` {r['desc']}（{r.get('covers') or '未编号'}）。输出："
                f"{snippet(r['script'], r.get('stdout', ''), r.get('stderr', ''))}{ev}")

    def detail(rows):
        out = []
        for g in per:
            hits = [r for r in rows if r["script"] == g]
            if hits:
                out += ["", f"**{g}**（{len(hits)} 个）", ""]
                out += [item(r) for r in hits]
        return out or ["", "无。"]

    ran = meta.get("scripts_run", list(EXECUTABLE))
    full = len(ran) == len(EXECUTABLE)
    bad = [g for g, ok in cp.items() if not ok]
    how = ("SR-01 的 md、html、list 三个分支，SR-04 的成稿、草稿两个输入并在 GNU sed 下各重跑一次，其余每段 1 次"
           if full else "每段按其输入分支各跑一次")
    now, old = headline(S), (cmp or {}).get("old_headline")
    top = sorted(((f, c.get("silent_pass", 0)) for f, c in S["forms"].items() if c.get("silent_pass")), key=lambda x: -x[1])[:8]
    L = [f"# guided-learn 门禁回归结果（{meta['repo_head']}）", ""]
    L.append(f"生成时间 {meta['generated_at']}。对象是 references 内嵌的 {len(meta['script_sha256'])} 段 bash 围栏，其中 {len(EXECUTABLE)} 段可执行脚本在合成夹具上实跑，"
             f"{'、'.join(NEVER_RUN)} 只抽取不执行。判定只看 stdout 的标签与计数。class 含义：basic 是脚本声称要拦的基础错误，silent 是 u8、u10 点名的静默通过形态，"
             "benign 是不应报的干净变体，usage 是入参误用（以 ABORT 为检出，给出 FAIL 记误判）；expect 为 assert 的是变换断言，只看断言成立与否。"
             "数字一律按 BSD sed 工具链统计，GNU sed 对照单列。"
             "基线数字记在 evals/README.md，本文件只是本次运行的结果。")
    L += ["", "## 0 数字", ""]
    if old:
        L += ["| 指标 | 本次 | 旧 |", "| :-- | --: | --: |"] + [f"| {k} | {now[k]} | {old.get(k, '—')} |" for k in HEADLINE_KEYS]
    else:
        L += ["| 指标 | 数值 |", "| :-- | --: |"] + [f"| {k} | {now[k]} |" for k in HEADLINE_KEYS]
    L.append("")
    L.append(f"- 干净夹具：{'全部全绿' if T['clean_all_green'] else '未全绿：' + '、'.join(bad)}"
             f"{'' if full else '（只跑了 ' + '、'.join(ran) + '）'}。共 {S['clean_runs']} 次干净运行：{how}。")
    L.append(f"- 其余计数：变换断言（FP-07 生成器产物、SR01-M10 转换结果、FP-04 登记例外与内置断言）{T['transform']} 个，成立 {T['transform_ok']} 个；入参误用 {T['usage']} 个，ABORT 拦住 {T['abort']} 个、"
             f"静默通过 {T['usage'] - T['abort'] - T['misjudge']} 个、误判 {T['misjudge']} 个；夹具或脚本错误 {T['errors']} 个。")
    if S["invariants"]["total"]:
        L.append(f"- 内置断言（SR-04 与 FP-04 抽取产物的字数口径）：{S['invariants']['ok']}/{S['invariants']['total']} 成立，"
                 + "；".join(f"{r['id']} {'成立' if r['holds'] else '不成立（得到 ' + str(r['got']) + '，期望 ' + str(r['want']) + '）'}" for r in results["invariants"]) + "。")
    L.append(f"- 静默通过的 {len(silent)} 个 mutation 分布：" + dist(silent) + "。")
    L.append(f"- 误报的 {len(fa)} 个 mutation 分布：" + dist(fa) + "。")
    L.append("- 静默通过最多的形态：" + "、".join(f"{f} {n} 个" for f, n in top) + "。")
    L.append("")
    L.append("逐脚本：")
    L.append("")
    L.append("| 脚本 | 干净夹具 | mutation | 应报 | 拦住 | 检出率 | 静默通过 | 不应报 | 误报 | 变换断言成立 | 入参误用：ABORT / 静默 / 误判 |")
    L.append("| :-- | :-- | --: | --: | --: | --: | --: | --: | --: | --: | :-- |")
    for g, p in per.items():
        L.append(f"| {g} | {'全绿' if cp.get(g) else '未全绿'} | {p['total']} | {p['should']} | {p['caught']} | {pct(p['caught'], p['should'])} | "
                 f"{p['silent']} | {p['benign']} | {p['false_alarm']} | {p['transform_ok']}/{p['transform'] or '-'} | "
                 f"{p['abort']} / {p['usage'] - p['abort'] - p['misjudge']} / {p['misjudge']} |")
    L.append(f"| 合计 | {'全绿' if T['clean_all_green'] else '未全绿'} | {T['total']} | {T['should']} | {T['caught']} | {pct(T['caught'], T['should'])} | "
             f"{T['silent']} | {T['benign']} | {T['false_alarm']} | {T['transform_ok']}/{T['transform']} | "
             f"{T['abort']} / {T['usage'] - T['abort'] - T['misjudge']} / {T['misjudge']} |")
    L.append("")
    L.append("应报项按类别拆开（不含变换断言）：")
    L.append("")
    L.append("| 脚本 | 基础错误 | 其中拦住 | 静默通过形态 | 其中仍拦住 |")
    L.append("| :-- | --: | --: | --: | --: |")
    for g in per:
        b = [r for r in ms if r["script"] == g and r.get("class") == "basic" and r.get("expect") != "assert"]
        si = [r for r in ms if r["script"] == g and r.get("class") == "silent"]
        L.append(f"| {g} | {len(b)} | {sum(ok_caught(r) for r in b)} | {len(si)} | {sum(ok_caught(r) for r in si)} |")
    b = [r for r in ms if r.get("class") == "basic" and r.get("expect") != "assert"]
    si = [r for r in ms if r.get("class") == "silent"]
    L.append(f"| 合计 | {len(b)} | {sum(ok_caught(r) for r in b)} | {len(si)} | {sum(ok_caught(r) for r in si)} |")
    L.append("")
    L.append("按形态标签（任务点名的 8 个形态排在前面）：")
    L.append("")
    for form in NAMED_FORMS + [f for f in S["forms"] if f not in NAMED_FORMS]:
        cnt = S["forms"].get(form)
        if cnt:
            L.append(f"- {form}：" + "、".join(f"{OUTCOME_CN.get(k, k)} {v}" for k, v in cnt.items())
                     + f"（{'、'.join(r['id'] for r in ms if form in forms_of(r))}）")

    L += ["", "## 1 逐脚本明细：静默通过与误报", ""]
    L.append("「静默通过」指应报而未报：stdout 与干净夹具同形，痕迹只留在不被判定的位置。「误报」指不应报的干净变体被报了。")
    L += ["", "### 静默通过", ""] + detail(silent)
    L += ["", "### 误报", ""] + detail(fa)
    L += ["", "## 2 入参误用的下场", ""]
    L += [f"- `{r['id']}` {r['desc']}：{OUTCOME_CN.get(r['outcome'], r['outcome'])}。输出："
          f"{snippet(r['script'], r.get('stdout', ''), r.get('stderr', ''))}" for r in usage] or ["无。"]

    L += ["", "## 3 GNU sed 对照（SR-04，nrm() 所在脚本）", ""]
    diffs = S["gsed_differences"]
    if not S["gsed_runs"]:
        L.append("本次没有跑 GNU sed 对照（未安装 gsed，或指定了 --no-gsed）。")
    else:
        L.append(f"SR-04 的 {S['gsed_runs']} 次运行在 GNU sed 下重跑（PATH 最前面放一个只含 sed → gsed 符号链接的目录，"
                 f"{tc['gsed']}），verdict 与结论都和 BSD sed 相同的有 {S['gsed_runs'] - len(diffs)} 次" + ("。" if not diffs else "；不同的是："))
        for d in diffs:
            L.append(f"- `{d['id']}`：BSD sed 为 {d['bsd'][0]}／{OUTCOME_CN.get(d['bsd'][1], d['bsd'][1])}，GNU sed 为 {d['gsed'][0]}／{OUTCOME_CN.get(d['gsed'][1], d['gsed'][1])}。")
        gclean = [c for c in results["clean"] if c["toolchain"] == "gsed"]
        for c in gclean:
            sig = c.get("signals", {})
            L.append(f"- 干净输入 {c['case']}：GNU sed 下 verdict={c['verdict']}，EXCERPT MISS {len(sig.get('excerpt_miss', []))} 条。"
                     "干净夹具的 K1 行就是探针：快照该句含 NBSP、em 空格与 `**` 残留，摘录用普通空格。")
        m26 = next((r for r in results["mutations"] if r["id"] == "SR04-M26" and r["toolchain"] == "gsed"), None)
        if m26 is not None:
            L.append(f"- `SR04-M26`（另加一句含 NBSP 与 em 空格的 K9 行）：GNU sed 下 verdict={m26.get('verdict')}，EXCERPT MISS {len(m26.get('signals', {}).get('excerpt_miss', []))} 条。")
        if not diffs and gclean and all(c["verdict"] == "PASS" for c in gclean) and m26 is not None and m26.get("verdict") == "PASS":
            L.append("- 结论：本机 GNU sed 4.10 认识正则里的 `\\xHH` 字节转义，nrm() 的 15 条折叠在两种 sed 下结果一致；u8 F-07 依据 GNU sed 4.7 源码推断的「折叠全部不生效」在本机不成立。")

    L += ["", "## 4 干净夹具逐次结果", ""]
    L += [f"- {c['script']}／{c['case']}／{c['toolchain']}：verdict={c['verdict']}，提示性信号{'正常' if c.get('advisory_ok') else '异常'}，rc={c.get('rc')}。"
          f"输出：{snippet(c['script'], c.get('stdout', ''), c.get('stderr', ''))[:300]}" for c in results["clean"]] or ["本次没有跑干净夹具。"]

    sec = 4
    if cmp:
        sec += 1
        L += ["", f"## {sec} 与旧结果对比", ""]
        L.append(f"对照文件：`{cmp['base']}`（旧运行 {cmp['base_head'] or '提交号未记录'}，{cmp['base_runs']} 条 BSD sed 记录）。")
        if cmp["scope"] != "all":
            L.append(f"- 对比范围：本次只跑了 {cmp['scope']}，只比这些脚本。")
        if not cmp["mutations_compared"]:
            L.append("- mutation：本次只跑了干净夹具，未比。")
        else:
            L.append("- 逐 mutation 比结论，括号内为 verdict。")
            if cmp.get("scripts_compared"):
                L.append(f"- 抽取产物 sha256 有改动的脚本：{'、'.join(cmp['script_changed']) or '无'}；未改动：{'、'.join(cmp['script_same']) or '无'}。")
            else:
                L.append("- 旧结果未登记脚本 sha256，不判断哪些脚本改过。")
            if cmp["only_old"] or cmp["only_new"]:
                L.append(f"- mutation 集合：两边都有的 {cmp['common']} 个；仅旧结果有的 {len(cmp['only_old'])} 个（{'、'.join(cmp['only_old'])}）；"
                         f"仅本次有的 {len(cmp['only_new'])} 个（{'、'.join(cmp['only_new'])}）。")
            else:
                L.append(f"- mutation 集合：两次相同（{cmp['common']} 个）。")
            for key, label in CMP_GROUPS:
                rows = cmp[key]
                L.append(f"- {label}（{len(rows)} 个）" + ("：" if rows else "：无"))
                L += [f"  - `{x['id']}` {x['desc']}：{x['old']} → {x['new']}" for x in rows]
            L.append(f"- 结论不变的输出路径变化（verdict 变了，拦住或放过没变）：{len(cmp['path_changes'])} 个"
                     + ("：" + "、".join(f"`{i}`" for i in cmp['path_changes']) if cmp["path_changes"] else "") + "。")
        if cmp["clean_compared"]:
            L.append(f"- 干净夹具：结论有变化的运行 {len(cmp['clean_changes'])} 次"
                     + ("：" + "；".join(f"{x['run']} {x['old']} → {x['new']}" for x in cmp["clean_changes"]) if cmp["clean_changes"] else "") + "。")
        else:
            L.append("- 干净夹具：旧结果没有逐次记录，未比。")
        L.append("- 差异清单：" + ("为空。" if not cmp["difference_count"] else f"共 {cmp['difference_count']} 条。"))

    sec += 1
    L += ["", f"## {sec} 方法与边界", ""]
    L.append("- 抽取：按文件 + 所在小节标题 + 小节内代码围栏序号定位（定位键在 gate_regression.py 的 SPECS；逐段的定位键、原始与产出 sha256、"
             "占位符替换前后的原文行在 index.json）。run 只认与当前 references 一致的抽取产物和未被改动的夹具。")
    L.append(f"- 工具链：{tc['bash']}；{tc['grep']}；{tc['sed']}；{tc['awk']}（`{tc['awk_path']}`）；对照用 {tc['gsed']}。门禁脚本的 PATH 钉成 `{tc['path_bsd']}`，"
             f"GNU sed 对照钉成 `{tc['path_gsed']}`，逐项解析结果在 results.json 的 meta.toolchain.resolved_under_pinned_path。")
    L.append(f"- 夹具指纹运行前后一致：{meta['fixture_untouched']}（{meta['fixture_fingerprint_before'][:16]}…）。每个 mutation 都在干净夹具的新副本上应用，跑完即删，不存在还原失败的路径。")
    L.append("- 判定口径：凡有 ABORT 行即记 ABORT。SR-01 要求两段对账为空、UNIT MISS 为 0、END OK 且有 sha 行（html 干净用例先做首次运行预处理）；SR-03 以输出为空为过；"
             "SR-04 要求无 EXCERPT MISS、NUMBER MISS、URL UNREG、WORDS OVER，COUNTS 八项全 0，REFS 等于在用加锚点（脚本只给三个数，相等与否由本脚本比），"
             "COVERAGE 行的未闭合为 0 且漏写、部分、失真三项为 0（COVERAGE MISS、LANDING MISS、LANDING THIN、LANDING REUSED、UNRESOLVED 与未登记的 COV CHANGED 计入未闭合；"
             "NUMBER DRIFT、REF MISS、REF UNANCHORED、QUAL BARE NONE、QUAL BAD NONE 计入 COUNTS 的未命中；QUAL WARN 是增量回执里的降级提示，不计入；回执行末追加的首轮三项不在 stdout 里，不参与判定），"
             "另有 FIRST MISSING 与 TIER MISMATCH 计入 Phase 4 出口放行；MECH SHRUNK、COV NOFREEZE 只提示；"
             "FP-04 要求 BASELINE 行带基线所在目录、无 NUM MOVED、INV PASS、FENCE OK、REFS OK、FIG OK、无 HEDGE DROP、CLEAN PROSE OK、"
             "无 PATCH LOST、PATCH NOT NEW、PATCH NONE、TEMPLATE HEADING、EMPTY SECTION，无 WORDS OVER 或首轮（基线目录 draft）超出不多于 PATCH WORDS 的合计（合计最多按 800 计，PATCH OVER 只提示额度已封顶；只因补阙超出的照常出闸；回 Phase 4 重跑的基线目录是 draft-r<n>，报出即 FAIL），"
             "且有 `== END ==`（`DENSITY` 行只提示长句、开篇与首个 TIP 块的句数字数，不计入放行）；FP-05 看 ANCHOR MISS COUNT；"
             "FP-06 看有无 STALE INBOUND 行；FP-07 是生成器，跑到 `== END ==` 且无 WARN 行算完成，内容由 mutation 自带的断言判；FP-08 三节全空为过（EMPTY INPUT、NO QUOTE 落在摘引一节）；"
             "FP-09 要求有 `== END ==`、PRE-CHECK 汇总行候选合计为 0、四节无候选行且无 WARN 行，带 asserts 的不应报变体另须断言成立。"
             "REUSE HITS、QUAL WARN、PATCH THIN、PATCH OVER、SECTION THIN、DENSITY、MECH SHRUNK、COV NOFREEZE、MECH NONE 与视觉依赖候选是提示性输出，只在带 signal 的 mutation 里当检出依据；MECH NONE 只在非论文类且识别不到机制小节时出；"
             "DENSITY 行在干净夹具上核对它照常出、占比与长句数自洽，口径（超过 60 个表意文字的句算长句，表格行、折叠块、标题、代码围栏与参考条目不计）由带 asserts 的 mutation 把关。SR-06 不执行，只用合成进程表单测其选进程的 awk 程序。")
    L.append("- 不在范围内：SR-01 的 repo、tex 分支，SR-05、SR-06 的真实执行，Linux 宿主（mawk、gawk 已用 brew 构建实测，Debian 构建的 mawk、GNU grep 与 bash 5 仍未验证），真实 lab 数据上的误报率。")

    sec += 1
    L += ["", f"## {sec} 复现", "", "```bash",
          "python3 -I evals/scripts/gate_regression.py all                      # extract → build-fixtures → gen-mutations → run",
          "python3 -I evals/scripts/gate_regression.py run --only SR-01,FP-04  # 单独复跑某段",
          "python3 -I evals/scripts/gate_regression.py run --clean-only        # 只看干净夹具",
          "python3 -I evals/scripts/gate_regression.py run --compare <上次输出目录>/results.json",
          "python3 -I evals/scripts/gate_regression.py all --awk /opt/homebrew/bin/mawk --out <另一个目录> --compare <默认 awk 的输出目录>/results.json  # 换 awk 整轮重跑并逐条对比",
          "python3 -I evals/scripts/gate_regression.py extract --list-fences    # 定位失败时查现有围栏的定位键",
          "```", ""]
    L.append("逐次运行的 stdout、stderr、退出码与解析出的信号在 results.json；默认输出目录是 `<仓库根>/.temp/guided-learn-eval/gates`。")
    L.append("")
    path.write_text("\n".join(L), encoding="utf-8")


def print_compare(cmp: dict) -> None:
    print(f"== 与旧结果对比（旧：{cmp['base']}，{cmp['base_head'] or '提交号未记录'}）==", flush=True)
    if cmp["scope"] != "all":
        print(f"  对比范围：本次只跑了 {cmp['scope']}")
    if not cmp["mutations_compared"]:
        print("  mutation：本次只跑了干净夹具，未比")
    else:
        for key, label in CMP_GROUPS:
            print(f"  {label} {len(cmp[key])}：" + ("、".join(f"{x['id']}（{x['old']} → {x['new']}）" for x in cmp[key]) or "无"))
        print(f"  mutation 集合：两边都有 {cmp['common']}，仅旧有 {len(cmp['only_old'])}，仅本次有 {len(cmp['only_new'])}；"
              f"抽取产物有改动的脚本：{'、'.join(cmp['script_changed']) or '无'}")
    if cmp["clean_compared"]:
        print("  干净夹具结论变化 " + str(len(cmp["clean_changes"])) + "："
              + ("；".join(f"{x['run']} {x['old']} → {x['new']}" for x in cmp["clean_changes"]) or "无"))
    else:
        print("  干净夹具：旧结果没有逐次记录，未比")
    print("  差异清单为空。" if not cmp["difference_count"] else f"  差异清单共 {cmp['difference_count']} 条，明细见 summary.md。", flush=True)


# ------------------------------------------------------------------ SR-06 选进程逻辑单测（只跑 awk 程序，不跑回收脚本）
SR06_LAB = "/proj/.temp/attn-lab"
SR06_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def sr06_program(script: str) -> str:
    """从 SR-06.sh 里取出 scan() 的 awk 程序正文：首行形如 `scan() { ps … | awk -v … '`，末行以 `}'; }` 结尾。"""
    body = script.split("\n")
    a = [i for i, l in enumerate(body) if l.startswith("scan() {")]
    if len(a) != 1:
        raise Abort(f"SR-06.sh 里以 scan() {{ 起头的行有 {len(a)} 行（期望 1 行），选进程程序定位不上")
    z = next((i for i in range(a[0], len(body)) if body[i].endswith("}'; }")), None)
    first = body[a[0]]
    if z is None or not re.search(r"awk (-v [^ ]+ )+'$", first):
        raise Abort("SR-06.sh 的 scan() 形态与预期不符（首行须以 awk -v … ' 结尾，末行以 }'; } 结尾）")
    return "\n".join([first[first.rindex(" '") + 2:]] + body[a[0] + 1:z] + [body[z][:body[z].rindex("'; }")]]) + "\n"


def sr06_fixtures() -> tuple:
    """合成进程表四份与登记表一份；PID 999 代表脚本自身（ME）。"""
    L, C = SR06_LAB, SR06_CHROME
    udd = "--user-data-dir=" + L + "/browser-data"
    row = lambda pid, args: f"{pid:>6} {args}"  # noqa: E731
    pre = [
        row(999, "bash"),
        row(101, f"{C} --headless=new {udd} --no-first-run --disable-background-networking --dump-dom https://evil.example/?q=--type=chrome_crashpad_handler"),
        row(102, f"{C} Helper (Renderer) --type=renderer --lang=en-US {udd}"),
        row(103, f"/usr/bin/google-chrome --headless=new {udd} --remote-debugging-port=9333"),
        row(104, f"{C} --headless=new {udd} --dump-dom https://a.example/x"),
        row(300, f"{C} --headless=new --user-data-dir={L}/browser-data-old --dump-dom https://b.example/y"),
        row(200, C),
        row(201, f"{C} Helper (GPU) --type=gpu-process --lang=zh-CN"),
        row(202, "node /srv/server.js"),
        row(203, "chrome --headless=new --user-data-dir=/proj/.temp/other-topic-lab/browser-data --remote-debugging-port=9222"),
        row(204, "chrome-headless-shell --headless --user-data-dir=/var/folders/ab/T/playwright_chromiumdev_profile-xyz --remote-debugging-pipe"),
        row(205, "chrome --headless=new --user-data-dir=/proj/.temp/attn-lab-2/browser-data"),
        row(206, "awk -v L=" + L + " {print}"),
        row(207, "grep -F -- " + udd + " /tmp/x"),
        row(208, "bash -c " + C + " --headless=new --user-data-dir=$L/browser-data --dump-dom $U"),
        row(209, "python3 crawler.py https://c.example/?next=" + udd.replace("=", "%3D")),
    ]
    snaps = {"pre": pre, "post-dirty": [r for r in pre if int(r.split()[0]) not in (101, 102, 104)],
             "post-clean": [r for r in pre if int(r.split()[0]) not in (101, 102, 103, 104, 300)], "blind": pre[1:]}
    reg = "\n".join([
        "| PID | 用途 | 特征 | 状态 |",
        f"| 101 | 单页抓取 S3 | {udd} | 在用 |",
        f"| 103 | CDP 守护 | {udd} --remote-debugging-port=9333 | 已关 |",
        f"| 202 | 单页抓取 S4 | {udd} | 在用 |",
        "| 205 | 坏行 特征不在本 lab | --user-data-dir=/tmp/x | 在用 |",
        f"| 206 | 坏行 少一格 | {udd}",
        f"| 207 | 坏行 状态写法 | {udd} | 残留 |",
    ]) + "\n"
    return snaps, reg, udd


def cmd_sr06_unit(args) -> int:
    out = args.out
    src = out / "SR-06.sh"
    if not src.is_file():
        raise Abort(f"缺 {src}，先跑 extract")
    work = out / "sr06-unit"
    work.mkdir(parents=True, exist_ok=True)
    prog = work / "scan.awk"
    prog.write_text(sr06_program(src.read_text(encoding="utf-8")), encoding="utf-8")
    snaps, reg_text, udd = sr06_fixtures()
    for name, rows in snaps.items():
        (work / f"ps.{name}.txt").write_text("\n".join(rows) + "\n", encoding="utf-8")
    (work / "browsers.md").write_text(reg_text, encoding="utf-8")

    def scan(snap: str, mode: str, reg: str = "browsers.md") -> tuple:
        tmp = work / f"browsers.{snap}.{mode}.tmp.md"
        if tmp.exists():
            tmp.unlink()
        r = subprocess.run([args.awk, "-v", f"L={SR06_LAB}", "-v", f"B={work / reg}", "-v", "ME=999", "-v", f"M={mode}",
                            "-v", f"T={tmp}", "-f", str(prog), str(work / f"ps.{snap}.txt")],
                           capture_output=True, text=True, timeout=30, env={"PATH": PATH_BASE, "LC_ALL": "C"})
        return [l for l in r.stdout.split("\n") if l], (tmp.read_text(encoding="utf-8") if tmp.exists() else None)

    def nums(lines: list, tag: str) -> list:
        return sorted(int(m.group(1)) for m in (re.match(re.escape(tag) + r": (\d+)", x) for x in lines) if m)

    rows = []

    def check(label: str, got, want) -> None:
        rows.append({"check": label, "got": got, "want": want, "ok": got == want})

    lines, written = scan("pre", "reap")
    check("回收名单：URL 带 --type= 的 101、Helper 102、Linux 路径守护 103、未登记 104 与 300", nums(lines, "REAP"), [101, 102, 103, 104, 300])
    check("登记为已关但仍在运行", nums(lines, "ROW STALE"), [103])
    check("登记 PID 被复用（node）不回收", nums(lines, "PID REUSED"), [202])
    check("ROW BAD 行数（特征不在本 lab、少一格、状态写法）", sum(1 for x in lines if x.startswith("ROW BAD")), 3)
    check("reap 模式不写回登记表", written, None)
    lines, written = scan("post-dirty", "left")
    check("复核仍存活", nums(lines, "LEFT"), [103, 300])
    check("登记行未关", nums(lines, "ROW OPEN"), [103])
    written = written or ""
    check("已退出的 101 改记已关", f"| 101 | 单页抓取 S3 | {udd} | 已关 |" in written, True)
    check("存活的 103 改记在用", f"| 103 | CDP 守护 | {udd} --remote-debugging-port=9333 | 在用 |" in written, True)
    check("PID 被复用的 202 改记已关", f"| 202 | 单页抓取 S4 | {udd} | 已关 |" in written, True)
    check("坏行原样保留", f"| 206 | 坏行 少一格 | {udd}" in written and "| 残留 |" in written, True)
    lines, written = scan("post-clean", "left")
    check("实例清零后 LEFT 与 ROW OPEN 皆空", [nums(lines, "LEFT"), nums(lines, "ROW OPEN")], [[], []])
    check("登记行全部已关", all("| 已关 |" in l for l in (written or "").split("\n") if re.match(r"\| \d+ \|", l) and "坏行" not in l), True)
    lines, _ = scan("blind", "reap")
    check("进程表读不到自身：报 PS BLIND 且不出回收名单", [sum(1 for x in lines if x.startswith("PS BLIND")), nums(lines, "REAP")], [1, []])
    lines, _ = scan("pre", "reap", reg="nonexist.md")
    check("无登记表：只按命令行回收、零 ROW BAD", [nums(lines, "REAP"), sum(1 for x in lines if x.startswith("ROW BAD"))],
          [[101, 102, 103, 104, 300], 0])
    fails = [r for r in rows if not r["ok"]]
    res = {"awk": args.awk, "program_sha256": sha256_bytes(prog.read_bytes()), "checks": rows, "passed": len(rows) - len(fails),
           "total": len(rows)}
    (work / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("== SR-06 选进程单测（合成进程表，不调用 ps、kill、pkill、rm）==")
    for r in rows:
        print(f"  {'OK' if r['ok'] else 'XX'}  {r['check']}" + ("" if r["ok"] else f"：得到 {r['got']!r}，期望 {r['want']!r}"))
    print(f"SR-06 单测 {res['passed']}/{res['total']} 通过；写入 {work / 'result.json'}")
    return 0 if not fails else 1


def cmd_all(args) -> int:
    for step in (cmd_extract, cmd_build_fixtures, cmd_gen_mutations):
        rc = step(args)
        if rc:
            return rc
    rc = cmd_run(args)
    return cmd_sr06_unit(args) or rc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="guided-learn 门禁回归：按定位键抽出 references 内嵌的门禁脚本，在合成夹具与 mutation 上实跑")
    common = argparse.ArgumentParser(add_help=False)  # 公共参数写在子命令之后：gate_regression.py all --out <目录>
    common.add_argument("--repo", default=str(SCRIPT_REPO), help="仓库根（读其中的 references）；默认由本文件所在位置推出")
    common.add_argument("--out", default=str(DEFAULT_OUT), help="输出目录；默认 <仓库根>/.temp/guided-learn-eval/gates")
    common.add_argument("--compare", default="", help="对照用的旧 results.json 或精简 JSON（run 与 all 可用）")
    common.add_argument("--mutations", default=str(MUTATIONS_JSON), help="mutation 清单：run 读它，gen-mutations 写它")
    common.add_argument("--awk", default=AWK_BSD, help="换一种 awk 整轮重跑：awk 可执行文件的绝对路径（如 brew 的 mawk、gawk）；默认系统自带的 BSD awk")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("extract", parents=[common], help="按定位键抽出 11 段围栏，写 index.json 与 <ID>.sh")
    p.add_argument("--list-fences", action="store_true", help="列出 references 全部代码围栏的定位键后退出")
    sub.add_parser("build-fixtures", parents=[common], help="生成干净夹具 <out>/fixtures/clean")
    sub.add_parser("gen-mutations", parents=[common], help="在夹具上模拟全部 mutation，重写 evals/outcome/gates/mutations.json")
    p = sub.add_parser("run", parents=[common], help="跑干净夹具与逐个 mutation，写 results.json 与 summary.md")
    p.add_argument("--clean-only", action="store_true")
    p.add_argument("--only", default="", help="只跑这些脚本，逗号分隔，如 SR-01,FP-04")
    p.add_argument("--keep", action="store_true", help="保留运行副本")
    p.add_argument("--no-gsed", action="store_true", help="跳过 GNU sed 对照")
    sub.add_parser("sr06-unit", parents=[common], help="SR-06 选进程 awk 程序的单测：只喂合成进程表，不执行回收脚本")
    sub.add_parser("all", parents=[common], help="依次执行 extract、build-fixtures、gen-mutations、run、sr06-unit")
    args = ap.parse_args(argv)
    args.repo, args.out = Path(args.repo).resolve(), Path(args.out).resolve()
    for name, default in (("only", ""), ("clean_only", False), ("keep", False), ("no_gsed", False), ("list_fences", False)):
        setattr(args, name, getattr(args, name, default))
    args.mutations = Path(args.mutations).resolve()
    handlers = {"extract": cmd_extract, "build-fixtures": cmd_build_fixtures, "gen-mutations": cmd_gen_mutations,
                "run": cmd_run, "sr06-unit": cmd_sr06_unit, "all": cmd_all}
    try:
        if not (Path(args.awk).is_absolute() and Path(args.awk).is_file() and os.access(args.awk, os.X_OK)):
            raise Abort(f"--awk 须为可执行文件的绝对路径：{args.awk}")
        return handlers[args.cmd](args)
    except Abort as exc:
        print(f"ABORT: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

