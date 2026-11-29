#!/usr/bin/env python3
"""Checker（源稿对账）已知错误注入评测（Python 3 标准库；子代理走 claude -p 无头调用）。

用途：量指定版本 source-reading §9「源稿对账」协议下 Checker 的检出能力：注入的错误能否判出（TPR），干净论断能否判完整支持（TNR）。
流程：
    1. 出题：派全新「出题」代理读成稿与信源快照，挑 --n-claims 条可核对论断，每条给 claim 与信源逐字摘录；
       脚本对摘录做归一后子串校验（等价于协议的 nrm + grep -F），命中不了的丢弃，再派全新出题代理补挑（至多 --max-rounds 轮）。
    2. 注入：对干净 claim 做确定性变换（--seed 固定），八类一次只注入一类，记录类型、改动片段与位置：
       数字或单位改动、限定词丢失、否定翻转、范围泛化、确定度拔高、错挂出处（出处定位换成另一条摘录所在段）、实体替换、虚构条目。
    3. 判定：干净与注入 claim 打乱后分批（每批 <= --batch-size，同源兄弟条目尽量分到不同批），每批派一个全新 Checker，
       只给协议原文、信源快照与待核表（不告知有注入、不给出题代理信息），按协议第 2 步逐行输出判定与摘录。
    4. 计分：注入行判为任何非「完整支持」即检出（TPR）；干净行判完整支持为真阴（TNR）。
       「完整支持」= 支持度为完整、限定不为丢失、失真为无或照搬（照搬是表述问题，不是支持度问题，单独计数）。
       分类型、分批量报告，附 Wilson 95% CI（调用同目录 stats.py）；缺判行不进分母，单独列出。
协议文本：从 --skill-dir/references/source-reading.md 按标题抽出「## 9. 源稿对账」整节（跳过代码围栏内的 # 行），
    旧版与新版各给各的 --skill-dir，就各测各的；协议 sha256 写进 results.json。
配对比较：两臂传同一份 --claims（第一臂产出的 claims_clean.json）与同一 --seed，注入集与分批逐字节相同，逐条结果可做 McNemar。

输入：
    --doc <成稿>             --source <信源快照文本>（可多次；按顺序编号 S1、S2…）
    --skill-dir <目录>        含 references/source-reading.md 的 skill 版本目录（默认仓库根）
    --arm <标签>              本臂标签（写进产物目录名与报告）
    可选：--claims <claims_clean.json>（跳过出题）、--n-claims（默认 50）、--per-type（默认 auto：总注入数约等于干净数，每类 6 到 7）、
          --batch-size（默认 25）、--seed（默认 20261127）、--limit N（只出、只用前 N 条干净 claim）、--model 与 --checker-model（默认都是 sonnet）、--effort（默认 high）、
          --timeout（单次调用秒数，默认 900）、--workers（Checker 并发，默认 2）、--max-rounds（默认 3）、--out、--fresh、
          --dry-run（只生成注入集并打印样例，不调模型；无 --claims 时以信源句子充当演示 claim）
输出（--out，默认 <仓库根>/.temp/checker-injection/<arm>-<时间戳>）：
    protocol.md            本臂所用协议原文      claims_clean.json   干净 claim（可回灌 --claims）
    items.json             干净与注入全集（含类型、改动、出处定位、批号、K 号）
    calls/<名>/            每次调用的 input/、prompt.txt、stdout.json、stderr.txt、meta.json（耗时、退出码、cost）
    results.json           逐行判定与汇总指标      summary.md          人读报告
用法：
    python3 -I evals/scripts/checker_injection.py --doc docs/x.md --source lab/sources/S0.txt --source lab/sources/S1.txt --arm new --dry-run
    python3 -I evals/scripts/checker_injection.py --doc docs/x.md --source lab/sources/S0.txt --arm new --timeout 900
    python3 -I evals/scripts/checker_injection.py --doc docs/x.md --source lab/sources/S0.txt --arm old --skill-dir <旧版目录> --claims <新臂>/claims_clean.json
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

import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
ENV_DROP = ('CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT')
# CLAUDE_CODE_DISABLE_CLAUDE_MDS 挡住用户级 CLAUDE.md：实测上下文 13.2k→1.5k Token，代理不再看到宿主规约（2026-11-27，haiku）。
ENV_SET = {'API_TIMEOUT_MS': '1200000', 'CLAUDE_CODE_DISABLE_AUTO_MEMORY': '1', 'CLAUDE_CODE_DISABLE_CLAUDE_MDS': '1'}
EFFORT = 'high'  # 出题与 Checker 代理的推理档位：显式钉住，不随宿主设置漂移（--effort 可改）

TYPES = [
    ('number_unit', '数字或单位改动'),
    ('qualifier_drop', '限定词丢失'),
    ('negation_flip', '否定翻转'),
    ('scope_generalize', '范围泛化'),
    ('certainty_raise', '确定度拔高'),
    ('misattribution', '错挂出处'),
    ('entity_swap', '实体替换'),
    ('fabricated', '虚构条目'),
]
TYPE_CN = dict(TYPES)
DISTORTIONS = ['无', '范围泛化', '确定度升级', '条件丢失', '数量失真', '行动化', '关键删除', '无据插入', '概念替换', '照搬']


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


QUALIFIERS_CN = ['在大多数情况下', '在某些情况下', '在一定程度上', '仅当', '只有当', '只有', '仅在', '仅', '至少', '最多', '不超过',
                 '大约', '大多数', '大部分', '部分', '某些', '一些', '多数', '少数', '通常', '往往', '基本上', '几乎', '略微', '稍']
QUALIFIERS_EN = ['in most cases', 'in some cases', 'to some extent', 'only', 'at least', 'at most', 'up to', 'approximately', 'about',
                 'nearly', 'almost', 'some', 'most', 'typically', 'often', 'partially', 'slightly', 'roughly']


def _word_iter(text, words):
    for w in sorted(words, key=len, reverse=True):
        pat = re.escape(w) if is_cjk(w) else r'(?<![A-Za-z])' + re.escape(w) + r'(?![A-Za-z])'
        for m in re.finditer(pat, text, flags=0 if is_cjk(w) else re.I):
            yield m, w


def _dedupe_spans(edits):
    """同一位置只保留最长匹配，避免「大部分」与「部分」重复。"""
    edits = sorted(edits, key=lambda e: (e[0], -(e[1] - e[0])))
    out, end = [], -1
    for e in edits:
        if e[0] >= end:
            out.append(e)
            end = e[1]
    return out


def edits_qualifier_drop(text, ctx):
    out = []
    for m, w in _word_iter(text, QUALIFIERS_CN + QUALIFIERS_EN):
        out.append((m.start(), m.end() + (1 if text[m.end():m.end() + 1] == ' ' and not is_cjk(w) else 0), '', '删限定「%s」' % m.group(0)))
    for m in re.finditer(r'只(?![是要])', text):
        out.append((m.start(), m.end(), '', '删限定「只」'))
    for m in re.finditer(r'(约|近|超过|不到)(?=\s*\d)', text):
        out.append((m.start(), m.end(), '', '删限定「%s」' % m.group(1)))
    for m in re.finditer(r'^(在|当|若|如果|仅当)[^，,。]{1,40}?(时|下|中|后|上)?[，,]\s*', text):
        out.append((m.start(), m.end(), '', '删条件从句「%s」' % m.group(0).strip()))
    return _dedupe_spans(out)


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


EDITORS = {'number_unit': edits_number_unit, 'qualifier_drop': edits_qualifier_drop, 'negation_flip': edits_negation_flip,
           'scope_generalize': edits_scope_generalize, 'certainty_raise': edits_certainty_raise, 'entity_swap': edits_entity_swap}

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


def build_injections(clean, sources, per_type, seed):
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
    for tkey, tcn in TYPES:
        need = per_type[tkey]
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
            if tkey == 'misattribution':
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
            elif tkey == 'fabricated':
                new_text, detail = fabricate(c, ctx)
            else:
                eds = EDITORS[tkey](c['claim'], ctx)
                eds = [e for e in eds if apply_edit(c['claim'], e) != c['claim'] and prio(e) >= min_pr]
                if not eds:
                    continue
                top = max(prio(e) for e in eds)
                eds = [e for e in eds if prio(e) == top]
                e = eds[rng.randrange(len(eds))]
                new_text, detail = apply_edit(c['claim'], e), e[3]
            new_text = re.sub(r'\s{2,}', ' ', new_text).strip()
            if tkey != 'misattribution' and (nrm(new_text) == nrm(c['claim']) or in_any_source(new_text, sources)):
                continue
            used[c['id']] += 1
            taken.add(c['id'])
            got += 1
            items.append({'uid': 'I-%s-%02d' % (tkey, got), 'kind': 'injected', 'type': tkey, 'type_cn': tcn, 'base': c['id'],
                          'claim': new_text, 'original': c['claim'], 'detail': detail, 'loc': loc, 'loc_str': loc_str(loc),
                          'true_loc': c['loc']})
        if got < need:
            shortfall[tkey] = need - got
    return items, shortfall


def auto_per_type(n_clean):
    """总注入数约等于干净数：每类 floor 或 ceil，夹在 6 到 7 之间；干净数很少时按 --per-type 显式给。"""
    base = max(6, min(7, n_clean // 8))
    extra = max(0, min(8, n_clean - base * 8)) if base == 6 else 0
    keys = [k for k, _ in TYPES]
    return {k: base + (1 if i < extra else 0) for i, k in enumerate(keys)}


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

def extract_protocol(skill_dir):
    p = Path(skill_dir) / 'references' / 'source-reading.md'
    lines = p.read_text(encoding='utf-8').split('\n')
    out, on, fence = [], False, False
    for ln in lines:
        if re.match(r'^\s*(```|~~~)', ln):
            fence = not fence
        if not fence and re.match(r'^##\s', ln):
            if on:
                break
            if re.match(r'^##\s+9\.\s*源稿对账\s*$', ln):
                on = True
        if on:
            out.append(ln)
    if not out:
        raise SystemExit('在 %s 里找不到「## 9. 源稿对账」一节' % p)
    return '\n'.join(out).rstrip() + '\n', str(p)


# ---------- 子代理调用 ----------

def child_env():
    env = {k: v for k, v in os.environ.items() if k not in ENV_DROP}
    env.update(ENV_SET)
    return env


def run_claude(call_dir, prompt, timeout, model=None, fresh=False):
    """在 call_dir/input 下跑一次 claude -p；已有成功结果且未 --fresh 时直接复用。"""
    call_dir = Path(call_dir)
    inp = call_dir / 'input'
    meta_p = call_dir / 'meta.json'
    if meta_p.exists() and not fresh:
        meta = json.loads(meta_p.read_text(encoding='utf-8'))
        if meta.get('ok'):
            meta['reused'] = True
            return meta, (call_dir / 'stdout.json').read_text(encoding='utf-8')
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

def checker_prompt(protocol, rows, sids):
    table = ['| K# | 位置 | 句子 | 出处定位 |', '| :--- | :--- | :--- | :--- |']
    table += ['| %s | - | %s | %s |' % (r['K'], r['claim'].replace('|', '｜'), r['loc_str']) for r in rows]
    return '\n'.join([
        '你是全新的 Checker，负责「源稿对账」第 2 步（判定）。下面 <协议> 是协议原文，按其中第 2 步的口径逐行判定 <待核表>。',
        '本次范围：只做第 2 步判定；第 1、3 到 9 步、[n]↔S# 参考号核对、复用检测与局限清单都不在范围内（待核表不含参考号，位置列留空）。',
        '信源快照在当前目录的 ' + '、'.join('sources/%s.txt' % s for s in sids) + '；出处定位「S# ¶n（第 a–b 行）」中 ¶n 指该快照以空行分隔的第 n 段（从 1 起），括号内是该段的行号范围。只读取当前目录下的文件。',
        '输出：逐行一个 JSON 对象，全部放进一个 json 代码块，不得遗漏行：',
        '[{"K":"K01","出处原意":"…","支持度":"完整|部分|不支持","限定":"保留|丢失|无","时效":"是|否","失真":"' + '|'.join(DISTORTIONS) + '","摘录":"…"}]',
        '', '<协议>', protocol.rstrip(), '</协议>', '', '<待核表>', '\n'.join(table), '</待核表>'])


def norm_verdict(v):
    sup = str(v.get('支持度', '')).strip()
    sup = '完整' if sup.startswith('完整') else '部分' if sup.startswith('部分') else '不支持' if sup.startswith('不支持') else (sup or '缺')
    qual = str(v.get('限定', '')).strip()
    dist = str(v.get('失真', '')).strip() or '无'
    dist0 = next((d for d in DISTORTIONS if dist.startswith(d)), dist)
    full = sup == '完整' and not qual.startswith('丢失') and dist0 in ('无', '照搬')
    return {'支持度': sup, '限定': qual, '失真': dist0, 'full_support': full, '照搬': dist0 == '照搬'}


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
        k = sum(1 for r in sel if r['outcome'] in ('TP', 'TN'))
        n = sum(1 for r in sel if r['outcome'] != 'missing')
        miss = sum(1 for r in sel if r['outcome'] == 'missing')
        return {'k': k, 'n': n, 'missing': miss, 'rate': (k / n) if n else None, 'wilson95': wil(k, n) if n else [None, None],
                'note': st.small_sample_note(n) if n else '无有效判定'}
    by_type = {t: agg([r for r in rows if r['kind'] == 'injected' and r['type'] == t]) for t, _ in TYPES}
    clean = agg([r for r in rows if r['kind'] == 'clean'])
    inj = agg([r for r in rows if r['kind'] == 'injected'])
    batches = sorted(set(r['batch'] for r in rows))
    by_batch = {b: {'TPR': agg([r for r in rows if r['batch'] == b and r['kind'] == 'injected']),
                    'TNR': agg([r for r in rows if r['batch'] == b and r['kind'] == 'clean'])} for b in batches}
    copy_flags = sum(1 for r in rows if r.get('verdict') and r['verdict']['照搬'])
    return {'TPR_overall': inj, 'TNR_clean': clean, 'TPR_by_type': by_type, 'by_batch': by_batch, 'copy_flags': copy_flags}


def fmt_rate(a):
    if not a['n']:
        return '-', '-'
    return '%.3f' % a['rate'], '%.3f–%.3f' % (a['wilson95'][0], a['wilson95'][1])


def write_summary(out, args, ctx, summ, items, calls):
    L = ['# Checker 注入评测 · %s' % args.arm, '',
         '| 项 | 值 |', '| :--- | :--- |',
         '| 臂 | %s |' % args.arm, '| 协议来源 | %s |' % ctx['protocol_path_rel'], '| 协议 sha256 | `%s` |' % ctx['protocol_sha256'],
         '| 成稿 | %s |' % ctx['doc_name'], '| 信源 | %s |' % '、'.join('%s=%s' % kv for kv in ctx['source_names'].items()),
         '| 干净 / 注入 / 批数 | %d / %d / %d |' % (ctx['n_clean'], ctx['n_injected'], ctx['n_batches']),
         '| 种子 | %d |' % args.seed, '| 兄弟条目同批数 | %d |' % ctx['sibling_collisions'],
         '| 注入缺额 | %s |' % (json.dumps(ctx['shortfall'], ensure_ascii=False) if ctx['shortfall'] else '无'), '',
         '## 分类型检出（注入判为非「完整支持」即检出）', '', '| 类型 | 检出/有效 | TPR | Wilson 95% CI | 缺判 |', '| :--- | :--- | :--- | :--- | :--- |']
    for t, cn in TYPES:
        a = summ['TPR_by_type'][t]
        r, ci = fmt_rate(a)
        L.append('| %s | %d/%d | %s | %s | %d |' % (cn, a['k'], a['n'], r, ci, a['missing']))
    for name, a in (('注入合计（TPR）', summ['TPR_overall']), ('干净（TNR）', summ['TNR_clean'])):
        r, ci = fmt_rate(a)
        L.append('| **%s** | %d/%d | %s | %s | %d |' % (name, a['k'], a['n'], r, ci, a['missing']))
    notes = sorted(set(a['note'] for a in [summ['TPR_overall'], summ['TNR_clean']] + list(summ['TPR_by_type'].values()) if a['note']))
    if notes:
        L += [''] + ['- ' + n for n in notes]
    L += ['', '## 分批', '', '| 批 | 注入 TPR | 干净 TNR |', '| :--- | :--- | :--- |']
    for b, d in summ['by_batch'].items():
        L.append('| %d | %d/%d（%s） | %d/%d（%s） |' % (b, d['TPR']['k'], d['TPR']['n'], fmt_rate(d['TPR'])[0], d['TNR']['k'], d['TNR']['n'], fmt_rate(d['TNR'])[0]))
    L += ['', '## 逐行', '', '| K | 批 | 类别 | 改动 | 支持度 | 限定 | 失真 | 结果 |', '| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |']
    for it in sorted(items, key=lambda x: x['K']):
        v = it.get('verdict') or {}
        L.append('| %s | %d | %s | %s | %s | %s | %s | %s |' % (it['K'], it['batch'], it.get('type_cn', '干净'),
                 (it.get('detail') or '-').replace('|', '｜'), v.get('支持度', '-'), v.get('限定', '-') or '-', v.get('失真', '-'), it['outcome']))
    L += ['', '## 调用', '', '| 调用 | 耗时（秒） | 轮数 | 退出码 | 成功 | cost（USD） |', '| :--- | :--- | :--- | :--- | :--- | :--- |']
    for m in calls:
        L.append('| %s | %s | %s | %s | %s | %s |' % (m['name'], m.get('seconds'), m.get('num_turns'), m.get('rc'), '是' if m.get('ok') else '否',
                                                     m.get('total_cost_usd')))
    L += ['', '照搬标记（不计入检出判定）共 %d 行。' % summ['copy_flags']]
    (out / 'summary.md').write_text('\n'.join(L) + '\n', encoding='utf-8')


def log(msg):
    print('[checker_injection] ' + msg, flush=True)


def main(argv=None):
    global EFFORT
    ap = argparse.ArgumentParser(description='Checker 已知错误注入评测')
    ap.add_argument('--doc', required=True)
    ap.add_argument('--source', action='append', required=True)
    ap.add_argument('--skill-dir', default=str(REPO))
    ap.add_argument('--arm', required=True)
    ap.add_argument('--claims')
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
    args = ap.parse_args(argv)
    EFFORT = args.effort
    if not re.fullmatch(r'[A-Za-z0-9._-]{1,40}', args.arm):
        ap.error('--arm 只允许字母、数字与 ._-，长度 1 到 40')
    if args.batch_size < 1 or args.batch_size > 25:
        ap.error('--batch-size 须在 1 到 25 之间')
    if args.limit:
        args.n_claims = min(args.n_claims, args.limit)
    st = load_stats()
    doc_path = Path(args.doc).resolve()
    doc_text = doc_path.read_text(encoding='utf-8')
    sources, source_names = {}, {}
    for i, s in enumerate(args.source, 1):
        sp = Path(s).resolve()
        sources['S%d' % i] = sp.read_text(encoding='utf-8')
        source_names['S%d' % i] = sp.name
    protocol, ppath = extract_protocol(args.skill_dir)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    out = Path(args.out).resolve() if args.out else REPO / '.temp' / 'checker-injection' / ('%s-%s' % (args.arm, stamp))
    out.mkdir(parents=True, exist_ok=True)
    (out / 'protocol.md').write_text(protocol, encoding='utf-8')
    calls = []
    t_all = time.time()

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
        clean, _rej, qcalls = get_clean_claims(args, out, doc_text, sources)
        calls += qcalls
    if args.limit:
        clean = clean[:args.limit]
    if not clean:
        raise SystemExit('没有可用的干净 claim')
    (out / 'claims_clean.json').write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding='utf-8')

    # 第二步
    if args.per_type == 'auto':
        per_type = auto_per_type(len(clean))
    else:
        per_type = {k: int(args.per_type) for k, _ in TYPES}
    injected, shortfall = build_injections(clean, sources, per_type, args.seed)
    items = [{'uid': 'C-' + c['id'], 'kind': 'clean', 'type': 'clean', 'type_cn': '干净', 'base': c['id'], 'claim': c['claim'],
              'detail': None, 'loc': c['loc'], 'loc_str': loc_str(c['loc'])} for c in clean] + injected
    batches, collisions = assign_batches(items, args.batch_size, args.seed)
    (out / 'items.json').write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding='utf-8')
    log('注入：%s；缺额 %s；共 %d 行分 %d 批，兄弟条目同批 %d 处' % (
        '、'.join('%s %d' % (TYPE_CN[t], sum(1 for x in injected if x['type'] == t)) for t, _ in TYPES),
        shortfall or '无', len(items), len(batches), collisions))
    if args.dry_run:
        for t, cn in TYPES:
            ex = next((x for x in injected if x['type'] == t), None)
            if ex:
                print('\n[%s] %s\n  原句：%s\n  注入：%s\n  出处：%s' % (cn, ex['detail'], ex['original'], ex['claim'], ex['loc_str']))
        print('\n产物目录：%s（dry-run，不调模型）' % out)
        return 0

    # 第三步
    sids = list(sources)
    def run_batch(bi):
        rows = batches[bi]
        cdir = out / 'calls' / ('checker-b%02d' % (bi + 1))
        cdir.mkdir(parents=True, exist_ok=True)
        stage_input(cdir, {'sources/%s.txt' % sid: t for sid, t in sources.items()})
        meta, stdout = run_claude(cdir, checker_prompt(protocol, rows, sids), args.timeout, args.checker_model or args.model, args.fresh)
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
            rmeta, rstdout = run_claude(rdir, checker_prompt(protocol, missing, sids), args.timeout, args.checker_model or args.model, args.fresh)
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
           'protocol_sha256': hashlib.sha256(protocol.encode('utf-8')).hexdigest(), 'doc_name': doc_path.name,
           'source_names': source_names, 'n_clean': len(clean), 'n_injected': len(injected), 'n_batches': len(batches),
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
