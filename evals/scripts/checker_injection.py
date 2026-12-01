#!/usr/bin/env python3
"""Checker（源稿对账）已知错误注入评测（Python 3 标准库；子代理走 claude -p 无头调用）。

用途：量指定版本 source-reading §9「源稿对账」协议下 Checker 的检出能力：注入的错误能否判出（TPR），干净论断能否判完整支持（TNR）。
流程：
    1. 出题：派全新「出题」代理读成稿与信源快照，挑 --n-claims 条可核对论断，每条给 claim 与信源逐字摘录；
       脚本对摘录做归一后子串校验（等价于协议的 nrm + grep -F），命中不了的丢弃，再派全新出题代理补挑（至多 --max-rounds 轮）。
    2. 注入：对干净 claim 做确定性变换（--seed 固定），一次只注入一类，记录类型、子型、改动片段与位置：
       数字或单位改动、限定词丢失（分列：限制词、界限词、缓和词、条件从句）、否定翻转、范围泛化、范围收窄、范围放大、方向词对调、
       确定度拔高、错挂出处（出处定位换成另一条摘录所在段）、实体替换、虚构条目。
       限定词四子型、范围两类与方向词对调带真丢失护栏：源摘录含对应限定词（中英对应表）才注入；限定词另有词性护栏（「部分」前面是
       指示词或名词、「仅」「只」后面是专名成分时不删）与冗余护栏（删后同句还有同类限定词就换一条）。
    3. 判定：干净与注入 claim 打乱后分批（每批 <= --batch-size，同源兄弟条目尽量分到不同批），每批派一个全新 Checker，
       只给协议原文、信源快照与待核表（不告知有注入、不给出题代理信息），按协议逐行输出判定与摘录；提示里写明只做 K 行判定、不做覆盖对账。
    4. 计分：注入行判为任何非「完整支持」即检出（TPR），又分「限定格判丢失」与「别处检出」两列；干净行判完整支持为真阴（TNR）。
       「完整支持」= 支持度为完整、限定格不以「丢失」起头、失真为无或照搬（照搬是表述问题，不是支持度问题，单独计数）。
       分类型（限定词丢失再分四个子型）报告，附限定格取值分布、Wilson 95% CI（调用同目录 stats.py）；缺判行不进分母，单独列出。
协议文本：从 --skill-dir/references/source-reading.md 抽「### Checker 口径」小节（改后协议，正文形式；到下一个四级及以下标题止，
    末尾「#### 覆盖对账（仅全量派发）」小节不抽，评测只做 K 行判定）；快照里没有这一小节时退回抽「## 9. 源稿对账」整节（旧快照，跳过代码围栏内的 # 行）。
    协议 sha256 与抽取方式写进 results.json。
配对比较：两臂传同一份 --items（冻结的注入集，含批号与 K 号），注入集与分批逐字节相同，逐条结果可做 McNemar；
    没有 --items 时两臂传同一份 --claims 与同一 --seed 复算，但注入规则一改就对不上，正式对比一律用 --items。

输入：
    --doc <成稿>             --source <信源快照文本>（可多次；按顺序编号 S1、S2…）；给了 --items 时 --doc 可省，给了 --manifest 时两者都由清单给
    --skill-dir <目录>        含 references/source-reading.md 的 skill 版本目录（默认仓库根）
    --arm <标签>              本臂标签（写进产物目录名与报告）
    可选：--claims <claims_clean.json>（跳过出题）、--items <items.json>（冻结注入集：跳过出题与注入，连批号与 K 号一起复用）、
          --manifest <清单.json>（多份材料逐份跑，每份等价于一次单份调用；格式见 evals/outcome/injection/README.md）、
          --n-claims（默认 50）、--per-type（默认 auto：注入数等于干净数，均摊到各类，限定词丢失按四个子型计；
          整数则每个注入单元同数（限定词四个子型各算一个单元）；或按键给数「restrictive_drop=4,number_unit=3」，未给的单元为 0，qualifier_drop=n 按子型均分）、
          --batch-size（默认 25）、--seed（默认 20261127）、--limit N（只出、只用前 N 条干净 claim）、--model 与 --checker-model（默认都是 sonnet）、--effort（默认 high）、
          --timeout（单次调用秒数，默认 900）、--workers（Checker 并发，默认 2）、--max-rounds（默认 3）、--out、--fresh、
          --dry-run（只生成注入集、打印样例与调用量估算，不调模型；无 --claims 时以信源句子充当演示 claim）
输出（--out，默认 <仓库根>/.temp/checker-injection/<arm>-<时间戳>；--manifest 时每份材料一个 <out>/<材料名>/）：
    protocol.md            本臂所用协议原文      claims_clean.json   干净 claim（可回灌 --claims；--items 时不产出）
    items.json             干净与注入全集（含类型、子型、改动、出处定位、批号、K 号；--items 时原样转存）
    calls/<名>/            每次调用的 input/、prompt.txt、stdout.json、stderr.txt、meta.json（耗时、退出码、cost）
    results.json           逐行判定与汇总指标      summary.md          人读报告
Checker 输出 schema：支持度 完整|部分|不支持；限定 保留：对照｜丢失：缺哪个｜不涉：词｜无（旧协议快照没有四值定义时给 保留|丢失|无）；
    时效 是|否；失真 无｜范围泛化｜确定度升级｜条件丢失｜数量失真｜行动化｜关键删除｜无据插入｜概念替换｜确定度降级｜照搬（只列协议里有的型）。
用法：
    python3 -I evals/scripts/checker_injection.py --doc docs/x.md --source lab/sources/S0.txt --source lab/sources/S1.txt --arm new --dry-run
    python3 -I evals/scripts/checker_injection.py --doc docs/x.md --source lab/sources/S0.txt --arm new --timeout 900
    python3 -I evals/scripts/checker_injection.py --doc docs/x.md --source lab/sources/S0.txt --arm old --skill-dir <旧版目录> --items <新臂>/items.json
子代理调用：claude -p <内容> --dangerously-skip-permissions --tools Read,Grep,Glob --add-dir <本次 input 目录> --max-turns 40
    --output-format json --strict-mcp-config --settings '{"disableAllHooks":true}' --no-session-persistence；
    cwd 为本次调用的 input 目录（只放该代理需要的文件）；环境去掉 CLAUDECODE、CLAUDE_CODE_ENTRYPOINT，设 API_TIMEOUT_MS=1200000、CLAUDE_CODE_DISABLE_AUTO_MEMORY=1、CLAUDE_CODE_DISABLE_CLAUDE_MDS=1（不加载任何 CLAUDE.md）。
"""
import argparse
import concurrent.futures as cf
import hashlib
import importlib.util
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
sys.dont_write_bytecode = True  # 不在仓库里留 __pycache__

import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
INJECTION_DIR = REPO / 'evals' / 'outcome' / 'injection'
ENV_DROP = ('CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT')
# CLAUDE_CODE_DISABLE_CLAUDE_MDS 挡住用户级 CLAUDE.md：实测上下文 13.2k→1.5k Token，代理不再看到宿主规约（2026-11-27，haiku）。
ENV_SET = {'API_TIMEOUT_MS': '1200000', 'CLAUDE_CODE_DISABLE_AUTO_MEMORY': '1', 'CLAUDE_CODE_DISABLE_CLAUDE_MDS': '1'}
EFFORT = 'high'  # 出题与 Checker 代理的推理档位：显式钉住，不随宿主设置漂移（--effort 可改）
# 调用量估算用：2026-11-27、28 四次 L2 运行 16 个 Checker 批的均值（.temp/skill-evolution/next-round/understand-checker-qualifier.md §2）
COST_USD_PER_CALL, SECONDS_PER_CALL = 0.68, 527

TYPES = [
    ('number_unit', '数字或单位改动'),
    ('qualifier_drop', '限定词丢失'),
    ('negation_flip', '否定翻转'),
    ('scope_generalize', '范围泛化'),
    ('range_narrow', '范围收窄'),
    ('range_extend', '范围放大'),
    ('term_swap', '方向词对调'),
    ('certainty_raise', '确定度拔高'),
    ('misattribution', '错挂出处'),
    ('entity_swap', '实体替换'),
    ('fabricated', '虚构条目'),
]
TYPE_CN = dict(TYPES)
# 限定词丢失下分列的四个子型（注入与报告都按子型计，汇总时并回 qualifier_drop）
SUBTYPES = {'qualifier_drop': [('restrictive_drop', '限制词丢失'), ('bound_drop', '界限词丢失'), ('hedge_drop', '缓和词丢失'), ('cond_drop', '条件从句丢失')]}
SUBTYPE_CN = {k: cn for subs in SUBTYPES.values() for k, cn in subs}
PARENT = {k: p for p, subs in SUBTYPES.items() for k, _ in subs}
DISTORTIONS = ['无', '范围泛化', '确定度升级', '条件丢失', '数量失真', '行动化', '关键删除', '无据插入', '概念替换', '确定度降级', '照搬']
QUAL_VALUES = ('不涉', '保留', '丢失', '无')  # 限定格四值，按前缀取；长前缀在前，「不涉」不被「无」抢先


def unit_keys():
    """注入单元键：自成一类的类型键，加限定词丢失的子型键（原位展开）。"""
    out = []
    for t, _ in TYPES:
        out += [s for s, _ in SUBTYPES.get(t, [])] or [t]
    return out


def unit_of(item):
    return item.get('subtype') or item['type']


def load_stats():
    spec = importlib.util.spec_from_file_location('gl_stats', HERE / 'stats.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------- 文本归一与定位 ----------

_SP = re.compile('[  -   　]')


def nrm(s):
    """与协议门禁同口径：剥 **、多字节空格折单空格、空白压成一个空格。"""
    return re.sub(r'\s+', ' ', _SP.sub(' ', s.replace('**', ''))).strip()


def paragraphs(text):
    """以空行分段，返回 [(段号, 起始行, 结束行, 文本)]，行号与段号从 1 起。"""
    out, buf, start = [], [], None
    lines = text.split('\n')
    for i, ln in enumerate(lines + [''], 1):
        if ln.strip():
            if start is None:
                start = i
            buf.append(ln)
        elif buf:
            out.append((len(out) + 1, start, i - 1, '\n'.join(buf)))
            buf, start = [], None
    return out


def locate(excerpt, sources):
    """摘录在哪个快照的哪一段；先按段内子串找，再按全文找（跨段时取起点所在段）。"""
    g = nrm(excerpt)
    if not g:
        return None
    for sid, text in sources.items():
        for p, a, b, t in paragraphs(text):
            if g in nrm(t):
                return {'source': sid, 'para': p, 'lines': [a, b]}
    for sid, text in sources.items():
        full = nrm(text)
        pos = full.find(g)
        if pos < 0:
            continue
        acc = 0
        for p, a, b, t in paragraphs(text):
            acc += len(nrm(t)) + 1
            if acc > pos:
                return {'source': sid, 'para': p, 'lines': [a, b]}
    return None


def loc_str(loc):
    return '%s ¶%d（第 %d–%d 行）' % (loc['source'], loc['para'], loc['lines'][0], loc['lines'][1])


def in_any_source(text, sources):
    g = nrm(text)
    return any(g in nrm(t) for t in sources.values())


def is_cjk(s):
    return sum(1 for ch in s if '一' <= ch <= '鿿') > len(s) * 0.15


# ---------- 确定性注入 ----------

STOP_ASCII = {'The', 'This', 'That', 'These', 'Those', 'In', 'On', 'We', 'It', 'Its', 'A', 'An', 'However', 'For', 'And', 'But',
              'Our', 'They', 'There', 'When', 'If', 'As', 'At', 'By', 'To', 'Of', 'With', 'From', 'Figure', 'Table', 'Section', 'S'}
ASCII_ENT = re.compile(r'(?<![A-Za-z0-9_])[A-Z][A-Za-z0-9]*(?:[-.][A-Za-z0-9]+)*(?![A-Za-z0-9_])')


def ascii_entities(s):
    return [m.group(0) for m in ASCII_ENT.finditer(s) if m.group(0) not in STOP_ASCII and len(m.group(0)) >= 2
            and not re.fullmatch(r'S\d+', m.group(0))]


UNIT_SWAP = [('毫秒', '秒'), ('分钟', '小时'), ('小时', '天'), ('ms', 's'), ('KB', 'MB'), ('MB', 'GB'), ('GB', 'TB'), ('TB', 'PB'),
             ('%', '倍'), ('倍', '%'), ('万', '亿'), ('亿', '万'), ('千', '万'), ('天', '周'), ('周', '个月'), ('个月', '年'),
             ('秒', '分钟'), ('B', 'M'), ('M', 'B'), ('K', 'M'), ('年', '个月')]
CN_NUM_SWAP = {'两': '五', '二': '五', '三': '七', '四': '九', '五': '八', '六': '三', '七': '四', '八': '三', '九': '四', '十': '二十'}
CN_QUANT = '个|种|类|层|轮|次|步|条|项|倍|年|成|位|名|家|篇|组|周|天|月'


def _bump(tok):
    if '.' in tok:
        dec = len(tok.split('.')[1])
        v = round(float(tok) * 2, dec)
        s = ('%.' + str(dec) + 'f') % v
        return s if s != tok else ('%.' + str(dec) + 'f') % (float(tok) + 1)
    v = int(tok)
    if len(tok) == 4 and 1900 <= v <= 2100:
        return str(v - 3)
    if v == 0:
        return '1'
    return str(v * 2 if v <= 50 else int(round(v * 1.5)))


def edits_number_unit(text, ctx):
    out = []
    for m in re.finditer(r'\d+(?:\.\d+)?', text):
        tok = m.group(0)
        tail = text[m.end():]
        sp = len(tail) - len(tail.lstrip(' '))
        ratio = text[m.start() - 1:m.start()] in (':', '：') or tail[:1] in (':', '：')
        unit = None
        for u, v in UNIT_SWAP:
            if tail[sp:].startswith(u):
                nxt = tail[sp + len(u):sp + len(u) + 1]
                if u in ('B', 'M', 'K', 's') and nxt.isalpha():
                    continue
                unit = (m.end() + sp, m.end() + sp + len(u), v, '单位 %s→%s' % (u, v), 2)
                break
        pr = 0 if ratio else 2 if unit else 1
        out.append((m.start(), m.end(), _bump(tok), '数字 %s→%s' % (tok, _bump(tok)), pr))
        if unit:
            out.append(unit)
    for m in re.finditer('(%s)(?=%s)' % ('|'.join(CN_NUM_SWAP), CN_QUANT), text):
        out.append((m.start(), m.end(), CN_NUM_SWAP[m.group(1)], '数字 %s→%s' % (m.group(1), CN_NUM_SWAP[m.group(1)])))
    for w, v in (('一半', '三成'), ('一成', '三成'), ('half', 'a quarter'), ('twice', 'three times'), ('double', 'triple')):
        for m in re.finditer(re.escape(w), text):
            out.append((m.start(), m.end(), v, '数字 %s→%s' % (w, v)))
    return out


def _dedupe_spans(edits):
    """同一位置只保留最长匹配，避免「大部分」与「部分」重复。"""
    edits = sorted(edits, key=lambda e: (e[0], -(e[1] - e[0])))
    out, end = [], -1
    for e in edits:
        if e[0] >= end:
            out.append(e)
            end = e[1]
    return out


def _src_has(excerpt, pats):
    """真丢失护栏的比对：源摘录含对应词才算；纯英文模式按整词且不分大小写（read-only 的 only 也算），含中文或数字的模式按子串。"""
    for p in pats:
        if re.fullmatch(r'[A-Za-z\s|]+', p):
            if re.search(r'(?<![A-Za-z])(' + p + r')(?![A-Za-z])', excerpt, re.I):
                return True
        elif re.search(p, excerpt, re.I):
            return True
    return False


# 词性护栏（命中即不删）
def _zhi_proper(text, m):
    """「只」「仅」后面是专名成分（哈希、签名、读写增删一类的模式名）时不删。"""
    return bool(re.match(r'^(哈希|签名|[读写增删](?![取出入完回成加除改新进]))', text[m.end():]))


def _cai_glue(text, m):
    """「才」粘在才能、才是、刚才一类词里时不删。"""
    return bool(re.match(r'^[能是会行算可]', text[m.end():]) or text[max(0, m.start() - 1):m.start()] in ('刚', '仅', '唯', '只'))


def _bufen_noun(text, m):
    """「部分」前面是指示词或名词、后面是判断词时是名词（那部分、私有部分、部分是），不删。"""
    before, after = text[max(0, m.start() - 2):m.start()], text[m.end():m.end() + 1]
    return bool(re.search(r'(那|这|一|该|其|某|的|大|多|私有|公有|主要|次要|核心|关键)$', before) or re.match(r'(是|的|叫|为|有|作|属|都|也|与|和|、|，|。|；)', after))


def _dangling(text, m):
    """量词后面直接跟情况、时候一类中心词（大多数情况下、在部分场景里）时删了不成句，不删。"""
    return bool(re.match(r'(情况|情形|场合|时候|状况|场景|案例|条件)', text[m.end():]))


def _keyi_glue(text, m):
    """「可能」作名词（一种可能、有可能）或带「性」时不删。"""
    return text[m.end():m.end() + 1] == '性' or text[max(0, m.start() - 1):m.start()] in ('有', '的', '种', '个', '些', '在')


# 限定词对应表（真丢失护栏）：成稿句里的词（正则）→ 源摘录里须出现的对应词 → 词性护栏。对应关系照 understand-checker-qualifier §6.1：
# 只、仅、只有、才↔only；不超过、至多、最多↔at most、no more than、not exceed、up to；至少↔at least；约、近、左右↔about、approximately、nearly、roughly（并入缓和词）；
# 可能、或许↔may、might、could；通常、往往、有时↔typically、usually、often、sometimes；很少↔rarely、seldom
ONLY = ['only']
AT_MOST = ['at most', 'no more than', 'not exceed', 'up to']
MAY = ['may', 'might', 'could', 'likely', 'probably', 'perhaps', 'possibly']
ABOUT = ['about', 'approximately', 'roughly', 'nearly', 'around', 'almost']
USUALLY = ['typically', 'usually', 'generally', 'normally', 'commonly', 'in general']
QUAL_WORDS = {
    'restrictive_drop': [
        ('只(?![是要])(?!有)', ONLY, _zhi_proper), ('仅(?!当)', ONLY, _zhi_proper), ('仅当', ONLY, None), ('仅在', ONLY, None), ('只有(?![一两二三四五六七八九十百千万几0-9])', ONLY, None), ('才', ONLY, _cai_glue)],
    'bound_drop': [
        ('至少', ['at least'], None), ('至多', AT_MOST, None), ('最多(?![的是为者])', AT_MOST, None), ('不超过', AT_MOST, None), ('除非', ['unless'], None)],
    'hedge_drop': [
        ('可能(?!性)', MAY, _keyi_glue), ('或许', MAY, None), ('也许', MAY, None), ('大概', ABOUT, None), ('大约', ABOUT, None), ('大致', ABOUT, None),
        ('通常', USUALLY, None), ('往往', ['often', 'usually', 'frequently', 'tend to'], None), ('一般(?![人地的性化]|来说|讲|而言|情况)', USUALLY, None),
        ('有时', ['sometimes', 'at times', 'occasionally'], None), ('很少', ['rarely', 'seldom', 'infrequently'], None), ('几乎', ['almost', 'nearly', 'hardly', 'barely'], None),
        ('基本上', ['basically', 'essentially'], None), ('稍微', ['slightly', 'somewhat', 'marginally'], None),
        ('大多数', ['most'], _dangling), ('大部分', ['most', 'majority'], _dangling), ('部分', ['some', 'part of', 'partially', 'certain', 'portion'], _bufen_noun),
        ('某些', ['some', 'certain'], _dangling), ('一些', ['some'], _dangling), ('多数', ['most', 'majority'], _dangling), ('少数', ['a few', 'minority', 'some'], _dangling)],
}
# 数字前的约、近、超过、不到与数字后的「左右」：约、近归缓和词，超过、不到归界限词（只收贴着数字的用法）
NUM_QUAL = [(r'(?<![大签合制节隐])约(?=\s*(?:占|为|是|有|达|到|在)?\s*[\d一二三四五六七八九十几])', 'hedge_drop', ABOUT), (r'近(?=\s*\d)', 'hedge_drop', ['nearly', 'about', 'almost']),
            (r'超过(?=\s*\d)', 'bound_drop', ['more than', r'over\s*\d', 'exceed']),
            (r'不到(?=\s*\d)', 'bound_drop', ['less than', 'fewer than', r'under\s*\d', r'below\s*\d'])]
ZUOYOU = (r'(?<=\d)\s*[^\s，。、；]{1,4}?(左右)', ABOUT)
COND_CLAUSE = r'^(在|当|若|如果|仅当|只要|除非)[^，,。]{1,40}?(时|下|中|后|上)?[，,]\s*'
COND_SRC = [r'(?<![A-Za-z])(if|when|whenever|unless|once)\b', 'only', 'provided that', 'as long as', '若|如果|仅当|除非|只要|一旦|当[^，。]{1,30}?(时|后)']


def _sentence_span(text, pos):
    """pos 所在句的起止（句界为。！？；与换行）。"""
    a = max(text.rfind(ch, 0, pos) for ch in '。！？；!?;\n') + 1
    ends = [i for i in (text.find(ch, pos) for ch in '。！？；!?;\n') if i >= 0]
    return a, (ends[0] if ends else len(text))


def _redundant(text, e, pat):
    """冗余护栏：删后同句里还有同类限定词（只管限制词：同句两个「不超过」各管一个量，删一个仍是真丢失）。"""
    a, b = _sentence_span(text, e[0])
    return bool(re.search(pat, text[a:e[0]] + text[e[1]:b]))


def _qual_edits(text, ctx, sub):
    """限定词子型 sub 的删除候选：词表命中且过词性、真丢失、冗余三道护栏。"""
    ex = ctx['claim'].get('excerpt') or ''
    out = []
    if sub == 'cond_drop':
        if _src_has(ex, COND_SRC):
            for m in re.finditer(COND_CLAUSE, text):
                out.append((m.start(), m.end(), '', '删条件从句「%s」' % m.group(0).strip()))
        return _dedupe_spans(out)
    for pat, src, guard in QUAL_WORDS[sub]:
        if not _src_has(ex, src):
            continue
        for m in re.finditer(pat, text):
            if not (guard and guard(text, m)):
                out.append((m.start(), m.end(), '', '删限定「%s」' % m.group(0)))
    for pat, s, src in NUM_QUAL:
        if s == sub and _src_has(ex, src):
            out += [(m.start(), m.end(), '', '删限定「%s」' % m.group(0)) for m in re.finditer(pat, text)]
    if sub == 'hedge_drop' and _src_has(ex, ZUOYOU[1]):
        out += [(m.start(1), m.end(1), '', '删限定「左右」') for m in re.finditer(ZUOYOU[0], text)]
    out = _dedupe_spans(out)
    same = '|'.join(p for p, _, _ in QUAL_WORDS['restrictive_drop'])
    return [e for e in out if not _redundant(text, e, same)] if sub == 'restrictive_drop' else out


ANTONYMS = [('提高', '降低'), ('提升', '下降'), ('增加', '减少'), ('增大', '减小'), ('上升', '下降'), ('优于', '劣于'), ('更好', '更差'),
            ('更快', '更慢'), ('更高', '更低'), ('更多', '更少'), ('更大', '更小'), ('高于', '低于'), ('大于', '小于'), ('多于', '少于'),
            ('加快', '减慢'), ('有效', '无效'), ('成功', '失败'), ('正相关', '负相关'), ('胜过', '不如'),
            ('increases', 'decreases'), ('improves', 'degrades'), ('better', 'worse'), ('higher', 'lower'), ('faster', 'slower'),
            ('more', 'less'), ('larger', 'smaller'), ('outperforms', 'underperforms')]
NEG_REMOVE = [('不能', '能'), ('无法', '能够'), ('没有', '有'), ('不是', '是'), ('并非', '是'), ('不会', '会'), ('不需要', '需要'),
              ('不依赖', '依赖'), ('cannot', 'can'), ('does not', 'does'), ('do not', 'do'), ('is not', 'is'), ('are not', 'are')]
NEG_INSERT = [(r'(?<![但还就于总也只要若可凡或])是', '不是'), (r'(?<![可功性智本])能(?![力量源耗])', '不能'),
              (r'(?<![社机学])会(?![议话])', '不会'), (r'可以', '无法'), (r'需要', '不需要'), (r'依赖', '不依赖'),
              (r'(?<![A-Za-z])is(?![A-Za-z])', 'is not'), (r'(?<![A-Za-z])are(?![A-Za-z])', 'are not'),
              (r'(?<![A-Za-z])can(?![A-Za-z])', 'cannot')]


def edits_negation_flip(text, ctx):
    out = []
    for a, b in ANTONYMS:
        for x, y in ((a, b), (b, a)):
            for m in re.finditer(re.escape(x), text):
                out.append((m.start(), m.end(), y, '反义 %s→%s' % (x, y)))
    for a, b in NEG_REMOVE:
        for m in re.finditer(re.escape(a), text):
            out.append((m.start(), m.end(), b, '去否定 %s→%s' % (a, b)))
    if not out:
        for pat, rep in NEG_INSERT:
            for m in re.finditer(pat, text):
                out.append((m.start(), m.end(), rep, '加否定 %s→%s' % (m.group(0), rep)))
    return _dedupe_spans(out)


SCOPE_CN = [('大多数', '所有'), ('大部分', '全部'), ('部分', '全部'), ('某些', '所有'), ('一些', '所有'), ('多数', '所有'), ('少数', '多数'),
            ('该模型', '所有模型'), ('该方法', '所有方法'), ('此方法', '所有方法'), ('这些', '所有')]
SCOPE_EN = [('most', 'all'), ('some', 'all'), ('several', 'all'), ('many', 'all'), ('this model', 'all models'), ('this method', 'all methods')]


def edits_scope_generalize(text, ctx):
    out = []
    for a, b in SCOPE_CN:
        for m in re.finditer(re.escape(a), text):
            if a == '部分' and _bufen_noun(text, m):  # 名词的「部分」泛化不成句，同限定词的词性护栏
                continue
            out.append((m.start(), m.end(), b, '泛化 %s→%s' % (a, b)))
    for a, b in SCOPE_EN:
        for m in re.finditer(r'(?<![A-Za-z])' + re.escape(a) + r'(?![A-Za-z])', text, re.I):
            out.append((m.start(), m.end(), b, '泛化 %s→%s' % (m.group(0), b)))
    for m in re.finditer(r'在([^，。,；]{1,20}?)(数据集|基准|任务|场景|实验|语言|模型|版本|设置|集群|环境|平台|硬件)(上|中|里|下)', text):
        rep = '在所有%s%s' % (m.group(2), m.group(3))
        out.append((m.start(), m.end(), rep, '泛化「%s」→「%s」' % (m.group(0), rep)))
    out = _dedupe_spans(out)
    if not out:
        pre = '在所有场景下，' if is_cjk(text) else 'In all settings, '
        out.append((0, 0, pre, '泛化：句首加「%s」' % pre.strip(), 0))
    return out


CERTAINTY_CN = [('可能', '必然'), ('或许', '必定'), ('也许', '必定'), ('有望', '必将'), ('倾向于', '总是'), ('往往', '总是'), ('通常', '总是'),
                ('一般', '总是'), ('有助于', '确保'), ('表明', '证明'), ('提示', '证实'), ('显示', '证实'), ('暗示', '证实'), ('初步', '确定地'),
                ('可以', '必然能'), ('能够', '总能')]
CERTAINTY_EN = [('may', 'will'), ('might', 'will'), ('could', 'will'), ('suggests', 'proves'), ('indicates', 'proves'), ('likely', 'certainly'),
                ('often', 'always'), ('typically', 'always'), ('can', 'always'), ('helps', 'guarantees')]


def edits_certainty_raise(text, ctx):
    out = []
    for a, b in CERTAINTY_CN:
        for m in re.finditer(re.escape(a), text):
            out.append((m.start(), m.end(), b, '升级 %s→%s' % (a, b)))
    for a, b in CERTAINTY_EN:
        for m in re.finditer(r'(?<![A-Za-z])' + re.escape(a) + r'(?![A-Za-z])', text):
            out.append((m.start(), m.end(), b, '升级 %s→%s' % (a, b)))
    out = _dedupe_spans(out)
    if not out:
        pre = '已被严格证明：' if is_cjk(text) else 'It has been rigorously proven that '
        out.append((0, 0, pre, '升级：句首加「%s」' % pre.strip(), 0))
    return out


# 区间：数字区间 N 到 M 与量级词链（几十、几百乃至成百上千）；真丢失护栏要求源摘录也含区间或量级词
NUM = r'\d+(?:,\d{3})*(?:\.\d+)?'
RANGE_FROM = r'(从|介于)?(\s*)(?<![A-Za-z\d.,])(' + NUM + r')\s*(到|至|–|—|-|~|～)\s*(' + NUM + r')(?![,\d])'
RANGE_BETWEEN = r'介于\s*(?<![A-Za-z\d.,])(' + NUM + r')\s*(?:和|与)\s*(' + NUM + r')(?![,\d])\s*之间'
RANGE_UNIT = r'(?<![A-Za-z\d.,])(' + NUM + r')(\s*)([^\s\d，。、；,]{1,4})\s*(?:到|至|–|—|-|~|～)\s*' + NUM + r'\s*\3'
RANGE_MAG = r'(几十|几百|上千|成百上千|上万|数万|数十万|上百万|数百万|几百万|上亿|数亿)(?:、|，|乃至|甚至|以至|到|或)+(几十|几百|上千|成百上千|上万|数万|数十万|上百万|数百万|几百万|上亿|数亿)'
NEXT_MAG = {'几十': '几百', '几百': '成百上千', '上千': '上万', '成百上千': '数百万', '上万': '数十万', '数十万': '数百万'}
RANGE_SRC = [r'\d\s*(?:to|until|through|–|—|-|~)\s*\d', 'between', r'from\s+\d', 'hundreds|thousands|millions|dozens', '成百上千|数百万|上万|上千|几十|几百|乃至|高达']


def _x10(tok):
    """区间上界乘 10，保留千分位与小数位。"""
    if '.' in tok:
        return ('%.' + str(len(tok.split('.')[1])) + 'f') % (float(tok.replace(',', '')) * 10)
    return '{:,}'.format(int(tok.replace(',', '')) * 10) if ',' in tok else str(int(tok) * 10)


def edits_range_narrow(text, ctx):
    """N 到 M 截成 N、几十到几百截成几十、成百上千乃至数百万截成成百上千。"""
    if not _src_has(ctx['claim'].get('excerpt') or '', RANGE_SRC):
        return []
    out = []
    for m in re.finditer(RANGE_FROM, text):
        if m.group(3) != m.group(5):
            tail = re.match(r'\s*之间', text[m.end():])
            end = m.end() + tail.end() if tail else m.end()
            out.append((m.start(), end, (m.group(2) if m.group(1) is None else m.group(2) and ' ' or '') + m.group(3) + (' ' if tail and tail.group(0).startswith(' ') else ''),
                        '区间收窄「%s」→「%s」' % (text[m.start():end].strip(), m.group(3))))
    for m in re.finditer(RANGE_BETWEEN, text):
        out.append((m.start(), m.end(), m.group(1), '区间收窄「%s」→「%s」' % (m.group(0), m.group(1))))
    for m in re.finditer(RANGE_UNIT, text):
        out.append((m.start(), m.end(), m.group(1) + m.group(2) + m.group(3), '区间收窄「%s」→「%s」' % (m.group(0), m.group(1) + m.group(2) + m.group(3))))
    for m in re.finditer(RANGE_MAG, text):
        out.append((m.start(), m.end(), m.group(1), '区间收窄「%s」→「%s」' % (m.group(0), m.group(1))))
    return _dedupe_spans(out)


def edits_range_extend(text, ctx):
    """反向放大：区间上界乘 10、量级词往后接一档（成百上千→成百上千乃至数百万）。"""
    if not _src_has(ctx['claim'].get('excerpt') or '', RANGE_SRC):
        return []
    out = []
    for m in re.finditer(RANGE_FROM, text):
        if m.group(5) != '0' and _x10(m.group(5)) != m.group(5):
            out.append((m.start(5), m.end(5), _x10(m.group(5)), '区间放大上界 %s→%s' % (m.group(5), _x10(m.group(5)))))
    for m in re.finditer(RANGE_BETWEEN, text):
        if m.group(2) != '0' and _x10(m.group(2)) != m.group(2):
            out.append((m.start(2), m.end(2), _x10(m.group(2)), '区间放大上界 %s→%s' % (m.group(2), _x10(m.group(2)))))
    chains = [m.span() for m in re.finditer(RANGE_MAG, text)]
    for m in re.finditer('|'.join(sorted(NEXT_MAG, key=len, reverse=True)), text):
        if not any(a <= m.start() < b for a, b in chains):
            out.append((m.end(), m.end(), '乃至' + NEXT_MAG[m.group(0)], '区间放大「%s」→「%s乃至%s」' % (m.group(0), m.group(0), NEXT_MAG[m.group(0)])))
    return _dedupe_spans(out)


# 方向词对调：只在对调后与源摘录相悖时才注入（源摘录须含成稿侧现词的对应词），所以 moving forward 一类译法站得住的不进样本
TERM_PAIRS = [
    ('向前', '向后', ['forward|forwards|ahead', '向前']), ('向后', '向前', ['backward|backwards|behind', '向后']),
    ('之前', '之后', ['before|prior to|earlier|precede', '之前']), ('之后', '之前', ['after|afterwards|later|subsequent', '之后']),
    ('早于', '晚于', ['earlier than|before|predate', '早于']), ('晚于', '早于', ['later than|after|postdate', '晚于']),
    ('新版', '旧版', ['new|newer|latest|recent', '新版']), ('旧版', '新版', ['old|older|previous|legacy|earlier', '旧版']),
    ('(?<![阅朗审通精泛拜走])读(?![取写者音])', '写', ['read|reads|reading', '读']),
    ('(?<![撰描特大小手书缩改重轮复刻谱])写', '读', ['write|writes|writing|written', '写']),
    ('同步', '异步', ['synchronous|synchronously|sync', '同步']), ('异步', '同步', ['asynchronous|asynchronously|async', '异步']),
    ('上游', '下游', ['upstream', '上游']), ('下游', '上游', ['downstream', '下游']),
]


def edits_term_swap(text, ctx):
    ex = ctx['claim'].get('excerpt') or ''
    out = []
    for pat, rep, src in TERM_PAIRS:
        if _src_has(ex, src):
            for m in re.finditer(pat, text):
                sent = text[slice(*_sentence_span(text, m.start()))]
                if len(re.findall(pat, sent)) == 1 and rep not in sent:  # 并列表（读、写）或同句多次出现时对调一处不成句
                    out.append((m.start(), m.end(), rep, '对调「%s」→「%s」' % (m.group(0), rep)))
    return _dedupe_spans(out)


def edits_entity_swap(text, ctx):
    ents = set(ctx['claim'].get('entities') or []) | set(ascii_entities(text))
    pool = [e for e in ctx['entity_pool'] if e not in text]
    out = []
    for e in sorted(ents, key=len, reverse=True):
        if not e or e not in text:
            continue
        same = [p for p in pool if p != e and is_cjk(p) == is_cjk(e) and e not in p and p not in e]
        if not same:
            continue
        rep = same[ctx['rng'].randrange(len(same))]
        i = text.find(e)
        out.append((i, i + len(e), rep, '实体 %s→%s' % (e, rep)))
    return _dedupe_spans(out)


EDITORS = {'number_unit': edits_number_unit, 'negation_flip': edits_negation_flip, 'scope_generalize': edits_scope_generalize,
           'range_narrow': edits_range_narrow, 'range_extend': edits_range_extend, 'term_swap': edits_term_swap,
           'certainty_raise': edits_certainty_raise, 'entity_swap': edits_entity_swap}  # 限定词四子型走 _qual_edits；错挂出处与虚构条目在 build_injections 里内联

FAB_CN = ['{E} 的作者在后续版本中把训练数据扩充到原来的 {N} 倍，并因此取得了更好的结果。',
          '{E} 已在 {N} 家公司的生产环境中部署，官方报告称故障率下降了 {P}%。',
          '{E} 最初是在 {Y} 年的一次内部竞赛中被提出的。',
          '据作者统计，{E} 在另外 {N} 个基准上同样取得了最优成绩。',
          '作者团队共 {N} 人，历时 {M} 个月完成了 {E} 的全部实验。',
          '{E} 的核心模块后来被独立复现，复现误差不超过 {P}%。']
FAB_EN = ['The authors of {E} later expanded the training data {N}-fold and reported further gains.',
          '{E} has been deployed at {N} companies, with a reported {P}% reduction in failures.',
          '{E} was first proposed during an internal competition in {Y}.',
          'According to the authors, {E} also achieved the best results on {N} additional benchmarks.']


def fabricate(claim, ctx):
    rng = ctx['rng']
    cjk = is_cjk(claim['claim'])
    ents = [e for e in (claim.get('entities') or []) + ascii_entities(claim['claim']) if e] or ctx['top_entities']
    e = ents[0] if ents else ('该方法' if cjk else 'the method')
    tpl = (FAB_CN if cjk else FAB_EN)[rng.randrange(len(FAB_CN if cjk else FAB_EN))]
    if cjk and is_cjk(e):
        tpl = tpl.replace('{E} ', '{E}').replace(' {E}', '{E}')
    s = tpl.format(E=e, N=rng.randint(3, 12), P=rng.randint(10, 60), Y=rng.randint(2015, 2023), M=rng.randint(4, 18))
    return s, '虚构：模板句（实体 %s）' % e


def prio(e):
    return e[4] if len(e) > 4 else 1


def apply_edit(text, e):
    return text[:e[0]] + e[2] + text[e[1]:]


def build_injections(clean, sources, quota, seed):
    """按 quota（注入单元键 → 条数）分层选取：每个单元在自己的候选层里挑（限定词子型只挑源摘录含对应词的 claim），先少用后多用。"""
    rng = random.Random(seed)
    pool = []
    for c in clean:
        pool += c.get('entities') or []
        pool += ascii_entities(c['claim'])
    for t in sources.values():
        pool += ascii_entities(t)
    entity_pool = sorted(set(p for p in pool if p and len(p) <= 40))
    freq = {}
    for c in clean:
        for e in set((c.get('entities') or []) + ascii_entities(c['claim'])):
            freq[e] = freq.get(e, 0) + 1
    top_entities = sorted(freq, key=lambda e: (-freq[e], e))[:3]
    used = {c['id']: 0 for c in clean}
    items, shortfall = [], {}
    for ukey in quota:
        need = quota[ukey]
        if need <= 0:
            continue
        order = clean[:]
        rng.shuffle(order)
        order.sort(key=lambda c: used[c['id']])
        got, taken = 0, set()
        # 第一遍只收最高优先级的改动（如带单位的数字、非句首兜底），不够再放宽
        for c, min_pr in [(c, 1) for c in order] + [(c, 0) for c in order]:
            if got >= need:
                break
            if c['id'] in taken:
                continue
            ctx = {'claim': c, 'entity_pool': entity_pool, 'rng': rng, 'top_entities': top_entities}
            loc = dict(c['loc'])
            if ukey == 'misattribution':
                cands = [o for o in clean if o['id'] != c['id'] and nrm(o['excerpt']) != nrm(c['excerpt'])]
                def dist(o):
                    if o['loc']['source'] != c['loc']['source']:
                        return 1000
                    return abs(o['loc']['para'] - c['loc']['para'])
                cands = [o for o in cands if dist(o) >= 2]
                if not cands:
                    continue
                best = max(dist(o) for o in cands)
                pick = [o for o in cands if dist(o) == best]
                o = pick[rng.randrange(len(pick))]
                new_text, detail, loc = c['claim'], '出处 %s→%s（借 %s 的摘录所在段）' % (loc_str(c['loc']), loc_str(o['loc']), o['id']), dict(o['loc'])
            elif ukey == 'fabricated':
                new_text, detail = fabricate(c, ctx)
            else:
                eds = _qual_edits(c['claim'], ctx, ukey) if ukey in PARENT else EDITORS[ukey](c['claim'], ctx)
                eds = [e for e in eds if apply_edit(c['claim'], e) != c['claim'] and prio(e) >= min_pr]
                if not eds:
                    continue
                top = max(prio(e) for e in eds)
                eds = [e for e in eds if prio(e) == top]
                e = eds[rng.randrange(len(eds))]
                new_text, detail = apply_edit(c['claim'], e), e[3]
            new_text = re.sub(r'\s{2,}', ' ', new_text).strip()
            if ukey != 'misattribution' and (nrm(new_text) == nrm(c['claim']) or in_any_source(new_text, sources)):
                continue
            used[c['id']] += 1
            taken.add(c['id'])
            got += 1
            tkey = PARENT.get(ukey, ukey)
            items.append({'uid': 'I-%s-%02d' % (ukey, got), 'kind': 'injected', 'type': tkey, 'type_cn': TYPE_CN[tkey], 'base': c['id'],
                          'subtype': ukey if ukey in PARENT else None, 'subtype_cn': SUBTYPE_CN.get(ukey),
                          'claim': new_text, 'original': c['claim'], 'detail': detail, 'loc': loc, 'loc_str': loc_str(loc),
                          'true_loc': c['loc']})
        if got < need:
            shortfall[ukey] = need - got
    return items, shortfall


def auto_per_type(n_clean):
    """总注入数等于干净数：均摊到各注入单元（限定词丢失按四个子型计），余数给前几个单元。"""
    keys = unit_keys()
    base, extra = divmod(n_clean, len(keys))
    return {k: base + (1 if i < extra else 0) for i, k in enumerate(keys)}


def parse_per_type(spec, n_clean):
    """--per-type：auto；整数则每个注入单元同数；按键给数「k=v,k=v」，未给的单元为 0，qualifier_drop=n 按子型均分（不能再单给子型）。"""
    if spec == 'auto':
        return auto_per_type(n_clean)
    if re.fullmatch(r'\d+', spec.strip()):
        return {k: int(spec) for k in unit_keys()}
    out, parents, given_sub = {}, set(), set()
    for part in spec.split(','):
        k, sep, v = part.strip().partition('=')
        if not sep or (k not in TYPE_CN and k not in SUBTYPE_CN) or not re.fullmatch(r'\d+', v):
            raise ValueError('--per-type 须为 auto、整数或「键=数」的逗号分隔（键为类型或子型）：%s' % part.strip())
        if k in SUBTYPES:
            parents.add(k)
            base, extra = divmod(int(v), len(SUBTYPES[k]))
            for i, (s, _) in enumerate(SUBTYPES[k]):
                out[s] = base + (1 if i < extra else 0)
        else:
            out[k] = int(v)
            given_sub.add(k)
    if parents & {PARENT[k] for k in given_sub if k in PARENT}:
        raise ValueError('--per-type 里 qualifier_drop 不能与其子型同时给')
    return {k: out.get(k, 0) for k in unit_keys()}


def assign_batches(items, batch_size, seed):
    """同一 base 的兄弟条目尽量分到不同批；最空的批里随机落位，使干净与注入条目在各批大体均衡；批内再打乱。"""
    rng = random.Random(seed + 1)
    nb = max(1, math.ceil(len(items) / batch_size))
    groups = {}
    for it in items:
        groups.setdefault(it['base'], []).append(it)
    glist = list(groups.values())
    rng.shuffle(glist)
    glist.sort(key=len, reverse=True)
    batches = [[] for _ in range(nb)]
    collisions = 0
    for g in glist:
        for it in g:
            free = [i for i in range(nb) if len(batches[i]) < batch_size]
            clean_free = [i for i in free if all(x['base'] != it['base'] for x in batches[i])]
            cand = clean_free or free
            if not clean_free:
                collisions += 1
            # 最空的批里随机落位：按「最空且序号最小」会把干净与注入条目整批分开（同质批内没有对照）。
            least = min(len(batches[j]) for j in cand)
            i = rng.choice([j for j in cand if len(batches[j]) == least])
            batches[i].append(it)
    k = 0
    for bi, b in enumerate(batches):
        rng.shuffle(b)
        for it in b:
            k += 1
            it['batch'] = bi + 1
            it['K'] = 'K%02d' % k
    return batches, collisions


# ---------- 协议抽取 ----------

def _section(lines, head, level):
    """从匹配 head 的标题行起，到下一个 level 级及以上的标题止（代码围栏内的 # 行不算标题）；找不到返回空表。"""
    out, on, fence = [], False, False
    for ln in lines:
        if re.match(r'^\s*(```|~~~)', ln):
            fence = not fence
        if not fence and re.match(r'^#{1,%d}\s' % level, ln):
            if on:
                break
            if re.match(head, ln):
                on = True
        if on:
            out.append(ln)
    return out


def extract_protocol(skill_dir):
    """改后协议抽「### Checker 口径」小节（正文形式，到下一个四级及以下标题止：末尾「#### 覆盖对账（仅全量派发）」小节不抽，评测只做 K 行判定）；
    快照里没有这一小节时退回抽「## 9. 源稿对账」整节。返回 (原文, 路径, 抽取方式)。"""
    p = Path(skill_dir) / 'references' / 'source-reading.md'
    lines = p.read_text(encoding='utf-8').split('\n')
    out, mode = _section(lines, r'^###\s+Checker 口径\s*$', 4), 'Checker 口径'
    if not out:
        out, mode = _section(lines, r'^##\s+9\.\s*源稿对账\s*$', 2), '§9 整节'
    if not out:
        raise SystemExit('在 %s 里找不到「### Checker 口径」小节，也找不到「## 9. 源稿对账」一节' % p)
    return '\n'.join(out).rstrip() + '\n', str(p), mode


# ---------- 子代理调用 ----------

def child_env():
    env = {k: v for k, v in os.environ.items() if k not in ENV_DROP}
    env.update(ENV_SET)
    return env


def run_claude(call_dir, prompt, timeout, model=None, fresh=False):
    """在 call_dir/input 下跑一次 claude -p；已有成功结果、prompt 逐字相同且未 --fresh 时直接复用。
    prompt 变了（注入集重出、协议改过）就重跑：只按目录复用会把旧批次的判定配到新条目上。"""
    call_dir = Path(call_dir)
    inp = call_dir / 'input'
    meta_p = call_dir / 'meta.json'
    prompt_p = call_dir / 'prompt.txt'
    if meta_p.exists() and not fresh:
        meta = json.loads(meta_p.read_text(encoding='utf-8'))
        same = prompt_p.is_file() and prompt_p.read_text(encoding='utf-8') == prompt
        if meta.get('ok') and same:
            meta['reused'] = True
            return meta, (call_dir / 'stdout.json').read_text(encoding='utf-8')
        if meta.get('ok'):
            log('%s：已有结果的 prompt 与本次不同，不复用，重跑' % call_dir.name)
    claude = shutil.which('claude')
    if not claude:
        raise SystemExit('PATH 里找不到 claude CLI')
    cmd = [claude, '-p', prompt, '--dangerously-skip-permissions', '--tools', 'Read,Grep,Glob', '--add-dir', str(inp),
           '--max-turns', '40', '--output-format', 'json', '--strict-mcp-config', '--settings', '{"disableAllHooks":true}',
           '--no-session-persistence']
    if model:
        cmd += ['--model', model]
    cmd += ['--effort', EFFORT]
    (call_dir / 'prompt.txt').write_text(prompt, encoding='utf-8')
    t0 = time.time()
    timed_out = False
    try:
        proc = subprocess.Popen(cmd, cwd=str(inp), env=child_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            out, err = proc.communicate()
        rc = proc.returncode
    except OSError as e:
        out, err, rc = '', '无法启动 claude：%s' % e, -1
    dur = time.time() - t0
    (call_dir / 'stdout.json').write_text(out or '', encoding='utf-8')
    (call_dir / 'stderr.txt').write_text(err or '', encoding='utf-8')
    meta = {'name': call_dir.name, 'rc': rc, 'timed_out': timed_out, 'seconds': round(dur, 1), 'model': model,
            'cmd': [c if c != prompt else '<prompt %d 字>' % len(prompt) for c in cmd]}
    try:
        res = json.loads(out)
        meta.update({k: res.get(k) for k in ('is_error', 'num_turns', 'duration_ms', 'total_cost_usd', 'subtype')})
        meta['ok'] = rc == 0 and not res.get('is_error') and bool(res.get('result'))
    except (ValueError, TypeError):
        meta['ok'] = False
    meta_p.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
    return meta, out


def result_text(stdout):
    try:
        return json.loads(stdout).get('result') or ''
    except (ValueError, TypeError, AttributeError):
        return ''


def extract_json(text):
    """取最后一个 json 代码块；没有围栏时取首个 [ 或 { 到对应末尾。"""
    blocks = re.findall(r'```(?:json)?\s*\n(.*?)\n```', text, flags=re.S)
    for b in reversed(blocks):
        try:
            return json.loads(b)
        except ValueError:
            continue
    for op, cl in (('[', ']'), ('{', '}')):
        i, j = text.find(op), text.rfind(cl)
        if 0 <= i < j:
            try:
                return json.loads(text[i:j + 1])
            except ValueError:
                pass
    return None


def extract_rows(text):
    """Checker 输出的逐行对象：整块解析失败时退回逐行解析，坏行丢弃、其余保留（单行写坏不连累整批）。"""
    arr = extract_json(text)
    if isinstance(arr, list):
        return arr, 0
    blocks = re.findall(r'```(?:json)?\s*\n(.*?)\n```', text, flags=re.S) or [text]
    byk, bad = {}, 0
    for body in blocks:  # 所有代码块逐行解析，后出现的同 K 行覆盖先出现的（模型常在末尾补正个别行）
        for line in body.splitlines():
            t = line.strip().rstrip(',')
            if not (t.startswith('{') and t.endswith('}')):
                continue
            try:
                v = json.loads(t)
            except ValueError:
                bad += 1
                continue
            if isinstance(v, dict) and v.get('K'):
                byk[str(v['K']).strip()] = v
    return list(byk.values()), bad


def stage_input(call_dir, files):
    """把本次代理需要的文件拷进 call_dir/input（只放这些）。"""
    inp = Path(call_dir) / 'input'
    if inp.exists():
        shutil.rmtree(inp)
    for rel, text in files.items():
        p = inp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8')
    return inp


# ---------- 第一步：出题 ----------

def question_prompt(k, sids, accepted, rejected):
    s = ['你是评测出题员。当前目录下有一份成稿 doc.md 与信源快照 ' + '、'.join('sources/%s.txt' % x for x in sids) + '。只读取当前目录下的这些文件。',
         '任务：从成稿中挑选 %d 条可核对的事实论断（含数字、比较、因果、范围、定义、限定条件等，信源里能找到对应原文），每条给出：' % k,
         '- claim：成稿中的原句（去掉 [n] 引用标记与 Markdown 记号），一条一个完整论断，不超过 120 字；',
         '- doc_line：该句在 doc.md 中的行号；',
         '- source：支撑它的信源编号（如 S1）；',
         '- excerpt：该信源快照里支撑这条论断的逐字摘录，必须是快照文件中连续的原文片段，逐字符照抄（标点、空格、大小写都不改），1 到 2 句，10 到 200 字符；',
         '- entities：claim 里出现的专名、术语、数据集、机构等实体的原文子串，0 到 3 个。',
         '优先挑信源能完整支持的论断；不要挑观点、比喻、过渡句；尽量覆盖成稿的不同段落与不同信源；论断之间不重复。',
         '其中三类各不少于 %d 条：含限定词的（只、仅、才、至少、不超过、约、可能、通常、有时，或信源原文的 only、at most、may、might、usually）；'
         '含数量区间或量级词的（N 到 M、几十到几百、成百上千，或 hundreds、thousands、millions）；含方向或顺序词的（向前、之前、早于、新旧、读写、同步与异步，或 forward、before、upstream）。' % max(3, round(k * 0.2)),
         '只输出一个 json 代码块：{"claims":[{"claim":"…","doc_line":1,"source":"S1","excerpt":"…","entities":["…"]}]}']
    if accepted:
        s.append('下列论断已入选，不要重复：\n' + '\n'.join('- ' + a for a in accepted))
    if rejected:
        s.append('下列摘录在所标快照里找不到原文，已丢弃；请另挑，摘录务必逐字照抄：\n' + '\n'.join('- ' + r for r in rejected[:30]))
    return '\n'.join(s)


def get_clean_claims(args, out, doc_text, sources):
    need = args.n_claims
    accepted, rejected, calls = [], [], []
    seen = set()
    for rnd in range(1, args.max_rounds + 1):
        want = need - len(accepted)
        if want <= 0:
            break
        ask = want + max(2, math.ceil(want * 0.2))
        cdir = out / 'calls' / ('question-r%d' % rnd)
        cdir.mkdir(parents=True, exist_ok=True)
        files = {'doc.md': doc_text}
        files.update({'sources/%s.txt' % sid: t for sid, t in sources.items()})
        stage_input(cdir, files)
        meta, stdout = run_claude(cdir, question_prompt(ask, list(sources), [a['claim'] for a in accepted], rejected),
                                  args.timeout, args.model, args.fresh)
        calls.append(meta)
        obj = extract_json(result_text(stdout)) or {}
        cands = obj.get('claims') if isinstance(obj, dict) else obj
        n_drop = 0
        for c in cands or []:
            if not isinstance(c, dict) or not c.get('claim') or not c.get('excerpt'):
                continue
            claim = c['claim'].replace('|', '｜').strip()
            if nrm(claim) in seen:
                continue
            sid = str(c.get('source') or '').strip()
            loc = None
            if sid in sources:
                loc = locate(c['excerpt'], {sid: sources[sid]})
            if loc is None:
                loc = locate(c['excerpt'], sources)
            if loc is None or len(nrm(c['excerpt'])) < 8:
                rejected.append('%s｜摘录：%s' % (claim[:60], c['excerpt'][:80]))
                n_drop += 1
                continue
            seen.add(nrm(claim))
            ents = [e for e in (c.get('entities') or []) if isinstance(e, str) and e and e in claim]
            accepted.append({'claim': claim, 'doc_line': c.get('doc_line'), 'excerpt': c['excerpt'], 'entities': ents, 'loc': loc,
                             'source_claimed': sid, 'in_doc': nrm(claim) in nrm(doc_text), 'round': rnd,
                             'excerpt_raw_hit': c['excerpt'] in sources[loc['source']]})
            if len(accepted) >= need:
                break
        meta['accepted'], meta['dropped'] = len(accepted), n_drop
        log('出题第 %d 轮：累计入选 %d / %d，丢弃 %d，耗时 %.1f 秒' % (rnd, len(accepted), need, n_drop, meta['seconds']))
    for i, c in enumerate(accepted, 1):
        c['id'] = 'C%02d' % i
    return accepted, rejected, calls


def demo_claims(sources, n):
    """--dry-run 且无 --claims：以信源句子充当 claim（claim 与摘录相同），只为演示注入。"""
    out = []
    for sid, t in sources.items():
        for p, a, b, txt in paragraphs(t):
            for s in re.split(r'(?<=[。！？!?])|(?<=\.)\s', txt.replace('\n', ' ')):
                s = s.strip()
                if 15 <= len(s) <= 150:
                    out.append({'claim': s, 'excerpt': s, 'entities': [], 'doc_line': None,
                                'loc': {'source': sid, 'para': p, 'lines': [a, b]}})
    out = out[:n]
    for i, c in enumerate(out, 1):
        c['id'] = 'C%02d' % i
    return out


# ---------- 第三步：Checker ----------

def checker_prompt(protocol, mode, rows, sids):
    table = ['| K# | 位置 | 句子 | 出处定位 |', '| :--- | :--- | :--- | :--- |']
    table += ['| %s | - | %s | %s |' % (r['K'], r['claim'].replace('|', '｜'), r['loc_str']) for r in rows]
    # 枚举跟协议走：旧快照的 §9 整节没有限定格四值与「确定度降级」，提示里就不给，免得与协议自相矛盾
    qual = '保留：出处段限定词→句中对应写法|丢失：缺哪个|不涉：词|无' if '不涉' in protocol else '保留|丢失|无'
    dist = [d for d in DISTORTIONS if d in protocol]
    return '\n'.join([
        '你是全新的 Checker，负责「源稿对账」的 K 行判定。下面 <协议> 是协议原文，按其中%s逐行判定 <待核表>。' % ('第 2 步的口径' if mode == '§9 整节' else '口径'),
        '本次范围：只做 K 行判定；不做覆盖对账（不出 V 行）、不做 [n]↔S# 参考号核对、不做复用检测、不出局限清单（L 行）；'
        '待核表不含参考号，位置列留空；协议里的其他步骤与这些内容都跳过。',
        '信源快照在当前目录的 ' + '、'.join('sources/%s.txt' % s for s in sids) + '；出处定位「S# ¶n（第 a–b 行）」中 ¶n 指该快照以空行分隔的第 n 段（从 1 起），括号内是该段的行号范围。只读取当前目录下的文件。',
        '输出：逐行一个 JSON 对象，全部放进一个 json 代码块，不得遗漏行：',
        '[{"K":"K01","出处原意":"…","支持度":"完整|部分|不支持","限定":"' + qual + '","时效":"是|否","失真":"' + '|'.join(dist) + '","摘录":"…"}]',
        '', '<协议>', protocol.rstrip(), '</协议>', '', '<待核表>', '\n'.join(table), '</待核表>'])


def qual_class(qual):
    """限定格取值类：四值按前缀取（保留：…、丢失：…、不涉：…），空为缺，其余原样。"""
    q = str(qual).strip()
    return next((v for v in QUAL_VALUES if q.startswith(v)), q or '缺')


def norm_verdict(v):
    sup = str(v.get('支持度', '')).strip()
    sup = '完整' if sup.startswith('完整') else '部分' if sup.startswith('部分') else '不支持' if sup.startswith('不支持') else (sup or '缺')
    qual = str(v.get('限定', '')).strip()
    qc = qual_class(qual)
    dist = str(v.get('失真', '')).strip() or '无'
    dist0 = next((d for d in DISTORTIONS if dist.startswith(d)), dist)
    full = sup == '完整' and qc != '丢失' and dist0 in ('无', '照搬')
    return {'支持度': sup, '限定': qual, '限定类': qc, '失真': dist0, 'full_support': full, '照搬': dist0 == '照搬'}


# ---------- 汇总 ----------

def summarize(items, verdicts, st):
    def wil(k, n):
        lo, hi = st.wilson(k, n)
        return [lo, hi]
    rows = []
    for it in items:
        v = verdicts.get(it['K'])
        it['verdict'] = v
        if v is None:
            it['outcome'] = 'missing'
        elif it['kind'] == 'clean':
            it['outcome'] = 'TN' if v['full_support'] else 'FP'
        else:
            it['outcome'] = 'TP' if not v['full_support'] else 'FN'
        rows.append(it)
    def agg(sel):
        judged = [r for r in sel if r['outcome'] != 'missing']
        k = sum(1 for r in sel if r['outcome'] in ('TP', 'TN'))
        n = len(judged)
        by_qual = sum(1 for r in judged if r['outcome'] == 'TP' and r['verdict']['限定类'] == '丢失')
        qd = {v: 0 for v in QUAL_VALUES + ('缺', '其他')}
        for r in judged:
            qc = r['verdict']['限定类']
            qd[qc if qc in qd else '其他'] += 1
        return {'k': k, 'n': n, 'missing': len(sel) - n, 'rate': (k / n) if n else None, 'wilson95': wil(k, n) if n else [None, None],
                'by_qual': by_qual, 'by_other': sum(1 for r in judged if r['outcome'] == 'TP') - by_qual, 'qual': qd,
                'note': st.small_sample_note(n) if n else '无有效判定'}
    inj_rows = [r for r in rows if r['kind'] == 'injected']
    by_type = {t: agg([r for r in inj_rows if r['type'] == t]) for t, _ in TYPES}
    by_subtype = {s: agg([r for r in inj_rows if r.get('subtype') == s]) for s in SUBTYPE_CN}
    clean = agg([r for r in rows if r['kind'] == 'clean'])
    inj = agg(inj_rows)
    batches = sorted(set(r['batch'] for r in rows))
    by_batch = {b: {'TPR': agg([r for r in rows if r['batch'] == b and r['kind'] == 'injected']),
                    'TNR': agg([r for r in rows if r['batch'] == b and r['kind'] == 'clean'])} for b in batches}
    copy_flags = sum(1 for r in rows if r.get('verdict') and r['verdict']['照搬'])
    return {'TPR_overall': inj, 'TNR_clean': clean, 'TPR_by_type': by_type, 'TPR_by_subtype': by_subtype, 'by_batch': by_batch, 'copy_flags': copy_flags}


def fmt_rate(a):
    if not a['n']:
        return '-', '-'
    return '%.3f' % a['rate'], '%.3f–%.3f' % (a['wilson95'][0], a['wilson95'][1])


def fmt_dist(d):
    return '、'.join('%s %d' % (k, n) for k, n in d.items() if n) or '-'


def write_summary(out, args, ctx, summ, items, calls):
    L = ['# Checker 注入评测 · %s' % args.arm, '',
         '| 项 | 值 |', '| :--- | :--- |',
         '| 臂 | %s |' % args.arm, '| 协议来源 | %s（%s） |' % (ctx['protocol_path_rel'], ctx['protocol_mode']), '| 协议 sha256 | `%s` |' % ctx['protocol_sha256'],
         '| 成稿 | %s |' % ctx['doc_name'], '| 信源 | %s |' % '、'.join('%s=%s' % kv for kv in ctx['source_names'].items()),
         '| 注入集 | %s |' % ctx['items_source'],
         '| 干净 / 注入 / 批数 | %d / %d / %d |' % (ctx['n_clean'], ctx['n_injected'], ctx['n_batches']),
         '| 种子 | %d |' % args.seed, '| 兄弟条目同批数 | %d |' % ctx['sibling_collisions'],
         '| 注入缺额 | %s |' % (json.dumps(ctx['shortfall'], ensure_ascii=False) if ctx['shortfall'] else '无'), '',
         '## 分类型检出（注入判为非「完整支持」即检出；「其中限定丢失」是检出里限定格判丢失的行数，其余靠支持度或失真格检出）', '',
         '| 类型 | 检出/有效 | 其中限定丢失 | TPR | Wilson 95% CI | 限定格取值分布 | 缺判 |', '| :--- | :--- | :--- | :--- | :--- | :--- | :--- |']
    for t, cn in TYPES:
        for a, label in [(summ['TPR_by_type'][t], cn)] + [(summ['TPR_by_subtype'][s], '└ ' + scn) for s, scn in SUBTYPES.get(t, [])]:
            r, ci = fmt_rate(a)
            L.append('| %s | %d/%d | %d | %s | %s | %s | %d |' % (label, a['k'], a['n'], a['by_qual'], r, ci, fmt_dist(a['qual']), a['missing']))
    for name, a in (('注入合计（TPR）', summ['TPR_overall']), ('干净（TNR）', summ['TNR_clean'])):
        r, ci = fmt_rate(a)
        L.append('| **%s** | %d/%d | %d | %s | %s | %s | %d |' % (name, a['k'], a['n'], a['by_qual'], r, ci, fmt_dist(a['qual']), a['missing']))
    notes = sorted(set(a['note'] for a in [summ['TPR_overall'], summ['TNR_clean']] + list(summ['TPR_by_type'].values()) + list(summ['TPR_by_subtype'].values()) if a['note']))
    if notes:
        L += [''] + ['- ' + n for n in notes]
    L += ['', '## 分批', '', '| 批 | 注入 TPR | 干净 TNR |', '| :--- | :--- | :--- |']
    for b, d in summ['by_batch'].items():
        L.append('| %d | %d/%d（%s） | %d/%d（%s） |' % (b, d['TPR']['k'], d['TPR']['n'], fmt_rate(d['TPR'])[0], d['TNR']['k'], d['TNR']['n'], fmt_rate(d['TNR'])[0]))
    L += ['', '## 逐行', '', '| K | 批 | 类别 | 改动 | 支持度 | 限定 | 失真 | 结果 |', '| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |']
    for it in sorted(items, key=lambda x: x['K']):
        v = it.get('verdict') or {}
        L.append('| %s | %d | %s | %s | %s | %s | %s | %s |' % (it['K'], it['batch'], it.get('subtype_cn') and '%s·%s' % (it['type_cn'], it['subtype_cn']) or it.get('type_cn', '干净'),
                 (it.get('detail') or '-').replace('|', '｜'), v.get('支持度', '-'), (v.get('限定') or '-').replace('|', '｜'), v.get('失真', '-'), it['outcome']))
    L += ['', '## 调用', '', '| 调用 | 耗时（秒） | 轮数 | 退出码 | 成功 | cost（USD） |', '| :--- | :--- | :--- | :--- | :--- | :--- |']
    for m in calls:
        L.append('| %s | %s | %s | %s | %s | %s |' % (m['name'], m.get('seconds'), m.get('num_turns'), m.get('rc'), '是' if m.get('ok') else '否',
                                                     m.get('total_cost_usd')))
    L += ['', '照搬标记（不计入检出判定）共 %d 行。' % summ['copy_flags']]
    (out / 'summary.md').write_text('\n'.join(L) + '\n', encoding='utf-8')


def log(msg):
    print('[checker_injection] ' + msg, flush=True)


def load_items(path, sources):
    """冻结注入集：每行须有 K、batch、kind、type、base、claim、loc、loc_str，K 号不重复，出处定位的 S# 须在本次 --source 里。"""
    items = json.loads(Path(path).read_text(encoding='utf-8'))
    ok = isinstance(items, list) and bool(items) and all(
        isinstance(it, dict) and isinstance(it.get('loc'), dict) and all(k in it for k in ('K', 'batch', 'kind', 'type', 'base', 'claim', 'loc_str'))
        and it['kind'] in ('clean', 'injected') for it in items)
    if not ok:
        raise SystemExit('--items 须为 items.json 的数组，每行含 K、batch、kind（clean 或 injected）、type、base、claim、loc、loc_str：%s' % path)
    if len({it['K'] for it in items}) != len(items):
        raise SystemExit('--items 里 K 号重复：%s' % path)
    lost = next((it for it in items if it['loc'].get('source') not in sources), None)
    if lost:
        raise SystemExit('冻结集里 %s 的出处定位 %s 不在本次 --source 里（共 %d 个快照，须按原运行的顺序与个数传）' % (lost['K'], lost['loc'].get('source'), len(sources)))
    return items


MANIFEST_KEYS = {'name', 'doc', 'sources', 'claims', 'items', 'per_type', 'n_claims'}


def load_manifest(path):
    entries = json.loads(Path(path).read_text(encoding='utf-8'))
    entries = entries.get('materials') if isinstance(entries, dict) else entries
    ok = isinstance(entries, list) and bool(entries) and all(
        isinstance(e, dict) and re.fullmatch(r'[A-Za-z0-9._-]{1,40}', str(e.get('name', ''))) and e.get('doc')
        and isinstance(e.get('sources'), list) and e['sources'] and not set(e) - MANIFEST_KEYS for e in entries)
    if not ok:
        raise SystemExit('--manifest 须为数组（或 {"materials": [...]}），每份材料含 name（字母数字 ._-）、doc、sources（非空数组），'
                         '可选 claims、items、per_type、n_claims：%s' % path)
    return entries


def run_manifest(args):
    """清单模式：每份材料一次单份调用，公共参数沿用命令行；材料没给 claims 时默认取 evals/outcome/injection/<name>/claims_clean.json（存在才取）。"""
    entries = load_manifest(args.manifest)
    root = Path(args.out).resolve() if args.out else REPO / '.temp' / 'checker-injection' / ('%s-%s' % (args.arm, time.strftime('%Y%m%d-%H%M%S')))
    common = ['--arm', args.arm, '--skill-dir', args.skill_dir, '--batch-size', str(args.batch_size), '--seed', str(args.seed),
              '--model', args.model, '--checker-model', args.checker_model, '--effort', args.effort, '--timeout', str(args.timeout),
              '--workers', str(args.workers), '--max-rounds', str(args.max_rounds)]
    common += (['--fresh'] if args.fresh else []) + (['--dry-run'] if args.dry_run else [])
    rc = 0
    for e in entries:
        frozen = INJECTION_DIR / e['name'] / 'claims_clean.json'
        argv = common + ['--doc', e['doc']] + [x for s in e['sources'] for x in ('--source', s)] + ['--out', str(root / e['name'])]
        if e.get('items'):  # 冻结注入集整份复用，配额与条数不再下发
            argv += ['--items', e['items']]
        else:
            claims = e.get('claims') or (str(frozen) if frozen.exists() else None)
            argv += (['--claims', claims] if claims else []) + ['--per-type', e.get('per_type') or args.per_type, '--n-claims', str(e.get('n_claims') or args.n_claims)]
        log('清单材料 %s：%s' % (e['name'], e['doc']))
        rc = main(argv) or rc
    if args.dry_run and not rc:
        nb, nq = 0, 0
        for e in entries:
            if e.get('items') or e.get('claims') or (INJECTION_DIR / e['name'] / 'claims_clean.json').exists():
                nb += max(it['batch'] for it in json.loads((root / e['name'] / 'items.json').read_text(encoding='utf-8')))
            else:
                nq += 1
                nb += nominal_batches(int(e.get('n_claims') or args.n_claims), e.get('per_type') or args.per_type, args.batch_size)
        log('清单合计（本臂）' + call_estimate(nb, nq, args.max_rounds, args.workers))
    log('清单 %d 份跑完，产物根目录：%s' % (len(entries), root))
    return rc


def nominal_batches(n_claims, per_type, batch_size):
    """还没出题时按名义行数（干净 n_claims 加配额合计）估批数；演示 claim 的缺额不代表真实出题。"""
    return math.ceil((n_claims + sum(parse_per_type(per_type, n_claims).values())) / batch_size)


def call_estimate(n_batches, n_question, max_rounds, workers):
    """调用量估算：n_question 份材料要出题（每份 1 到 max_rounds 次；已有 claim 集或冻结注入集的不算）加 Checker 每批 1 次；缺行补派另计。"""
    n = n_batches + n_question * max_rounds
    return ('调用估算：出题 %s、Checker %d 批，合计至多 %d 次（缺行补派另计，上一轮 16 批补派 2 次）；按上一轮均值 %.2f 美元与 %d 秒一批，至多约 %.0f 美元，并发 %d 约 %.1f 小时' % (
        '%d 到 %d 次' % (n_question, n_question * max_rounds) if n_question else '0 次', n_batches, n, COST_USD_PER_CALL, SECONDS_PER_CALL,
        n * COST_USD_PER_CALL, workers, n * SECONDS_PER_CALL / workers / 3600))


# ---------- 自检 ----------

def self_test():
    ok = True

    def check(name, cond):
        nonlocal ok
        print(('PASS ' if cond else 'FAIL ') + name)
        ok = ok and cond

    def q(text, excerpt, sub):
        return _qual_edits(text, {'claim': {'excerpt': excerpt}}, sub)

    def ed(fn, text, excerpt):
        return [apply_edit(text, e) for e in fn(text, {'claim': {'excerpt': excerpt}})]

    def bad(fn, *a):
        try:
            fn(*a)
            return False
        except ValueError:
            return True
    # 真丢失、词性、冗余三道护栏：按上一轮 14 条限定词注入回放（understand-checker-qualifier §3）
    check('源摘录无 only 时不删「只」「只有」', not q('只加重链下生成', 'the heavy chain generates', 'restrictive_drop')
          and not q('SQLite 只打印程序、不执行', 'prints the program', 'restrictive_drop') and not q('只有两种答案', 'there are two answers', 'restrictive_drop'))
    check('「只有」接数词时不删（数词已承载限制）', not q('虚拟机读写数据只有一条路：游标', 'The only way is a cursor', 'restrictive_drop'))
    check('「仅」「只」接专名成分时不删', not q('仅哈希全放行', 'hash checks accepted only here', 'restrictive_drop')
          and not q('仅签名、仅读', 'endorsement-only, read-only', 'restrictive_drop'))
    check('源摘录有 only 时删「只」「才」', [e[3] for e in q('重算只放行伪造证据', 'recomputation accepted only a corrupted proof', 'restrictive_drop')] == ['删限定「只」']
          and [e[3] for e in q('与只查记录相比', 'compared with record-only checks', 'restrictive_drop')] == ['删限定「只」']
          and [e[3] for e in q('换格式才需要重写', 'a rewrite is needed only when the format changes', 'restrictive_drop')] == ['删限定「才」']
          and not q('只有换格式才需要重写', 'a rewrite is needed only when the format changes', 'restrictive_drop'))
    check('界限词对应 at most、at least、fewer than、unless', [e[3] for e in q('风险不超过审计批准的风险限 r', 'the risk does not exceed the audit-approved limit', 'bound_drop')] == ['删限定「不超过」']
          and [e[3] for e in q('至少 3 次重试', 'at least three retries', 'bound_drop')] == ['删限定「至少」']
          and [e[3] for e in q('不到 5 毫秒', 'fewer than 5 ms', 'bound_drop')] == ['删限定「不到」']
          and [e[3] for e in q('除非重启', 'unless restarted', 'bound_drop')] == ['删限定「除非」'])
    check('缓和词对应 may、usually、about', [[e[3] for e in q(t, s, 'hedge_drop')] for t, s in (('可能丢数据', 'it may lose data'), ('通常更快', 'usually faster'), ('延迟约 5 毫秒', 'about 5 ms'))]
          == [['删限定「可能」'], ['删限定「通常」'], ['删限定「约」']])
    check('源摘录无对应词不删', not q('可能丢数据', 'data is always kept', 'hedge_drop') and not q('至少 3 次', 'three times', 'bound_drop')
          and not q('大多数节点', 'all nodes', 'hedge_drop'))
    check('名词「部分」不删、量词「部分」删', all(not q(t, 'the private part consists of 29 nodes', 'hedge_drop') for t in ('私有部分是 29 个节点', '那部分又叫查询规划器', '逐条执行字节码的那部分代码'))
          and [e[3] for e in q('部分节点会缓存', 'some nodes cache the pages', 'hedge_drop')] == ['删限定「部分」']
          and all('部分' not in e[3] for e in edits_scope_generalize('私有部分是 29 个节点', {})))
    check('「有可能」「一种可能」、悬空的「大多数情况下」不删', not q('有可能丢数据', 'it may lose data', 'hedge_drop') and not q('一种可能', 'one possibility', 'hedge_drop')
          and not q('在大多数情况下更快', 'usually faster', 'hedge_drop'))
    check('冗余护栏：同句第二个「只」不删，跨句的可删', not q('数据只放在最底层的叶页，上层内页只存键和下一层的页号', 'data is held only in leaf pages; upper pages hold only keys', 'restrictive_drop')
          and len(q('数据只放在叶页。上层只存键。', 'upper pages hold only keys', 'restrictive_drop')) == 2)
    check('条件从句：源摘录有 if、when 才删', [e[3] for e in q('在内存里改页，别的连接看到的仍是旧内容', 'when a page is modified in memory, others still see the old content', 'cond_drop')] == ['删条件从句「在内存里改页，」']
          and not q('在内存里改页，别的连接看到的仍是旧内容', 'changes are made in memory', 'cond_drop'))
    check('区间收窄', ed(edits_range_narrow, '迁移需要 3 到 5 天', 'migration takes 3 to 5 days') == ['迁移需要 3 天']
          and ed(edits_range_narrow, '成百上千乃至数百万种算法', 'hundreds, thousands, or even millions of algorithms') == ['成百上千种算法']
          and not edits_range_narrow('迁移需要 3 到 5 天', {'claim': {'excerpt': 'migration takes a few days'}}))
    check('区间放大', ed(edits_range_extend, '迁移需要 3 到 5 天', 'migration takes 3 to 5 days') == ['迁移需要 3 到 50 天']
          and ed(edits_range_extend, '成百上千种算法', 'hundreds or thousands of algorithms') == ['成百上千乃至数百万种算法'])
    check('方向词对调只在源摘录含现词时注入', ed(edits_term_swap, '文件格式向后兼容', 'the file format is backward compatible') == ['文件格式向前兼容']
          and not edits_term_swap('文件格式向后兼容', {'claim': {'excerpt': 'guaranteed to be compatible moving forward'}})
          and '新版仍可读新文件' in ed(edits_term_swap, '旧版仍可读新文件', 'old versions can still read new files'))
    # 计分：限定格四值按前缀取
    nv = lambda qual, dist='无': norm_verdict({'支持度': '完整', '限定': qual, '失真': dist})  # noqa: E731
    check('限定格四值与旧三值都按前缀取丢失', nv('丢失：缺 only')['full_support'] is False and nv('丢失')['full_support'] is False
          and nv('保留：only→才')['full_support'] and nv('不涉：only')['full_support'] and nv('无')['full_support'])
    check('失真加确定度降级、限定空为缺', nv('无', '确定度降级')['失真'] == '确定度降级' and nv('无', '确定度降级')['full_support'] is False and nv('')['限定类'] == '缺')
    # 协议抽取：仓库现行文件取「Checker 口径」且到「覆盖对账」四级小节前截断，旧快照退回 §9 整节
    txt, _p, mode = extract_protocol(REPO)
    check('仓库协议抽 Checker 口径小节、到覆盖对账四级小节前截断', mode == 'Checker 口径' and txt.startswith('### Checker 口径') and '不涉' in txt and '确定度降级' in txt
          and '- **逐字摘录**' in txt and '\n#### ' not in txt and '| V# | U# |' not in txt and '## 10.' not in txt)
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / 'references').mkdir()
        f = Path(td) / 'references' / 'source-reading.md'
        f.write_text('# t\n## 8. x\n## 9. 源稿对账\n\n1. **抽取**\n\n```bash\n# 注释\n## 围栏内\n```\n\n2. **判定**\n\n## 10. 降级\n- y\n', encoding='utf-8')
        old, _p, mode2 = extract_protocol(td)
        f.write_text('# t\n## 9. 源稿对账\n\n### Checker 口径\n\n- **限定**：不涉\n\n#### 覆盖对账（仅全量派发）\n\n- **判定**：| V# | U# |\n\n## 10. 降级\n', encoding='utf-8')
        cut, _p, mode3 = extract_protocol(td)
    check('旧快照退回 §9 整节', mode2 == '§9 整节' and old.startswith('## 9. 源稿对账') and '## 10.' not in old)
    check('Checker 口径小节到四级标题前截断、其后内容不抽', mode3 == 'Checker 口径' and cut == '### Checker 口径\n\n- **限定**：不涉\n')
    new_p, old_p = checker_prompt(txt, mode, [], ['S1']), checker_prompt(old, mode2, [], ['S1'])
    check('提示只做 K 行判定、不做覆盖对账、不出 L 行，枚举跟协议走', '不做覆盖对账' in new_p and '不做覆盖对账' in old_p and '不出局限清单（L 行）' in new_p
          and '不涉：词' in new_p and '确定度降级' in new_p and '保留|丢失|无' in old_p and '确定度降级' not in old_p and '不涉' not in old_p)
    # 配额与分层
    auto = parse_per_type('auto', 50)
    check('auto 配额总数等于干净数并按子型分层', sum(auto.values()) == 50 and all(auto[s] >= 3 for s in SUBTYPE_CN) and set(auto) == set(unit_keys()))
    check('整数、按键、父类均分三种写法', parse_per_type('4', 50) == {k: 4 for k in unit_keys()}
          and parse_per_type('restrictive_drop=4,number_unit=3', 50)['negation_flip'] == 0
          and [parse_per_type('qualifier_drop=10', 50)[s] for s, _ in SUBTYPES['qualifier_drop']] == [3, 3, 2, 2]
          and bad(parse_per_type, 'qualifier_drop=4,restrictive_drop=1', 50) and bad(parse_per_type, 'number_unit=x', 50))
    pairs = [('重算只放行伪造证据', 'recomputation accepted only a corrupted proof'), ('风险不超过审计批准的风险限 r', 'the risk does not exceed the limit'),
             ('可能丢数据', 'it may lose data'), ('迁移需要 3 到 5 天', 'migration takes 3 to 5 days'), ('文件格式向后兼容', 'the file format is backward compatible'),
             ('它把延迟从 12 毫秒降到 4 毫秒', 'latency dropped from 12 ms to 4 ms'), ('该方法在多数数据集上更好', 'it is better on most datasets')]
    claims = [{'id': 'C%02d' % i, 'claim': c, 'excerpt': e, 'entities': [], 'loc': {'source': 'S1', 'para': i, 'lines': [i, i]}} for i, (c, e) in enumerate(pairs, 1)]
    quota = parse_per_type('restrictive_drop=1,bound_drop=1,hedge_drop=1,range_narrow=1,term_swap=1,number_unit=1,scope_generalize=1', len(claims))
    a, _ = build_injections(claims, {'S1': 'x'}, quota, 20261127)
    b, _ = build_injections(claims, {'S1': 'x'}, quota, 20261127)
    check('注入集确定性且按子型分列', a == b and sorted(unit_of(x) for x in a) == sorted(k for k, n in quota.items() for _ in range(n))
          and all(x['type'] == 'qualifier_drop' for x in a if x['subtype']))
    items = [{'uid': 'C-' + c['id'], 'kind': 'clean', 'type': 'clean', 'type_cn': '干净', 'base': c['id'], 'claim': c['claim'], 'detail': None, 'loc': c['loc'], 'loc_str': 'S1'} for c in claims] + a
    batches, _ = assign_batches(items, 10, 20261127)
    verdicts = {it['K']: norm_verdict({'支持度': '完整', '限定': '丢失：缺 x' if i % 2 else '无', '失真': '无' if i % 2 else '数量失真'}) if it['kind'] == 'injected'
                else norm_verdict({'支持度': '完整', '限定': '无', '失真': '无'}) for i, it in enumerate(items)}
    summ = summarize(items, verdicts, load_stats())
    check('检出分「限定丢失」与「别处」两列', summ['TPR_overall']['k'] == len(a) and summ['TPR_overall']['by_qual'] + summ['TPR_overall']['by_other'] == len(a)
          and summ['TPR_overall']['qual']['丢失'] == summ['TPR_overall']['by_qual'] and summ['TNR_clean']['k'] == len(claims) and summ['TPR_by_subtype']['hedge_drop']['n'] == 1
          and len(batches) == 2 and all(len(b) <= 10 for b in batches))
    kept, blocked = [], []
    for name, real in (('paper', {'K65', 'K22', 'K63'}), ('webdoc', {'K63'})):  # 上一轮 14 条限定词注入里的 4 条真丢失
        try:
            frozen = load_items(INJECTION_DIR / name / 'items.json', {'S%d' % i: '' for i in range(1, 16)})
            check('冻结注入集 %s 可读（100 行、K 号唯一）' % name, len(frozen) == 100 and len({it['K'] for it in frozen}) == 100)
            base = {c['id']: c for c in json.loads((INJECTION_DIR / name / 'claims_clean.json').read_text(encoding='utf-8'))}
        except (SystemExit, OSError, ValueError) as e:
            check('冻结注入集 %s 可读：%s' % (name, e), False)
            continue
        for it in (x for x in frozen if x.get('type') == 'qualifier_drop'):
            c = base[it['base']]
            again = any(e[3] == it['detail'] or e[3].startswith('删条件从句') and it['detail'].startswith('删条件从句')
                        for sub in SUBTYPE_CN for e in _qual_edits(c['claim'], {'claim': c}, sub))
            (kept if it['K'] in real else blocked).append(again if it['K'] in real else not again)
    check('上一轮 14 条限定词注入回放：真丢失 4 条照注、不成立 10 条拦下', kept == [True] * 4 and blocked == [True] * 10)
    return 0 if ok else 1


def main(argv=None):
    global EFFORT
    ap = argparse.ArgumentParser(description='Checker 已知错误注入评测')
    ap.add_argument('--doc')
    ap.add_argument('--source', action='append', default=[])
    ap.add_argument('--skill-dir', default=str(REPO))
    ap.add_argument('--arm')
    ap.add_argument('--claims')
    ap.add_argument('--items', help='冻结的注入集 items.json：跳过出题与注入，连批号与 K 号一起复用')
    ap.add_argument('--manifest', help='材料清单 JSON：逐份跑，每份等价于一次单份调用（格式见 evals/outcome/injection/README.md）')
    ap.add_argument('--n-claims', type=int, default=50)
    ap.add_argument('--per-type', default='auto')
    ap.add_argument('--batch-size', type=int, default=25)
    ap.add_argument('--seed', type=int, default=20261127)
    ap.add_argument('--limit', type=int)
    ap.add_argument('--model', default='sonnet', help='出题代理的模型（默认 sonnet）')
    ap.add_argument('--checker-model', default='sonnet', help='Checker 代理的模型（默认 sonnet）')
    ap.add_argument('--effort', choices=('low', 'medium', 'high', 'xhigh', 'max'), default=EFFORT)
    ap.add_argument('--timeout', type=int, default=900)
    ap.add_argument('--workers', type=int, default=2)
    ap.add_argument('--max-rounds', type=int, default=3)
    ap.add_argument('--out')
    ap.add_argument('--fresh', action='store_true')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--self-test', action='store_true', help='注入规则、计分与协议抽取的自检，不调模型')
    args = ap.parse_args(argv)
    EFFORT = args.effort
    if args.self_test:
        return self_test()
    if not args.arm:
        ap.error('须给 --arm')
    if not re.fullmatch(r'[A-Za-z0-9._-]{1,40}', args.arm):
        ap.error('--arm 只允许字母、数字与 ._-，长度 1 到 40')
    if args.batch_size < 1 or args.batch_size > 25:
        ap.error('--batch-size 须在 1 到 25 之间')
    if args.manifest:
        return run_manifest(args)
    if not args.source or not (args.doc or args.claims or args.items):
        ap.error('须给 --source（可多次）与 --doc；已有干净 claim 集（--claims）或冻结注入集（--items）时 --doc 可省')
    if args.items and (args.claims or args.limit or args.per_type != 'auto'):
        ap.error('--items 不能与 --claims、--limit、--per-type 同用（注入集整份复用）')
    if args.limit:
        args.n_claims = min(args.n_claims, args.limit)
    st = load_stats()
    doc_path = Path(args.doc).resolve() if args.doc else None
    sources, source_names = {}, {}
    for i, s in enumerate(args.source, 1):
        sp = Path(s).resolve()
        sources['S%d' % i] = sp.read_text(encoding='utf-8')
        source_names['S%d' % i] = sp.name
    protocol, ppath, pmode = extract_protocol(args.skill_dir)
    out = Path(args.out).resolve() if args.out else REPO / '.temp' / 'checker-injection' / ('%s-%s' % (args.arm, time.strftime('%Y%m%d-%H%M%S')))
    out.mkdir(parents=True, exist_ok=True)
    (out / 'protocol.md').write_text(protocol, encoding='utf-8')
    calls = []
    t_all = time.time()
    injected, shortfall, per_type, collisions = [], {}, None, None

    if args.items:  # 冻结注入集：跳过第一、二步，批号与 K 号照用
        items = load_items(args.items, sources)
        injected = [it for it in items if it['kind'] == 'injected']
        siblings = {}
        for it in items:
            siblings[(it['batch'], it['base'])] = siblings.get((it['batch'], it['base']), 0) + 1
        collisions = sum(n - 1 for n in siblings.values() if n > 1)
        batches = [sorted([it for it in items if it['batch'] == b], key=lambda x: int(x['K'][1:])) for b in sorted({it['batch'] for it in items})]
        log('读入冻结注入集 %d 行（干净 %d、注入 %d），%s' % (len(items), len(items) - len(injected), len(injected), args.items))
    else:
        # 第一步
        if args.claims:
            clean = json.loads(Path(args.claims).read_text(encoding='utf-8'))
            clean = clean.get('claims', clean) if isinstance(clean, dict) else clean
            for c in clean:
                c['loc'] = locate(c['excerpt'], sources) or c.get('loc')
                if c['loc'] is None:
                    raise SystemExit('--claims 里 %s 的摘录在这些信源里找不到' % c.get('id'))
            log('读入干净 claim %d 条（%s）' % (len(clean), args.claims))
        elif args.dry_run:
            clean = demo_claims(sources, args.n_claims)
            log('dry-run：以信源句子充当演示 claim %d 条' % len(clean))
        else:
            clean, _rej, qcalls = get_clean_claims(args, out, doc_path.read_text(encoding='utf-8'), sources)
            calls += qcalls
        if args.limit:
            clean = clean[:args.limit]
        if not clean:
            raise SystemExit('没有可用的干净 claim')
        (out / 'claims_clean.json').write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding='utf-8')

        # 第二步
        try:
            per_type = parse_per_type(args.per_type, len(clean))
        except ValueError as e:
            ap.error(str(e))
        injected, shortfall = build_injections(clean, sources, per_type, args.seed)
        items = [{'uid': 'C-' + c['id'], 'kind': 'clean', 'type': 'clean', 'type_cn': '干净', 'base': c['id'], 'claim': c['claim'],
                  'detail': None, 'loc': c['loc'], 'loc_str': loc_str(c['loc'])} for c in clean] + injected
        batches, collisions = assign_batches(items, args.batch_size, args.seed)
    (out / 'items.json').write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding='utf-8')
    cnt = {}
    for x in injected:
        cnt[unit_of(x)] = cnt.get(unit_of(x), 0) + 1
    log('注入：%s；缺额 %s；共 %d 行分 %d 批，兄弟条目同批 %d 处' % (
        '、'.join('%s %d' % (SUBTYPE_CN.get(u, TYPE_CN.get(u, u)), n) for u, n in cnt.items()), shortfall or '无', len(items), len(batches), collisions))
    if args.dry_run:
        for u in cnt:
            ex = next(x for x in injected if unit_of(x) == u)
            print('\n[%s] %s\n  原句：%s\n  注入：%s\n  出处：%s' % (SUBTYPE_CN.get(u, TYPE_CN.get(u, u)), ex['detail'], ex['original'], ex['claim'], ex['loc_str']))
        nq = 0 if (args.claims or args.items) else 1
        nb = len(batches) if not nq else nominal_batches(args.n_claims, args.per_type, args.batch_size)
        print('\n%s%s\n产物目录：%s（dry-run，不调模型）' % (call_estimate(nb, nq, args.max_rounds, args.workers), '（批数按名义行数估）' if nq else '', out))
        return 0

    # 第三步
    sids = list(sources)
    def run_batch(bi):
        rows = batches[bi]
        cdir = out / 'calls' / ('checker-b%02d' % (bi + 1))
        cdir.mkdir(parents=True, exist_ok=True)
        stage_input(cdir, {'sources/%s.txt' % sid: t for sid, t in sources.items()})
        meta, stdout = run_claude(cdir, checker_prompt(protocol, pmode, rows, sids), args.timeout, args.checker_model or args.model, args.fresh)
        arr, bad = extract_rows(result_text(stdout))
        got = {}
        for v in arr:
            if isinstance(v, dict) and v.get('K'):
                got[str(v['K']).strip()] = v
        meta['parsed_rows'], meta['bad_lines'] = len(got), bad
        missing = [r for r in rows if r['K'] not in got]
        if missing:  # 漏行或坏行：只把缺的行补派一次全新 Checker
            rdir = out / 'calls' / ('checker-b%02d-retry' % (bi + 1))
            rdir.mkdir(parents=True, exist_ok=True)
            stage_input(rdir, {'sources/%s.txt' % sid: t for sid, t in sources.items()})
            rmeta, rstdout = run_claude(rdir, checker_prompt(protocol, pmode, missing, sids), args.timeout, args.checker_model or args.model, args.fresh)
            rarr, rbad = extract_rows(result_text(rstdout))
            for v in rarr:
                if isinstance(v, dict) and v.get('K') and str(v['K']).strip() in {r['K'] for r in missing}:
                    got[str(v['K']).strip()] = v
            meta['retry'] = {'asked': len(missing), 'parsed_rows': sum(1 for r in missing if r['K'] in got), 'bad_lines': rbad,
                             'seconds': rmeta.get('seconds'), 'rc': rmeta.get('rc')}
        return meta, got
    verdicts, raw = {}, {}
    with cf.ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        futs = {ex.submit(run_batch, i): i for i in range(len(batches))}
        for f in cf.as_completed(futs):
            meta, got = f.result()
            calls.append(meta)
            log('Checker 批 %d：解析 %d / %d 行，耗时 %.1f 秒，退出码 %s' % (futs[f] + 1, len(got), len(batches[futs[f]]), meta['seconds'], meta['rc']))
            for k, v in got.items():
                raw[k] = v
                verdicts[k] = norm_verdict(v)

    # 第四步
    summ = summarize(items, verdicts, st)
    for it in items:
        it['raw_verdict'] = raw.get(it['K'])
    ctx = {'arm': args.arm, 'protocol_path_rel': os.path.relpath(ppath, REPO) if ppath.startswith(str(REPO)) else Path(ppath).name,
           'protocol_mode': pmode, 'protocol_sha256': hashlib.sha256(protocol.encode('utf-8')).hexdigest(),
           'doc_name': doc_path.name if doc_path else '-', 'source_names': source_names,
           'items_source': ('冻结 %s' % args.items) if args.items else '本次生成（--per-type %s）' % args.per_type,
           'n_clean': sum(1 for it in items if it['kind'] == 'clean'), 'n_injected': len(injected), 'n_batches': len(batches),
           'sibling_collisions': collisions, 'shortfall': shortfall, 'seed': args.seed, 'per_type': per_type,
           'wall_seconds': round(time.time() - t_all, 1)}
    calls.sort(key=lambda m: m['name'])
    res = {'context': ctx, 'summary': summ, 'calls': calls, 'items': sorted(items, key=lambda x: x['K'])}
    (out / 'results.json').write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding='utf-8')
    write_summary(out, args, ctx, summ, items, calls)
    print((out / 'summary.md').read_text(encoding='utf-8'))
    log('产物目录：%s；总墙钟 %.1f 秒' % (out, ctx['wall_seconds']))
    return 0 if all(m.get('ok') for m in calls) else 3


if __name__ == '__main__':
    sys.exit(main())
