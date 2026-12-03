#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lint_skill.py：Agent Skill 仓库的指针、锚点、排版与计数 lint（只读、Python 3 标准库、零依赖）。

用途
    给 guided-learn 改版前后提供同一把尺子，可重复运行。检查项（--only 可选子集）：
      links       站内 Markdown / HTML 链接：目标文件存在，锚点按 GitHub slug 规则命中
      pointers    裸「短名 §N」文本指针可解析到存在的节；链接文字里的 §N 与锚点落点一致；
                  铁律 / 红线 / 硬律 N 指针在目标清单的编号范围内
      frontmatter SKILL.md frontmatter：name / description / license / compatibility 齐备，
                  description 不超过 1,024 字符（另报显示宽度，汉字占 2）
      layout      Markdown 一段一行：正文段落或列表项被手动折成多行即报
      evals       evals/*.json 计数与 README 声明对账（触发集正负例数、任务评测例数）
      mmd         assets/mermaid/*.mmd 头部四行溯源注释（source / slug / type / derived）
      extlinks    外链可达性（默认关闭，--links 启用；curl --max-time 20 --head，403/405 改 GET 重试）
输入
    --repo 指向的 Skill 仓库根目录（只读；不执行仓内任何脚本，不写仓库）。不传时由脚本位置推出：
    脚本所在目录向上第一个含 SKILL.md 的目录，所以从任意工作目录调用都行。
    默认扫描范围：SKILL.md、README.md、assets/README.md、references/*.md，以及 docs/ 与 evals/ 下的全部 Markdown
    （递归，含点开头的子目录，如 docs/.agents/knowledge-map.md、docs/research/ 与 evals/README.md；跳过 .git、node_modules、__pycache__、.venv、venv）。
输出
    默认人读文本；--json 输出 JSON（summary / by_check / findings / stats / exemptions / not_covered）
退出码
    0 无 error；1 有 error（--strict 下有 warning 也记 1）；2 用法或 IO 错误
用法
    python3 -I evals/scripts/lint_skill.py                          # 人读，仓库根取脚本位置推出的
    python3 -I evals/scripts/lint_skill.py --repo <仓根> --json     # 机器读，仓库根显式指定
    python3 -I evals/scripts/lint_skill.py --links                  # 含外链可达性
    python3 -I evals/scripts/lint_skill.py --only links,layout      # 子集
    python3 -I evals/scripts/lint_skill.py --selftest [--fixtures <目录>]   # 自检：合成夹具上做漏拦 / 误报双向核对
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
sys.dont_write_bytecode = True  # 不在仓库里留 __pycache__

import tempfile
import time
import unicodedata
from collections import OrderedDict, defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote

CHECKS = ['links', 'pointers', 'frontmatter', 'layout', 'evals', 'mmd', 'extlinks']
SEV_ORDER = {'error': 0, 'warn': 1, 'info': 2, 'exempt': 3}
SEV_LABEL = {'error': 'error', 'warn': 'warning', 'info': 'info', 'exempt': '豁免计数'}

# 指向仓外统一 RSI 仓库 protocol.md 的名字：离线不可核验，单独归类
EXTERNAL_NAMES = ['rsi 仓 references/protocol.md', '统一 RSI 协议', '统一协议', 'protocol.md']
EXTERNAL_FILE = 'EXTERNAL:ThreeFish-AI/rsi/references/protocol.md'
LAW_TARGET = {'铁律': ('SKILL.md', '铁律'), '红线': ('references/final-polish.md', '红线'),
              '硬律': ('references/lecture-format.md', '硬律')}
FM_FIELDS = ('name', 'description', 'license', 'compatibility')
FM_STANDARD = set(FM_FIELDS) | {'metadata', 'allowed-tools'}
MMD_KEYS = ('source', 'slug', 'type', 'derived')
DOCS_SKIP_DIRS = {'.git', 'node_modules', '__pycache__', '.venv', 'venv'}

FENCE_RE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
HEADING_RE = re.compile(r'^ {0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$')
SECNUM_RE = re.compile(r'^(\d+(?:\.\d+)*[a-z]?)\.?[ \t]+')
INLINE_CODE_RE = re.compile(r'(`+)(.+?)\1')
LINK_RE = re.compile(r"(?<!\\)\[((?:[^\[\]\\]|\\.)*)\]\(\s*(<[^>]*>|[^)\s]+)(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*\)")
LINKDEF_RE = re.compile(r'^ {0,3}\[([^\]\n]+)\]:\s*(<[^>]*>|\S+)')
HTML_ATTR_RE = re.compile(r'\b(href|src|srcset)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')')
ID_ATTR_RE = re.compile(r'\b(?:id|name)\s*=\s*"([^"]+)"')
SEC = r'\d+(?:\.\d+)*[a-z]?'
PTR_RE = re.compile(r'§\s?(' + SEC + r')(?:\s*(?:[–—~]|-|到|至)\s*§?\s*(' + SEC + r'))?')
CONT_RE = re.compile(r'^(?:[\s、与和及/或]|§|\d|\.|[a-z]|–|—|-|~|到|至)*$')
LAW_RE = re.compile(r'(铁律|红线|硬律)\s?(\d+)')
PHASE_RE = re.compile(r'^Phase (\d) · (.+?)（读 (.+)）$')
URL_RE = re.compile(r'(?<![(\["<>=])https?://[^\s)\]>"\'`,;]+')
QUOTE_RE = re.compile(r'^[ \t]*>[ \t]?')
LIST_RE = re.compile(r'^([-*+]|[0-9]+[.)])([ \t]+|$)')
BLOCKISH_RE = re.compile(r'^(#+([ \t]|$)|\||\[[^]]+\]:|\[![A-Za-z]+\]|[-*_=][-*_= \t]*$)')
IMAGE_RE = re.compile(r'^\[?!\[.*\)[ \t]*$')
HARD_BREAK_RE = re.compile(r'(\\|  |<br *\/?>)$')
HTML_OPEN_RE = re.compile(r'^<\/?[A-Za-z][A-Za-z0-9-]*([ \t\/][^>]*)?>')
LINK_PLAIN_RE = re.compile(r'!?\[([^\]]*)\]\([^)]*\)')
TAG_RE = re.compile(r'<[^>]+>')
SRC_PTR_RE = re.compile(r'((?:[\w.\-]+/)*[\w.\-]+\.(?:md|json|mmd))\s*§\s*(\d+(?:\.\d+)*[a-z]?|[^§@;；()（）]+)')

LAYOUT_EXEMPTIONS = [
    'fenced code block（``` 或 ~~~ 围栏内）与缩进代码块（空行之后缩进 ≥ 4 空格的非列表行）',
    '表格行（行首 |）、frontmatter（首尾 --- / +++ 之间）、数学块（$$ 起始）',
    'HTML 块（行首为完整标签后到空行止；跨多行开标签到以 > 收尾的行止）与 HTML 注释',
    'ATX 标题、setext 下划线、thematic break、链接引用定义 [id]: url、脚注定义 [^n]:、GitHub alert 标记行（> [!NOTE] 等）、独立图片 / badge 行',
    '列表标记行（- * + 或 N. N)）作为新块起始；上一行以显式 Hard Line Break 收尾（行尾反斜杠、行尾双空格、<br>）时不判续行',
    '引用块内连续 `>` 行之间的续行：按任务口径只计数、不计退出码（维护者规范本身判违规，--strict 可升级为 error）',
]

NOT_COVERED = [
    '语义级重复规则分歧：同一规则在多处数值或枚举不一致（如类比句数 1–2 对 1–3、列表条数 2–5 对 2–7），lint 只查指针能否解析，不比对规则内容',
    '裸 §N 的语义落点：目标节存在、但按默认读法落到语义不符的节（如 final-polish 的 §1 / §2 实指精读笔记章号），只有「同句已有同名 §N 链接指向他文件」一种形态有启发式告警',
    '成文规范（Plain Language、术语保留英文、破折号与 AI 腔）与 Content Currency（正文现行态）：不查',
    'README 的行为性声明（宿主兼容、技能清单扫描时机等）是否属实：只对账 evals 计数',
    '「§X 第 N 步 / 条 / 段」类指针、doi: 形式的参考文献题录、跨仓指针（rsi 仓 protocol.md）的节号：不查，跨仓只计数',
    '锚点粒度：链接文字点名的子条没有独立标题、只能落到父节顶部，不算问题',
    '.mmd 溯源注释里的修订号（@ HEAD sha）是否可解析、visual-check 回执、SHA-256 登记值：不查',
    '外链 403 / 429 只能标为「需人工确认」，分不清反爬与失效；slug 规则按本仓已验证的近似规则实现，不调用 GitHub',
]


# ---------------------------------------------------------------- 基础工具
def strip_quote(s):
    q = 0
    while True:
        m = QUOTE_RE.match(s)
        if not m:
            return s, q
        s = s[m.end():]
        q += 1


def indent_of(s):
    n = 0
    for ch in s:
        if ch == ' ':
            n += 1
        elif ch == '\t':
            n += 4
        else:
            break
    return n


def mask_inline_code(s):
    """行内代码段替换为等长空格，返回 (masked, [(start, end)])。"""
    out = list(s)
    spans = []
    last = -1
    for m in INLINE_CODE_RE.finditer(s):
        a, b = m.span()
        if a < last:
            continue
        spans.append((a, b))
        last = b
        for i in range(a, b):
            out[i] = ' '
    return ''.join(out), spans


def plain(text):
    """标题纯文本：链接只留文字、去 HTML 标签、去转义与强调 / 代码标记。"""
    s = LINK_PLAIN_RE.sub(r'\1', text)
    s = TAG_RE.sub('', s)
    s = re.sub(r'\\(.)', r'\1', s)
    return s.replace('`', '').replace('*', '')


def gh_slug(text):
    """GitHub 标题锚点 slug（本仓 109 条锚点已验证的近似规则）：小写、只留字母数字空格 - _、空格转 -。"""
    keep = [ch for ch in text.strip().lower()
            if ch in ' -_' or unicodedata.category(ch)[0] in ('L', 'N', 'M')]
    return ''.join(keep).replace(' ', '-')


def dedupe(s, counter):
    n = counter.get(s, 0)
    counter[s] = n + 1
    return s if n == 0 else '%s-%d' % (s, n)


def display_width(s):
    """显示宽度：East Asian Wide / Fullwidth 记 2，组合字符与零宽字符记 0，其余记 1。"""
    w = 0
    for ch in s:
        if unicodedata.combining(ch):
            continue
        if unicodedata.east_asian_width(ch) in ('W', 'F'):
            w += 2
        elif unicodedata.category(ch) != 'Cf':
            w += 1
    return w


def frontmatter_range(lines):
    """返回 frontmatter 末行号（1 起）；无 frontmatter 返回 None；有起始无闭合返回 -1。"""
    if not lines or not re.match(r'^(---|\+\+\+)[ \t]*$', lines[0]):
        return None
    for i in range(1, len(lines)):
        if re.match(r'^(---|\.\.\.|\+\+\+)[ \t]*$', lines[i]):
            return i + 1
    return -1


def fence_map(lines):
    """每行是否处于代码围栏内（开、闭围栏行本身也算在围栏内）。"""
    res = []
    fence = None
    for raw in lines:
        m = FENCE_RE.match(raw)
        if fence is None:
            if m and not (m.group(1)[0] == '`' and '`' in m.group(2)):
                fence = (m.group(1)[0], len(m.group(1)))
                res.append(True)
            else:
                res.append(False)
        else:
            res.append(True)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= fence[1] and m.group(2).strip() == '':
                fence = None
    return res


def layout_scan(lines, fences, fm_end):
    """逐行分类，返回 {行号: (kind, 引用深度, 是否续行)}。

    kind 取 frontmatter / code / math / html / blank / image / block（标题、表格、定义行、alert、分隔线）/ prose / list。
    判定口径移植维护者《Markdown 源码排版规范》的 awk 检测器：正文行紧跟正文或列表标记行、中间无空行、
    上一行未以显式 Hard Line Break 收尾、且本行引用深度不高于上一行，即判续行。
    """
    rows = {}
    f = ''
    m = False
    h = 0            # 0 无；1 HTML 块（到空行止）；2 HTML 注释；3 跨多行 HTML 开标签
    p = False
    pq = 0
    icode = False
    after_blank = True
    for i, raw in enumerate(lines, 1):
        prev_p, p = p, False    # 块级行一律清 p；只有正文 / 列表行在分支末尾重新置位
        if fm_end and i <= fm_end:
            rows[i] = ('frontmatter', 0, False)
            icode = False
            after_blank = False
            continue
        s, q = strip_quote(raw)
        t = s.lstrip()
        ind = indent_of(s)
        if f:
            rows[i] = ('code', q, False)
            if t.startswith(f) and re.match(r'^[`~]+[ \t]*$', t):
                f = ''
            after_blank = False
            continue
        if m:
            rows[i] = ('math', q, False)
            if '$$' in t:
                m = False
            after_blank = False
            continue
        if h == 2:
            rows[i] = ('html', q, False)
            if '-->' in t:
                h = 0
            after_blank = False
            continue
        if h == 3:
            rows[i] = ('html', q, False)
            if t.endswith('>'):
                h = 1
            after_blank = False
            continue
        is_list = bool(LIST_RE.match(t))
        if t == '':
            rows[i] = ('blank', q, False)
            h = 0
            icode = False
            after_blank = True
            continue
        if h:
            rows[i] = ('html', q, False)
            after_blank = False
            continue
        if icode:
            if ind >= 4:
                rows[i] = ('code', q, False)
                after_blank = False
                continue
            icode = False
        if ind >= 4 and after_blank and not is_list:
            icode = True
            rows[i] = ('code', q, False)
            after_blank = False
            continue
        fm_ = re.match(r'^(`{3,}|~{3,})', t)
        if fm_:
            rows[i] = ('code', q, False)
            f = fm_.group(1)
        elif t.startswith('$$'):
            rows[i] = ('math', q, False)
            m = t.count('$$') % 2 == 1
        elif t.startswith('<!--'):
            rows[i] = ('html', q, False)
            h = 0 if '-->' in t else 2
        elif HTML_OPEN_RE.match(t) and (t.endswith('>') or '>' not in t):
            rows[i] = ('html', q, False)
            h = 1 if t.endswith('>') else 3
        elif IMAGE_RE.match(t) or BLOCKISH_RE.match(t):
            rows[i] = ('block' if BLOCKISH_RE.match(t) else 'image', q, False)
        else:
            cont = bool(prev_p and not is_list and q <= pq)
            rows[i] = ('list' if is_list else 'prose', q, cont)
            p = not bool(HARD_BREAK_RE.search(raw))
            pq = q
            after_blank = False
            continue
        after_blank = False
    return rows


def nearest(look, names):
    """look 中离末尾最近的短名（只在句号后找），返回 ((位置, 名字, 文件) 或 None, 句号后的片段)。"""
    cut = look.rfind('。')
    look = look[cut + 1:]
    best = None
    for f, nms in names:
        for nm in nms:
            k = look.rfind(nm)
            if k >= 0 and (best is None or k + len(nm) > best[0] + len(best[1])):
                best = (k, nm, f)
    return best, look


def explicit_file(ctx, names):
    best, look = nearest(ctx, names)
    if best and CONT_RE.match(look[best[0] + len(best[1]):]):
        return best[1], best[2]
    return None


def _has(doc, ptr):
    return all(n in doc.sections for n in (ptr['start'], ptr['end']) if n)


# ---------------------------------------------------------------- 单文件解析
class Doc(object):
    def __init__(self, repo, rel):
        self.repo, self.rel = repo, rel
        with open(os.path.join(repo, rel), encoding='utf-8') as fh:
            self.text = fh.read().replace('\r\n', '\n')
        self.lines = self.text.split('\n')
        if self.lines and self.lines[-1] == '':
            self.lines.pop()
        self.fences = fence_map(self.lines)
        self.fm_end = frontmatter_range(self.lines)
        self.headings, self.sections = [], OrderedDict()
        self.template_secs, self.html_anchors = set(), set()
        self.items = defaultdict(list)
        self.laws, self.links, self.ptrs = [], [], []
        self.line_links, self.M, self.head_text, self.rows = {}, {}, {}, {}
        self._parse()

    def skip(self, i):
        return self.fences[i - 1] or bool(self.fm_end and self.fm_end > 0 and i <= self.fm_end)

    def cite(self, i):
        """参考文献节或 IEEE 条目里的 §（如 "§6.8 Soft line breaks"）是引文不是指针。"""
        t = strip_quote(self.lines[i - 1])[0].lstrip()
        head = plain(self.head_text.get(i, ''))   # 取纯文本：标题里 references/... 链接目标不算参考文献节
        return bool(re.search(r'(?i)参考|\breferences?\b|bibliography', head)) or bool(re.match(r'^\[\d+\]\s', t))

    def _parse(self):
        lines, fences = self.lines, self.fences
        self.rows = layout_scan(lines, fences, self.fm_end if self.fm_end and self.fm_end > 0 else 0)
        bs = {}
        for i in sorted(self.rows):
            kind, q, cont = self.rows[i]
            if kind in ('prose', 'list'):
                bs[i] = bs.get(i - 1, i) if cont else i
        self.block_start = bs
        # 标题、节号、编号列表项、代码块模板节号、HTML 锚点
        gc, gr, hidx = {}, {}, None
        for i, raw in enumerate(lines, 1):
            t = strip_quote(raw)[0].lstrip()
            m = HEADING_RE.match(t)
            if fences[i - 1]:
                if m:
                    sm = SECNUM_RE.match(m.group(2).strip())
                    if sm:
                        self.template_secs.add(sm.group(1))
                continue
            if self.skip(i):
                continue
            if m:
                text = m.group(2).strip()
                h = OrderedDict(line=i, level=len(m.group(1)), text=text,
                                slug=dedupe(gh_slug(plain(text)), gc), slug_raw=dedupe(gh_slug(text), gr), num=None)
                sm = SECNUM_RE.match(plain(text)) or SECNUM_RE.match(text)
                if sm:
                    h['num'] = sm.group(1)
                    self.sections.setdefault(h['num'], []).append(h)
                self.headings.append(h)
                hidx = len(self.headings) - 1
                self.head_text[i] = text
                continue
            self.head_text[i] = self.headings[hidx]['text'] if hidx is not None else ''
            if self.rows[i][0] in ('prose', 'list'):
                im = re.match(r'^(\d+)\. ', t)
                if im and hidx is not None:
                    self.items[hidx].append((int(im.group(1)), i))
        # 链接与掩码串（strict 连含 § 的链接文字一并遮蔽，loose 保留链接文字）
        for i, raw in enumerate(lines, 1):
            if self.skip(i):
                continue
            masked, _ = mask_inline_code(raw)
            self.html_anchors.update(ID_ATTR_RE.findall(masked))
            recs = []
            for m in LINK_RE.finditer(masked):
                target = m.group(2)
                if target.startswith('<') and target.endswith('>'):
                    target = target[1:-1]
                recs.append(dict(file=self.rel, line=i, col=m.start() + 1, syntax='md', text=m.group(1), target=target,
                                 span=list(m.span()), text_span=[m.start(), m.start() + 1 + len(m.group(1))], sec_ptrs=[]))
            for m in HTML_ATTR_RE.finditer(masked):
                gi = 2 if m.group(2) is not None else 3
                val = m.group(gi)
                cands = [val] if m.group(1) != 'srcset' else [c.strip().split(' ')[0] for c in val.split(',') if c.strip()]
                for c in cands:
                    recs.append(dict(file=self.rel, line=i, col=m.start(gi) + 1, syntax='html', text='@' + m.group(1),
                                     target=c, span=[m.start(gi), m.end(gi)], text_span=None, sec_ptrs=[]))
            for m in LINKDEF_RE.finditer(strip_quote(raw)[0].lstrip()):
                target = m.group(2)
                recs.append(dict(file=self.rel, line=i, col=1, syntax='def', text=m.group(1),
                                 target=target[1:-1] if target.startswith('<') else target, span=None, text_span=None, sec_ptrs=[]))
            for r in recs:
                t = r['target']
                if re.match(r'^(https?:)?//', t) or t.startswith('www.'):
                    r['kind'] = 'external'
                elif t.startswith('#'):
                    r['kind'], r['path'], r['fragment'] = 'inpage', '', unquote(t[1:])
                elif re.match(r'^[a-z][a-z0-9+.-]*:', t):
                    r['kind'] = 'other'
                else:
                    p_, _, f_ = t.partition('#')
                    r['kind'], r['path'], r['fragment'] = 'file', unquote(p_).split('?')[0], unquote(f_)
            self.line_links[i] = recs
            self.links.extend(recs)
            strict, loose = list(masked), list(masked)
            for r in recs:
                if r['syntax'] == 'md':
                    a, b = r['span']
                    for k in range(a + 1 + len(r['text']), min(b, len(strict))):
                        strict[k] = loose[k] = ' '
                    if '§' in r['text']:
                        for k in range(a, min(a + 1 + len(r['text']), len(strict))):
                            strict[k] = ' '
                elif r['syntax'] == 'html':
                    a, b = r['span']
                    for k in range(a, min(b, len(strict))):
                        strict[k] = loose[k] = ' '
            self.M[i] = (''.join(strict), ''.join(loose))
        # 文本指针与铁律 / 红线 / 硬律指针（上下文取整段：续行并回所属块）
        for i in range(1, len(lines) + 1):
            kind = self.rows[i][0]
            if kind not in ('prose', 'list', 'block'):
                continue
            strict, loose = self.M[i]
            b0 = self.block_start.get(i, i)
            pre_s = ''.join(self.M[k][0] for k in range(b0, i))
            pre_l = ''.join(self.M[k][1] for k in range(b0, i))
            for m in PTR_RE.finditer(loose):
                p = m.start()
                holder = next((r for r in self.line_links[i] if r['syntax'] == 'md'
                               and r['text_span'][0] <= p < r['text_span'][1]), None)
                if holder is not None:
                    holder['sec_ptrs'].append(m)
                    continue
                rec = dict(file=self.rel, line=i, col=p + 1, raw=m.group(0), start=m.group(1), end=m.group(2),
                           ctx_s=pre_s + strict[:p], ctx_l=pre_l + loose[:p],
                           before=loose[max(0, p - 24):p], after=loose[m.end():m.end() + 16],
                           how=None, target=None, status=None, alt=[], why=None, shadow=None)
                if self.cite(i):
                    rec['status'] = 'citation'
                self.ptrs.append(rec)
            for lm in LAW_RE.finditer(loose):
                self.laws.append(dict(file=self.rel, line=i, kind=lm.group(1), n=int(lm.group(2)),
                                      before=loose[max(0, lm.start() - 30):lm.start()], after=loose[lm.end():lm.end() + 20]))


def short_names(docs):
    """短名表：references/ 下的文件名主干；有编号节的其它文件用路径与主干。"""
    names = []
    for rel, d in docs.items():
        stem = os.path.splitext(os.path.basename(rel))[0]
        if rel.startswith('references/'):
            names.append((rel, [stem]))
        elif d.sections:
            names.append((rel, [rel, stem]))
    return names


def resolve_link(repo, docs, r):
    """站内链接：目标文件存在性 + 锚点命中。docs 会被按需补入范围外的 .md 目标（只供锚点核验）。"""
    if r['kind'] in ('external', 'other'):
        return
    if r['kind'] == 'inpage':
        r['resolved'], r['exists'] = r['file'], True
    else:
        rp = os.path.normpath(os.path.join(os.path.dirname(r['file']), r['path'])).replace(os.sep, '/')
        r['resolved'] = rp
        r['inside'] = not rp.startswith('..')
        r['exists'] = r['inside'] and os.path.exists(os.path.join(repo, rp))
    if not r.get('fragment') or not r['exists']:
        return
    doc = docs.get(r['resolved'])
    if doc is None:
        if r['resolved'].endswith('.md') and os.path.isfile(os.path.join(repo, r['resolved'])):
            try:
                doc = Doc(repo, r['resolved'])
            except (OSError, UnicodeDecodeError):
                doc = None
            if doc is not None:
                docs[r['resolved']] = doc
    if doc is None:
        r['anchor'] = 'line' if re.match(r'^l\d+', r['fragment'], re.I) else 'unchecked'
        return
    hit = [h for h in doc.headings if h['slug'] == r['fragment'] or h['slug_raw'] == r['fragment']]
    if hit:
        r['anchor'], r['hit'] = 'ok', hit[0]
    elif r['fragment'] in doc.html_anchors:
        r['anchor'] = 'ok'
        r['hit'] = {'num': None, 'text': '(HTML id/name)'}
    elif any(h['slug'].lower() == r['fragment'].lower() or h['slug_raw'].lower() == r['fragment'].lower()
             for h in doc.headings):
        r['anchor'] = 'case'
    else:
        r['anchor'] = 'miss'


def resolve_ptr(docs, names, ptr, pcx):
    """定目标文件并核验节号存在性。

    reference 文件：explicit（短名紧邻）优先；否则默认指向本文件；本文件无该节才回落到同一句里更早的短名。
    SKILL.md：explicit → 同句短名 → 所在 Phase 标题「读 …」清单（多文件都有该节号才判 ambiguous）。
    """
    if ptr['status'] == 'citation':
        return
    doc = docs[ptr['file']]
    best, look = nearest(ptr['ctx_s'], names)
    explicit = (best[1], best[2]) if best and CONT_RE.match(look[best[0] + len(best[1]):]) else None
    best2, look_l = nearest(ptr['ctx_l'], names)
    sentence = (best2[1], best2[2]) if best2 and not (explicit and best2[2] == explicit[1]) else None
    cand = [('explicit', explicit[1] if explicit else None)]
    if doc.sections:
        cand.append(('default-current', ptr['file']))
    cand.append(('sentence', sentence[1] if sentence else None))
    ctx = pcx.get(ptr['line']) if ptr['file'] == 'SKILL.md' else None
    for f in (ctx['files'] if ctx else []):
        cand.append(('phase-heading', f))
    if explicit and explicit[1] != EXTERNAL_FILE and explicit[1] in docs and not _has(docs[explicit[1]], ptr):
        ptr['status'] = 'missing'
        ptr['why'] = '短名「%s」所指的 %s 没有 §%s' % (explicit[0], explicit[1], ptr['start'])
        return
    tried, hits = set(), []
    for how, f in cand:
        if not f or f in tried:
            continue
        tried.add(f)
        if f == EXTERNAL_FILE or (f in docs and _has(docs[f], ptr)):
            hits.append((how, f))
    if not hits:
        pool = [ptr['file']] + [c[1] for c in cand if c[1] and c[1] != EXTERNAL_FILE]
        if any(f in docs and ptr['start'] in docs[f].template_secs for f in pool):
            ptr['status'] = 'template'
        else:
            ptr['status'] = 'missing'
        return
    ptr['how'], ptr['target'] = hits[0]
    how = hits[0][0]
    if ptr['target'] == EXTERNAL_FILE:
        ptr['status'] = 'external'
        return
    others = [h[1] for h in hits[1:] if h[1] != ptr['target']]
    ptr['alt'] = others
    if how == 'explicit':
        ptr['status'] = 'ok'
    elif how == 'default-current':
        ptr['status'] = 'ok'
        for f, nms in names:   # 同句已有「他文件短名 §同号」，裸指针按默认读法落到本文件，疑错位
            if f in (ptr['file'], EXTERNAL_FILE):
                continue
            for nm in nms:
                if re.search(re.escape(nm) + r'\s?§\s?' + re.escape(ptr['start']) + r'(?![\d.a-z])', look_l):
                    ptr['status'], ptr['shadow'] = 'shadowed', '%s §%s' % (nm, ptr['start'])
    elif how == 'sentence':
        ptr['status'] = 'context'
    else:
        ptr['status'] = 'ambiguous' if others else 'context'


def phase_context(doc, names):
    """SKILL.md：Phase 小节（标题行至下一标题前）的读取清单上下文。"""
    ctx = {}
    for idx, h in enumerate(doc.headings):
        if h['level'] != 3:
            continue
        m = PHASE_RE.match(plain(h['text']))
        if not m:
            continue
        end = doc.headings[idx + 1]['line'] - 1 if idx + 1 < len(doc.headings) else len(doc.lines)
        files = []
        strict = doc.M[h['line']][0]
        for pm in PTR_RE.finditer(strict):
            e = explicit_file(strict[:pm.start()], names)
            if e and e[1] != EXTERNAL_FILE and e[1] not in files:
                files.append(e[1])
        for r in doc.line_links.get(h['line'], []):
            if r['kind'] == 'file' and not r.get('fragment') and r.get('exists') and r['resolved'] not in files:
                files.append(r['resolved'])
        for ln in range(h['line'], end + 1):
            ctx[ln] = {'phase': int(m.group(1)), 'files': files}
    return ctx


# ---------------------------------------------------------------- 检查项
def check_links(repo, docs, add, stats):
    ext = OrderedDict()
    snapshot = list(docs.values())    # 只统计 scope 内文件；resolve_link 之后 docs 可能被补入范围外目标
    all_links = [r for d in snapshot for r in d.links]
    for r in all_links:
        resolve_link(repo, docs, r)
        if r['kind'] == 'external':
            ext.setdefault(r['target'], []).append('%s:%d' % (r['file'], r['line']))
    for d in snapshot:
        rel = d.rel
        for i, raw in enumerate(d.lines, 1):
            if d.skip(i):
                continue
            masked, _ = mask_inline_code(raw)
            here = [r['target'] for r in d.line_links[i] if r['kind'] == 'external']
            for m in URL_RE.finditer(masked):
                u = m.group(0).rstrip('.。')
                if not any(t.startswith(u) or u.startswith(t) for t in here):
                    ext.setdefault(u, []).append('%s:%d(bare)' % (rel, i))
    internal = [r for r in all_links if r['kind'] in ('file', 'inpage')]
    anch = [r for r in internal if r.get('fragment') and r.get('exists')]
    for r in internal:
        if r['kind'] == 'file':
            if not r.get('inside'):
                add('links', 'error', 'link-escape-repo', r['file'], r['line'], '链接目标逃出仓根：%s' % r['target'])
            elif not r['exists']:
                add('links', 'error', 'link-missing-file', r['file'], r['line'], '链接目标文件不存在：%s' % r['target'])
        if r.get('fragment') and r.get('exists'):
            a = r.get('anchor')
            where = '目标 %s%s' % (r['resolved'], '#' + r['fragment'])
            if a == 'miss':
                add('links', 'error', 'link-anchor-miss', r['file'], r['line'], '锚点未命中（%s 下没有这个标题 slug）' % where)
            elif a == 'case':
                add('links', 'warn', 'link-anchor-case', r['file'], r['line'], '锚点仅大小写不同（%s）' % where)
            elif a in ('unchecked', 'line'):
                add('links', 'info', 'link-anchor-unchecked', r['file'], r['line'], '锚点不核验（目标非 Markdown，或为行号锚 %s）' % where)
    stats['links'] = OrderedDict(total=len(all_links), internal=len(internal),
                                 file_anchor=sum(1 for r in internal if r['kind'] == 'file' and r.get('fragment')),
                                 file_only=sum(1 for r in internal if r['kind'] == 'file' and not r.get('fragment')),
                                 inpage=sum(1 for r in internal if r['kind'] == 'inpage'),
                                 anchor_checked=len(anch), external=len(all_links) - len(internal), unique_external=len(ext))
    stats['links']['external_urls'] = ext


def check_pointers(docs, all_docs, names, pcx, add, stats):
    st_ct, how_ct = defaultdict(int), defaultdict(int)
    n_linktext = 0

    def ctx(p):
        return '；上下文 …%s«%s»%s…' % (p['before'], p['raw'], p['after'])

    for rel, d in docs.items():
        for p in d.ptrs:
            resolve_ptr(docs, names, p, pcx)
            st_ct[p['status']] += 1
            how_ct[p['how'] or '-'] += 1
            sv = p['status']
            if sv == 'missing':
                add('pointers', 'error', 'pointer-missing', rel, p['line'],
                    '裸「%s」无法解析到存在的节：%s%s' % (p['raw'], p['why'] or '所在文件、句内短名与 Phase 标题读取清单里都没有该节', ctx(p)))
            elif sv == 'template':
                add('pointers', 'warn', 'pointer-template', rel, p['line'],
                    '裸「%s」的节号只出现在代码块模板的标题里，正文没有该节%s' % (p['raw'], ctx(p)))
            elif sv == 'context':
                via = {'sentence': '同一句里更早出现的短名', 'phase-heading': '所在 Phase 标题的读取清单'}.get(p['how'], p['how'])
                add('pointers', 'warn', 'pointer-context', rel, p['line'],
                    '裸「%s」靠%s解析到 %s，建议补短名%s' % (p['raw'], via, p['target'], ctx(p)))
            elif sv == 'ambiguous':
                add('pointers', 'warn', 'pointer-ambiguous', rel, p['line'],
                    '裸「%s」所在 Phase 标题的读取清单里 %s 与 %s 都有该节，无法机械判定目标%s' % (p['raw'], p['target'], '、'.join(p['alt']), ctx(p)))
            elif sv == 'shadowed':
                add('pointers', 'warn', 'pointer-shadowed', rel, p['line'],
                    '同句已有「%s」指向他文件，裸「%s」按默认读法落到本文件，疑错位%s' % (p['shadow'], p['raw'], ctx(p)))
        for r in d.links:
            sp = r.pop('sec_ptrs', None)
            if not sp or r['kind'] in ('external', 'other'):
                continue
            n_linktext += len(sp)
            n = sp[0].group(1)
            if r.get('anchor') == 'ok':
                hit = r['hit'].get('num')
                if hit == n:
                    continue
                if hit and n.startswith(hit + '.'):
                    add('pointers', 'warn', 'link-text-coarse', rel, r['line'],
                        '链接文字点名 §%s，锚点落在父节 §%s（标题「%s」）' % (n, hit, r['hit']['text']))
                else:
                    add('pointers', 'error', 'link-text-mismatch', rel, r['line'],
                        '链接文字写 §%s，锚点却落到 §%s（标题「%s」）' % (n, hit, r['hit']['text']))
            elif r['kind'] in ('file', 'inpage') and r.get('exists') and not r.get('fragment'):
                doc = all_docs.get(r['resolved'])
                if doc is not None and n not in doc.sections and n not in doc.template_secs:
                    add('pointers', 'error', 'link-text-missing-section', rel, r['line'],
                        '链接文字写 §%s，目标文件 %s 没有该节' % (n, r['resolved']))
    n_law = 0
    for rel, d in docs.items():
        for lw in d.laws:
            n_law += 1
            tf = LAW_TARGET[lw['kind']][0]
            best, look = nearest(lw['before'], names)
            if best and re.fullmatch(r'[\s、与和及/或]*', look[best[0] + len(best[1]):]) and best[2] != EXTERNAL_FILE:
                tf = best[2]
            if tf not in docs:
                add('pointers', 'warn', 'law-index-missing', rel, lw['line'],
                    '「%s %d」的目标文件 %s 不在扫描范围，无法核验' % (lw['kind'], lw['n'], tf))
                continue
            doc = docs[tf]
            idx = [k for k, h in enumerate(doc.headings) if LAW_TARGET[lw['kind']][1] in h['text']]
            have = sorted(set(x for k in idx for x, _ in doc.items.get(k, [])))
            if not have:
                add('pointers', 'warn', 'law-index-missing', rel, lw['line'],
                    '「%s %d」：%s 里找不到「%s」标题下的编号清单，无法核验' % (lw['kind'], lw['n'], tf, LAW_TARGET[lw['kind']][1]))
            elif lw['n'] not in have:
                add('pointers', 'error', 'law-missing', rel, lw['line'],
                    '「%s %d」越界：%s 的%s编号只有 %s' % (lw['kind'], lw['n'], tf, lw['kind'], '、'.join(str(x) for x in have)))
    stats['pointers'] = OrderedDict(plain=len([p for d in docs.values() for p in d.ptrs]),
                                    by_status=OrderedDict(sorted(st_ct.items())), by_how=OrderedDict(sorted(how_ct.items())),
                                    link_text=n_linktext, laws=n_law,
                                    template_secs={rel: sorted(d.template_secs) for rel, d in docs.items() if d.template_secs})


def check_layout(docs, add, stats):
    per = OrderedDict()
    n_body = n_quote = n_lines = 0
    for rel, d in docs.items():
        for i in sorted(d.rows):
            kind, q, cont = d.rows[i]
            if kind in ('prose', 'list'):
                n_lines += 1
            if not cont:
                continue
            prev = i - 1
            while d.rows[prev][0] not in ('prose', 'list'):
                prev -= 1
            excerpt = '…%s⏎%s…' % (d.lines[prev - 1].strip()[-14:], d.lines[i - 1].strip()[:26])
            if q > 0 and d.rows[prev][1] > 0:
                n_quote += 1
                add('layout', 'exempt', 'hardwrap-quote', rel, i, '引用块内连续 `>` 行（任务口径豁免，只计数）：%s' % excerpt, prev_line=prev)
            else:
                n_body += 1
                add('layout', 'error', 'hardwrap', rel, i, '续行应并回第 %d 行：%s' % (prev, excerpt), prev_line=prev)
            per.setdefault(rel, [0, 0])
            per[rel][0 if not (q > 0 and d.rows[prev][1] > 0) else 1] += 1
    stats['layout'] = OrderedDict(prose_list_lines=n_lines, hardwrap=n_body, hardwrap_quote=n_quote,
                                  by_file=OrderedDict((k, {'hardwrap': v[0], 'hardwrap_quote': v[1]}) for k, v in per.items()))


def parse_frontmatter(lines, fm_end):
    """极简 YAML：key: value 一行一个字段；块标量与缩进续行以空格拼接。返回 (OrderedDict, [(行号, code, 说明)])。"""
    fm, errs, key = OrderedDict(), [], None
    for off, ln in enumerate(lines[1:fm_end - 1]):
        lineno = off + 2
        if not ln.strip() or ln.lstrip().startswith('#'):
            continue
        m = re.match(r'^([A-Za-z0-9_-]+):[ \t]*(.*)$', ln)
        if m:
            key, val = m.group(1), m.group(2).strip()
            if key in fm:
                errs.append((lineno, 'frontmatter-duplicate-key', '字段 %s 重复出现' % key))
                key = None
            elif val in ('>', '|', '>-', '|-', '>+', '|+'):
                fm[key] = ''
            else:
                fm[key] = val[1:-1] if len(val) >= 2 and val[0] == val[-1] and val[0] in '"\'' else val
                if val.startswith(('[', '{')):
                    errs.append((lineno, 'frontmatter-parse', '字段 %s 是列表 / 对象，本工具不支持' % key))
        elif key is not None and ln[:1] in (' ', '\t'):
            fm[key] = (fm[key] + ' ' + ln.strip()).strip()
        else:
            errs.append((lineno, 'frontmatter-parse', '无法解析的 frontmatter 行'))
    return fm, errs


def check_frontmatter(docs, add, stats, fm):
    rel = 'SKILL.md'
    if rel not in docs:
        add('frontmatter', 'error', 'frontmatter-missing', rel, 1, 'SKILL.md 不存在')
        return
    d = docs[rel]
    if d.fm_end == -1:
        add('frontmatter', 'error', 'frontmatter-unclosed', rel, 1, 'frontmatter 起始分隔符之后没有闭合的 ---')
        return
    if not d.fm_end:
        add('frontmatter', 'error', 'frontmatter-missing', rel, 1, 'SKILL.md 没有 frontmatter（首行须为 ---）')
        return
    for lineno, code, msg in d.fm_errs:
        add('frontmatter', 'error', code, rel, lineno, msg)
    line_of = {}
    for off, ln in enumerate(d.lines[1:d.fm_end - 1], 2):
        m = re.match(r'^([A-Za-z0-9_-]+):', ln)
        if m:
            line_of.setdefault(m.group(1), off)
    st = OrderedDict()
    for key in FM_FIELDS:
        val = fm.get(key, '')
        st[key + '_chars'] = len(val)
        if not val.strip():
            add('frontmatter', 'error', 'frontmatter-missing-field', rel, line_of.get(key, 1), 'frontmatter 缺少字段 %s 或其值为空' % key)
    name, desc, comp = fm.get('name', ''), fm.get('description', ''), fm.get('compatibility', '')
    if name and (len(name) > 64 or not re.match(r'^[a-z0-9-]+$', name)):
        add('frontmatter', 'error', 'frontmatter-name-pattern', rel, line_of.get('name', 1),
            'name 须为 1–64 个小写字母、数字、连字符：实际「%s」（%d 字符）' % (name, len(name)))
    if len(desc) > 1024:
        add('frontmatter', 'error', 'frontmatter-description-length', rel, line_of.get('description', 1),
            'description %d 字符，超过 1,024 上限' % len(desc))
    st['description_width'] = display_width(desc)
    if st['description_width'] > 1024 and len(desc) <= 1024:
        add('frontmatter', 'warn', 'frontmatter-description-width', rel, line_of.get('description', 1),
            'description 显示宽度 %d（汉字占 2），按宽度口径超过 1,024' % st['description_width'])
    if len(comp) > 500:
        add('frontmatter', 'error', 'frontmatter-compatibility-length', rel, line_of.get('compatibility', 1),
            'compatibility %d 字符，超过 500 上限' % len(comp))
    for k in fm:
        if k not in FM_STANDARD:
            add('frontmatter', 'warn', 'frontmatter-unknown-field', rel, line_of.get(k, 1), 'frontmatter 出现 agentskills.io 规范之外的字段 %s' % k)
    stats['frontmatter'] = st


def parse_claims(text):
    """从 README 提到某个 evals 文件的行（已截到路径之后）解析计数声明。"""
    out = []
    m = re.search(r'(\d+)\s*应触发\s*[+＋]\s*(\d+)', text)
    if m:
        out.append(('pos-neg', int(m.group(1)), int(m.group(2)), True))
        text = text[m.end():]
    m = re.search(r'(\d+)\s*[+＋]\s*(\d+)', text)
    if m:
        out.append(('pos-neg', int(m.group(1)), int(m.group(2)), False))
        text = text[m.end():]
    m = re.search(r'(\d+)\s*例', text)
    if m:
        out.append(('count', int(m.group(1)), None, None))
        lm = re.match(r'\s*[：:]\s*(.+)$', text[m.end():])
        if lm:
            labels = [x.strip() for x in re.split(r'\s*/\s*', lm.group(1).strip().rstrip('）)').strip())]
            if len(labels) >= 2 and all(labels):
                out.append(('labels', len(labels), None, None))
    return out


def check_evals(repo, docs, add, stats, fm):
    rel_dir = 'evals/'
    st = OrderedDict()
    stats['evals'] = st
    evdir = os.path.join(repo, 'evals')
    if not os.path.isdir(evdir):
        add('evals', 'info', 'evals-none', rel_dir, None, '仓库没有 evals/ 目录，计数对账跳过')
        return
    readme = docs.get('README.md')
    rlines = readme.lines if readme else []
    fmname = (fm or {}).get('name')
    for fn in sorted(f for f in os.listdir(evdir) if f.endswith('.json')):
        rel = rel_dir + fn
        try:
            with open(os.path.join(evdir, fn), encoding='utf-8') as fh:
                data = json.load(fh)
        except (ValueError, OSError) as e:
            add('evals', 'error', 'evals-json', rel, 1, 'JSON 无法解析：%s' % e)
            continue
        actual, pos, neg = OrderedDict(), 0, 0
        if isinstance(data, list):
            for k, ent in enumerate(data, 1):
                q = next((ent.get(x) for x in ('query', 'prompt', 'input')
                          if isinstance(ent, dict) and isinstance(ent.get(x), str) and ent[x].strip()), None)
                flag = ent.get('should_trigger') if isinstance(ent, dict) else None
                if not q or not isinstance(flag, bool):
                    add('evals', 'error', 'evals-entry-shape', rel, k, '第 %d 条缺少非空 query 或布尔 should_trigger' % k)
                elif flag:
                    pos += 1
                else:
                    neg += 1
            actual = OrderedDict(kind='trigger', total=len(data), pos=pos, neg=neg)
        elif isinstance(data, dict) and isinstance(data.get('evals'), list):
            for k, ent in enumerate(data['evals'], 1):
                okk = (isinstance(ent, dict) and 'id' in ent
                       and any(isinstance(ent.get(x), str) and ent[x].strip() for x in ('prompt', 'query'))
                       and (bool(ent.get('expected_output')) or bool(ent.get('expectations'))))
                if not okk:
                    add('evals', 'error', 'evals-entry-shape', rel, k, '第 %d 例缺 id、prompt 或 expected_output / expectations' % k)
            actual = OrderedDict(kind='task', total=len(data['evals']))
            if fmname and data.get('skill_name') and data['skill_name'] != fmname:
                add('evals', 'error', 'evals-skill-name', rel, 1, 'skill_name「%s」与 SKILL.md frontmatter name「%s」不一致' % (data['skill_name'], fmname))
        else:
            add('evals', 'error', 'evals-shape', rel, 1, '顶层既不是列表，也不是含 evals 列表的对象')
            continue
        st[rel] = actual
        pat = r'(?<![\w.-])' + re.escape(fn) + r'(?![\w.-])'
        mentions = [i for i, ln in enumerate(rlines, 1) if re.search(pat, ln)]
        if not mentions:
            add('evals', 'info', 'evals-unmentioned', rel, None, 'README 没有提到该评测文件，无声明可对账')
            continue
        actual['readme_claims'] = []
        for i in mentions:
            text = re.sub(r'\]\([^)]*\)', ']', rlines[i - 1])
            last = None
            for last in re.finditer(pat, text):
                pass
            for c in parse_claims(text[last.end():] if last else text):
                good, msg = True, ''
                if c[0] == 'pos-neg':
                    good = (c[1], c[2]) == (pos, neg) or (not c[3] and (c[2], c[1]) == (pos, neg))
                    msg = 'README 写「%d 应触发 + %d 不触发」，%s 实际 %d 应触发 + %d 不触发' % (c[1], c[2], rel, pos, neg)
                else:
                    good = c[1] == actual['total']
                    what = '任务评测例数' if c[0] == 'count' else '用例标签数'
                    msg = 'README 写的%s是 %d，%s 实际 %d 例' % (what, c[1], rel, actual['total'])
                actual['readme_claims'].append([i, list(c), good])
                if not good:
                    add('evals', 'error', 'evals-count-mismatch', 'README.md', i, msg)


def check_mmd(repo, docs, add, stats):
    mdir = os.path.join(repo, 'assets', 'mermaid')
    files = sorted(f for f in os.listdir(mdir) if f.endswith('.mmd')) if os.path.isdir(mdir) else []
    stats['mmd'] = OrderedDict(files=len(files))
    for fn in files:
        rel = 'assets/mermaid/' + fn
        with open(os.path.join(mdir, fn), encoding='utf-8') as fh:
            lines = fh.read().replace('\r\n', '\n').split('\n')
        hdr, hdr_line = OrderedDict(), {}
        for i, ln in enumerate(lines, 1):
            if not ln.startswith('%%'):
                break
            m = re.match(r'^%%\s*([A-Za-z_]+)\s*:\s*(.*?)\s*$', ln)
            if m and m.group(1).lower() not in hdr:
                hdr[m.group(1).lower()] = m.group(2)
                hdr_line[m.group(1).lower()] = i
        for k in MMD_KEYS:
            if not hdr.get(k):
                add('mmd', 'error', 'mmd-header-missing', rel, 1, '头部溯源注释缺 %% %s:' % k)
        stem = os.path.splitext(fn)[0]
        if hdr.get('slug') and hdr['slug'] != stem:
            add('mmd', 'error', 'mmd-slug-mismatch', rel, hdr_line.get('slug'), '%% slug「%s」与文件名主干「%s」不一致' % (hdr['slug'], stem))
        dm = re.search(r'(?:->|→)\s*(\S+)', hdr.get('derived', ''))
        if hdr.get('derived') and (not dm or not os.path.exists(os.path.join(repo, dm.group(1)))):
            add('mmd', 'error', 'mmd-derived-missing', rel, hdr_line.get('derived'), '%% derived 指向的产物不存在：%s' % dm.group(1) if dm else '%% derived 没有 -> 目标路径')
        for sm in SRC_PTR_RE.finditer(hdr.get('source', '')):
            path, sec = sm.group(1), sm.group(2).strip()
            if path not in docs:
                continue    # 仓外文件（如 rsi 仓 protocol.md）离线不可核验
            if re.match(r'^\d', sec):
                if sec not in docs[path].sections:
                    add('mmd', 'warn', 'mmd-source-pointer', rel, hdr_line.get('source'), '溯源指针「%s §%s」所指文件没有该节' % (path, sec))
            elif not any(sec in h['text'] for h in docs[path].headings):
                add('mmd', 'warn', 'mmd-source-title', rel, hdr_line.get('source'), '溯源指针「%s §%s」在目标文件里找不到对应标题' % (path, sec))


def probe(url):
    """curl --max-time 20 --head；403 / 405 时改 GET 重试。返回 (HTTP 码, 方法, 最终 URL)。"""
    base = ['curl', '--max-time', '20', '--silent', '--output', '/dev/null', '--location', '--globoff',
            '--user-agent', 'curl-link-check', '--write-out', '%{http_code}\t%{url_effective}']

    def run(extra):
        try:
            cp = subprocess.run(base + extra + [url], capture_output=True, text=True, timeout=40)
        except (subprocess.TimeoutExpired, OSError):
            return '000', ''
        code, _, eff = cp.stdout.strip().partition('\t')
        return code or '000', eff

    code, eff = run(['--head'])
    method = 'HEAD'
    if code in ('403', '405'):
        code2, eff2 = run([])
        if code2 != '000':
            code, eff, method = code2, eff2, 'GET'
    return code, method, eff


def check_extlinks(ext, add, stats, cache):
    urls = [u for u in ext if re.match(r'^https?://', u)]
    now = time.strftime('%Y-%m-%d')
    todo = [u for u in urls if u not in cache]

    def work(u):
        code, method, eff = probe(u)
        return u, OrderedDict(status=code, method=method, effective=eff, checked_at=now)

    if todo:
        with ThreadPoolExecutor(max_workers=6) as ex:
            for u, rec in ex.map(work, todo):
                cache[u] = rec
    st = defaultdict(int)
    for u in urls:
        rec = cache.get(u)
        if rec is None:
            continue
        code = rec.get('status', '')
        where = ext[u]
        sfile, sline = where[0].split('(')[0].rsplit(':', 1)
        if code.startswith('2'):
            st['ok'] += 1
        elif code.startswith('3'):
            st['redirect'] += 1
            add('extlinks', 'warn', 'ext-redirect', sfile, int(sline),
                'HTTP %s 重定向未终止：%s → %s' % (code, u, rec.get('effective')))
        elif code in ('403', '429'):
            st['forbidden'] += 1
            add('extlinks', 'warn', 'ext-forbidden', sfile, int(sline),
                'HTTP %s（%s 重试仍如此，疑似反爬或限流，需人工确认）：%s' % (code, rec.get('method'), u))
        elif code == '000':
            st['unreachable'] += 1
            add('extlinks', 'error', 'ext-unreachable', sfile, int(sline),
                '20 秒内无响应或连接失败：%s' % u)
        else:
            st['dead'] += 1
            add('extlinks', 'error', 'ext-dead', sfile, int(sline),
                'HTTP %s：%s' % (code, u))
    st['skipped'] = len(urls) - sum(st.values())
    stats['extlinks'] = OrderedDict(unique=len(urls), by_status=OrderedDict(sorted(st.items())),
                                     results=OrderedDict((u, dict(cache[u], sources=ext[u])) for u in urls if u in cache))


def infer_repo_root():
    """仓库根：脚本所在目录向上第一个含 SKILL.md 的目录；找不到返回 None。"""
    d = os.path.dirname(os.path.realpath(__file__))
    while True:
        if os.path.isfile(os.path.join(d, 'SKILL.md')):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def collect_scope(repo):
    """默认扫描范围：SKILL.md、两份 README、references/*.md、docs/ 与 evals/ 下全部 Markdown（路径一律用 / 分隔的仓内相对路径）。"""
    scope = [p for p in ('SKILL.md', 'README.md', 'assets/README.md') if os.path.isfile(os.path.join(repo, p))]
    rd = os.path.join(repo, 'references')
    if os.path.isdir(rd):
        scope += sorted('references/' + f for f in os.listdir(rd) if f.endswith('.md'))
    found = []
    for top in ('docs', 'evals'):
        td = os.path.join(repo, top)
        if not os.path.isdir(td):
            continue
        for root, dirs, files in os.walk(td):
            dirs[:] = sorted(d for d in dirs if d not in DOCS_SKIP_DIRS)
            found += [os.path.relpath(os.path.join(root, f), repo).replace(os.sep, '/') for f in files if f.endswith('.md')]
    return scope + sorted(found)


def run_lint(repo, checks, do_links=False, links_cache=None, strict=False, with_git=True):
    repo = os.path.abspath(repo)
    F = []
    stats = OrderedDict()

    def add(check, severity, code, file, line, message, **extra):
        F.append(dict(check=check, severity=severity, code=code, file=file, line=line, message=message, **extra))

    head = None
    if with_git:
        try:
            head = subprocess.run(['git', '-C', repo, 'rev-parse', '--short', 'HEAD'], capture_output=True,
                                  text=True, timeout=10).stdout.strip() or None
        except (subprocess.SubprocessError, OSError):
            head = None
    docs = OrderedDict()
    for rel in collect_scope(repo):
        try:
            docs[rel] = Doc(repo, rel)
        except (OSError, UnicodeDecodeError) as e:
            add('links', 'error', 'io-error', rel, 1, '文件无法读取：%s' % e)
    names = short_names(docs)
    allnames = names + [(EXTERNAL_FILE, EXTERNAL_NAMES)]
    fm = None
    if 'SKILL.md' in docs:
        d = docs['SKILL.md']
        d.fm_errs = []
        if d.fm_end and d.fm_end > 0:
            fm, d.fm_errs = parse_frontmatter(d.lines, d.fm_end)
    extra = OrderedDict(docs)    # 链接目标按需补入 extra 供锚点核验；各检查项只遍历 scope 内文件
    if 'links' in checks or 'extlinks' in checks:
        check_links(repo, extra, add, stats)
    if 'pointers' in checks:
        pcx = phase_context(docs['SKILL.md'], allnames) if 'SKILL.md' in docs else {}
        check_pointers(docs, extra, allnames, pcx, add, stats)
    if 'frontmatter' in checks:
        check_frontmatter(docs, add, stats, fm)
    if 'layout' in checks:
        check_layout(docs, add, stats)
    if 'evals' in checks:
        check_evals(repo, docs, add, stats, fm)
    if 'mmd' in checks:
        check_mmd(repo, docs, add, stats)
    cache = OrderedDict()
    if 'extlinks' in checks:
        if do_links:
            if links_cache and os.path.isfile(links_cache):
                try:
                    with open(links_cache, encoding='utf-8') as fh:
                        cache = OrderedDict(json.load(fh))
                except (OSError, ValueError):
                    cache = OrderedDict()
            check_extlinks(stats.get('links', {}).get('external_urls', OrderedDict()), add, stats, cache)
            if links_cache:
                with open(links_cache, 'w', encoding='utf-8') as fh:
                    fh.write(json.dumps(cache, ensure_ascii=False, indent=1) + '\n')
        else:
            add('extlinks', 'info', 'extlinks-skipped', '-', None, '未加 --links，外链可达性未检查')
    order = {c: i for i, c in enumerate(CHECKS)}
    F.sort(key=lambda f: (order.get(f['check'], 99), SEV_ORDER[f['severity']], f['file'], f['line'] or 0, f['code']))
    by_check = OrderedDict()
    for c in checks:
        rows = [f for f in F if f['check'] == c]
        by_check[c] = OrderedDict(scanned=scanned_label(c, stats), errors=sum(1 for f in rows if f['severity'] == 'error'),
                                  warnings=sum(1 for f in rows if f['severity'] == 'warn'),
                                  info=sum(1 for f in rows if f['severity'] == 'info'),
                                  exempt=sum(1 for f in rows if f['severity'] == 'exempt'))
    s = OrderedDict(errors=sum(1 for f in F if f['severity'] == 'error'), warnings=sum(1 for f in F if f['severity'] == 'warn'),
                    info=sum(1 for f in F if f['severity'] == 'info'), exempt=sum(1 for f in F if f['severity'] == 'exempt'))
    s['exit_code'] = 1 if s['errors'] or (strict and s['warnings']) else 0
    return OrderedDict(tool='lint_skill.py', generated_at=time.strftime('%Y-%m-%dT%H:%M:%S%z'), repo=repo, head=head,
                       checks=list(checks), summary=s, by_check=by_check, findings=F, stats=stats,
                       scope=collect_scope(repo),
                       short_names=[[f, nms] for f, nms in names],
                       layout_exemptions=LAYOUT_EXEMPTIONS, not_covered=NOT_COVERED)


def scanned_label(c, stats):
    s = stats.get(c) or {}
    if c == 'links':
        return '链接 %d（站内 %d：带锚点 %d / 仅文件 %d / 页内 %d；外链 %d，唯一 URL %d）' % (
            s.get('total', 0), s.get('internal', 0), s.get('file_anchor', 0), s.get('file_only', 0),
            s.get('inpage', 0), s.get('external', 0), s.get('unique_external', 0))
    if c == 'pointers':
        return '正文裸指针 %d + 链接文字 § 指针 %d + 铁律/红线/硬律指针 %d' % (s.get('plain', 0), s.get('link_text', 0), s.get('laws', 0))
    if c == 'frontmatter':
        return 'name %d / description %d 字符（显示宽度 %d）/ compatibility %d 字符' % (
            s.get('name_chars', 0), s.get('description_chars', 0), s.get('description_width', 0), s.get('compatibility_chars', 0))
    if c == 'layout':
        return '正文与列表行 %d' % s.get('prose_list_lines', 0)
    if c == 'evals':
        return '评测文件 %d' % sum(1 for k in s if k.startswith('evals/'))
    if c == 'mmd':
        return '.mmd 文件 %d' % s.get('files', 0)
    if c == 'extlinks':
        return '唯一外链 %d' % s.get('unique', 0)
    return '-'


def render_text(res):
    s = res['summary']
    L = ['lint_skill.py · repo %s @ %s · %s' % (res['repo'], res['head'] or '(no git)', res['generated_at']),
         '汇总：error %d · warning %d · info %d · 豁免计数 %d · 退出码 %d' % (s['errors'], s['warnings'], s['info'], s['exempt'], s['exit_code']), '']
    for c in res['checks']:
        rows = [f for f in res['findings'] if f['check'] == c]
        b = res['by_check'][c]
        L.append('[%s] 扫描口径：%s' % (c, b['scanned']))
        L.append('    error %d · warning %d · info %d · 豁免计数 %d' % (b['errors'], b['warnings'], b['info'], b['exempt']))
        for f in rows:
            L.append('    %s:%s  [%s] (%s) %s' % (f['file'], f['line'], f['code'], SEV_LABEL[f['severity']], f['message']))
        L.append('')
    L.append('layout 豁免规则（防误报）：')
    L += ['  - ' + x for x in res['layout_exemptions']]
    L.append('')
    L.append('lint 故意不做的事（全绿不等于无问题）：')
    L += ['  - ' + x for x in res['not_covered']]
    return '\n'.join(L)


# ---------------------------------------------------------------- 自检夹具
def build_fixtures():
    task = {'skill_name': 'demo-skill', 'evals': [
        {'id': 1, 'prompt': 'p1', 'expected_output': 'e1', 'expectations': ['x']},
        {'id': 2, 'prompt': 'p2', 'expectations': ['y']}]}
    trig = [{'query': 'a', 'should_trigger': True}, {'query': 'b', 'should_trigger': True},
            {'query': 'c', 'should_trigger': False}, {'query': 'd', 'should_trigger': False}]
    dump = lambda o: json.dumps(o, ensure_ascii=False, indent=1) + '\n'
    return OrderedDict([
        ('skill', OrderedDict([
            ('SKILL.md', '\n'.join([
                '---', 'name: demo-skill', 'description: 演示用 description，长度合规。', 'license: MIT',
                'compatibility: 适用于任何宿主。', '---', '', '# Demo Skill', '', '## 教学铁律', '',
                '1. 第一条', '2. 第二条', '', '正文一段。', '正文同段第二句被手动折行，应报 hardwrap。', '',
                '- 列表项首行', '  列表项续行，应报 hardwrap。', '- 带显式硬换行的一行' + '\\',
                '  硬换行之后的续行，不应报。', '', '> [!TIP]', '> 引用块第一行', '> 引用块连续行，任务口径豁免、只计数。', '',
                '| 列 | 值 |', '| --- | --- |', '| a | b |', '', '```text', '代码块里的', '折行不报；§99 不检查。', '```', '',
                '- [好链接](references/rule.md#1-存在)', '- [坏文件](references/missing.md)',
                '- [坏锚点](references/rule.md#9-不存在)', '- [rule §1 却落到 §2](references/rule.md#2-第二节)',
                '- 铁律 1 存在；铁律 99 不存在。', '- 见 rule §1；见 rule §7；裸 §2；文件级 [rule §3](references/rule.md)。', '',
                '### Phase 1 · 演示（读 [rule](references/rule.md) §1）', '',
                '按 §2 模板起草（裸指针回落 Phase 标题读取清单，应报 pointer-context）。', ''])),
            ('references/rule.md', '\n'.join([
                '# 规则', '', '## 1. 存在', '', '## 2. 第二节', '', '## 3. 第三节', '',
                '段落里引用 §1（默认指本文件，存在）与 §8（缺，应报 pointer-missing）。', '', '模板节：', '',
                '```markdown', '## 9. 模板节', '```', '', '§9 只存在于上面的代码块模板里，应报 pointer-template。', ''])),
            ('docs/research/survey.md', '\n'.join([
                '# 调研', '', '正文一行。', '',
                '[好链接](../../references/rule.md#1-存在) 与 [坏文件](../../references/missing.md)。', '',
                '段落里引用 §7（本文件没有编号节，应报 pointer-missing）。', '',
                '- 条目首行', '  条目续行，应报 hardwrap。', ''])),
            ('docs/.agents/knowledge-map.md', '\n'.join([
                '# Knowledge Map', '', '- [规则](../../references/rule.md)', '- [调研](../research/survey.md#调研)', ''])),
            ('evals/README.md', '\n'.join(['# Evals', '', '[触发集](trigger-evals.json) 与 [规则](../references/rule.md)。', ''])),
            ('README.md', '\n'.join([
                '# Demo', '', '[边界](SKILL.md#教学铁律)', '', '```text',
                'evals/trigger-evals.json # 触发评测集（2 应触发 + 1 近邻不触发）',
                'evals/evals.json # 任务评测集（2 例：甲 / 乙 / 丙）', '```', ''])),
            ('evals/trigger-evals.json', dump(trig)), ('evals/evals.json', dump(task)),
            ('evals/heldout-trigger-evals.json', dump([{'query': 'h', 'should_trigger': True}])),
            ('assets/mermaid/demo.mmd', '\n'.join([
                '%% source: SKILL.md §不存在的小节', '%% slug: wrong-slug',
                '%% derived: archify workflow v2 -> assets/architecture/missing.html', 'flowchart LR', ''])),
        ])),
        ('bad', OrderedDict([
            ('SKILL.md', '\n'.join(['---', 'name: Bad_Skill', 'description: ' + 'a' * 1030, 'extra: 1', '---', '', '# Bad', ''])),
        ])),
    ])


# docs/ 下的 Markdown 必须进默认扫描范围：含点开头的子目录
SELFTEST_SCOPE = ['docs/.agents/knowledge-map.md', 'docs/research/survey.md', 'evals/README.md']
SELFTEST_EXPECT = OrderedDict([
    ('skill', [
        'layout/error/hardwrap/SKILL.md:16', 'layout/error/hardwrap/SKILL.md:19', 'layout/exempt/hardwrap-quote/SKILL.md:25',
        'links/error/link-missing-file/SKILL.md:37', 'links/error/link-anchor-miss/SKILL.md:38',
        'pointers/error/link-text-mismatch/SKILL.md:39', 'pointers/error/law-missing/SKILL.md:40',
        'pointers/error/pointer-missing/SKILL.md:41', 'pointers/warn/pointer-context/SKILL.md:41',
        'pointers/warn/pointer-context/SKILL.md:45',
        'pointers/error/pointer-missing/references/rule.md:9', 'pointers/warn/pointer-template/references/rule.md:17',
        'evals/error/evals-count-mismatch/README.md:6', 'evals/error/evals-count-mismatch/README.md:7',
        'mmd/error/mmd-header-missing/assets/mermaid/demo.mmd:1', 'mmd/error/mmd-slug-mismatch/assets/mermaid/demo.mmd:2',
        'mmd/error/mmd-derived-missing/assets/mermaid/demo.mmd:3', 'mmd/warn/mmd-source-title/assets/mermaid/demo.mmd:1',
        'layout/error/hardwrap/docs/research/survey.md:10', 'links/error/link-missing-file/docs/research/survey.md:5',
        'pointers/error/pointer-missing/docs/research/survey.md:7',
    ]),
    ('bad', [
        'frontmatter/error/frontmatter-missing-field/SKILL.md:1', 'frontmatter/error/frontmatter-name-pattern/SKILL.md:2',
        'frontmatter/error/frontmatter-description-length/SKILL.md:3', 'frontmatter/warn/frontmatter-unknown-field/SKILL.md:4',
    ]),
])


def selftest(fixture_dir, keep=True):
    """把合成夹具写到 fixture_dir，跑 lint，与期望清单逐条比对：漏拦与误报都算 FAIL。keep 为假时跑完删除夹具目录。"""
    try:
        ok = _selftest(fixture_dir)
    finally:
        if not keep:
            shutil.rmtree(fixture_dir, ignore_errors=True)
    print('selftest %s（夹具目录 %s）' % ('PASS' if ok else 'FAIL', fixture_dir if keep else '系统临时目录，已删除'))
    return 0 if ok else 1


def _selftest(fixture_dir):
    ok = True
    for case, files in build_fixtures().items():
        root = os.path.join(fixture_dir, case)
        for rel, content in files.items():
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(content)
        res = run_lint(root, CHECKS[:-1], with_git=False)
        actual = set('%s/%s/%s/%s:%s' % (f['check'], f['severity'], f['code'], f['file'], f['line'])
                     for f in res['findings'] if f['severity'] in ('error', 'warn', 'exempt'))
        expect = set(SELFTEST_EXPECT[case])
        miss, extra = sorted(expect - actual), sorted(actual - expect)
        ok = ok and not miss and not extra
        print('[%s] 期望 %d 条，实际 %d 条：漏拦 %d，误报 %d' % (case, len(expect), len(actual), len(miss), len(extra)))
        for x in miss:
            print('  漏拦（期望报出却没报）：' + x)
        for x in extra:
            print('  误报（未期望却报出）：' + x)
        if case == 'skill':
            absent = [p for p in SELFTEST_SCOPE if p not in res['scope']]
            ok = ok and not absent
            print('[%s] 默认扫描范围含 docs/ 与 evals/ Markdown：%s' % (case, '是' if not absent else '缺 ' + '、'.join(absent)))
    return ok


def main():
    ap = argparse.ArgumentParser(description='Agent Skill 仓库指针、锚点、排版与计数 lint')
    ap.add_argument('--repo', help='Skill 仓库根目录（只读）；默认取脚本位置向上第一个含 SKILL.md 的目录')
    ap.add_argument('--json', action='store_true', help='输出 JSON')
    ap.add_argument('--links', action='store_true', help='启用外链可达性检查（curl）')
    ap.add_argument('--links-cache', help='外链结果缓存 JSON（可复用，避免重复联网）')
    ap.add_argument('--only', default='', help='只跑子集，逗号分隔：' + ','.join(CHECKS))
    ap.add_argument('--strict', action='store_true', help='warning 也计入退出码 1')
    ap.add_argument('--selftest', action='store_true', help='在合成夹具上自检')
    ap.add_argument('--fixtures', help='自检夹具目录；默认用系统临时目录，跑完即删，指定则保留')
    args = ap.parse_args()
    if args.selftest:
        if args.fixtures:
            return selftest(os.path.abspath(args.fixtures), keep=True)
        return selftest(tempfile.mkdtemp(prefix='lint_skill_selftest_'), keep=False)
    repo = os.path.abspath(args.repo) if args.repo else infer_repo_root()
    if not repo:
        ap.error('无法从脚本位置推出仓库根（向上找不到 SKILL.md），请用 --repo 指定')
    if args.only:
        checks = [c for c in args.only.split(',') if c]
        bad = [c for c in checks if c not in CHECKS]
        if bad:
            ap.error('--only 含未知检查项：%s（可选：%s）' % (','.join(bad), ','.join(CHECKS)))
    else:
        checks = list(CHECKS)
    if 'extlinks' in checks and not args.links and len(checks) == 1:
        ap.error('--only extlinks 需要同时加 --links')
    res = run_lint(repo, checks, do_links=args.links, links_cache=args.links_cache, strict=args.strict)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print(render_text(res))
    return res['summary']['exit_code']


if __name__ == '__main__':
    sys.exit(main())
