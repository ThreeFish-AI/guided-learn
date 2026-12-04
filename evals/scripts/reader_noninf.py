#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""reader_noninf.py：读者口径的配对差与非劣判定（第四轮预注册的 R′ 与 R；只读探针结果；Python 3 标准库）。

用途
    把一份新成稿对基线成稿的读者探针结果按「材料 × 读者 × 题」配对，报题级 pass¹ 的配对差均值与 bootstrap 区间。
      R′（必过的读者保护门）：新成稿对同材料的 r3 成稿，题级簇重抽的区间下界不低于 −0.10 才算过。
      R（主报告项，不当闸门）：新成稿对无 Skill，每份基线成稿各算一套，另报各基线按题取平均的一套；每套同报全部敏感性。
口径
    pass¹：每题每个读者各次作答的通过率。只读 results.json 每条记录的 passed（含量具自己的重判规则），passed 为 null 的作答不计，不读首份判分。
    配对：对每个「材料 × 读者 × 题」算新成稿与对手的题级通过率之差，两侧都有该题作答才成对。按题平均的那一套，对手取各基线通过率的平均。
    推断单位：主分析是题级簇（材料 × 题，两个读者同簇）。敏感性同报逐题重抽（每个配对一个重抽单位）、按格两段重抽（先整格重抽，再在抽到的格里对配对重抽）、
      按整篇文档重抽（只有材料数那么几个簇，只作参考）、分读者、去 R1、去剔除、去论文二、只留去剔除后不少于 30 次作答的格。
    bootstrap：标准库 random.Random，B 次（默认 10,000）、种子（默认 20261204），每次重抽都从同一个种子新开；取下标用 randrange，算法同第四轮规划所引的复算附录；
      区间取升序后第 B/40 与第 int(0.975·B) 个。配对的排列顺序（材料、题号、读者）决定随机数落到哪个配对上，不随意改。
    分析集：全题库全部格、逐对等权。去剔除后不足 30 次作答的格不判逐格结论，照常进合并数。
    估计对象：材料固定、两份成稿各自固定，推断只对题库的抽题变异，不对材料推广。
    判定词（写死，按顺序取第一条成立）：区间下界不低于 −0.10 记「不低于」；区间上界低于 0 记「落后」；其余记「分不出高下」。
      「界值 −0.10」只看下界是否不低于 −0.10，记「过」或「不过」；只有 R′ 这一套把它当门，其余各套只作描述。判定用未舍入的下界。
    要点级是副终点，只报数：读首份判分原文的首个 JSON 对象，只计序号在要点范围内、pass 取 0 或 1 的要点；另报去掉题库冻结记录里预注册的两条要点后的数。
    字数比逐材料登记，超过 1.2 的单列，每千字通过数不报。
哨兵（只记录，不进门）
    任一格 pass¹ 比对手低 0.20 以上，或听知题通过次数比对手少 5 次以上：记「清理删掉了读者用得到的内容」。
    含 R1 过而去 R1 不过：记「非劣靠练过的复述题撑着」。分读者或去剔除的题级簇区间下界低于 −0.10：记「结论对读者或分析集敏感」。
    三条都对着 R′ 说：前两条只在 R′ 上算（新臂与基线是同一臂时记「不适用」）；第三条各套都列出低于 −0.10 的行，只在 R′ 上记触发。
输入
    <数据目录>/open-<材料>-<臂>-<读者>/results.json                  读者探针结果（reader_probe.py 的产物）
    <数据目录>/exclusions.json                                      剔除清单：键为 <材料>-<读者>，值为剔除题号的列表
    <数据目录>/open-<材料>-<臂>-<读者>/runs/<job_id>.grader.json     要点级用：首份判分原文的 result 字段
    <仓库根>/evals/outcome/test-banks/<题库>.json                     各题要点数（材料到题库的对应见 BANKS）；没有就用记录里的要点数
    <数据目录>/../e2e/runs/*/done.json                               字数比的成稿字数（按 results.json 记的成稿 sha256 对回运行目录）；对不上就直接数成稿文件
参数
    --new ARM                    新成稿的臂名（目录名里的 <臂>）
    --baseline A,B               基线臂名，逗号分隔；每份一套，另加各基线按题平均的一套（--no-average 可关）
    --gate-arm ARM               R′ 门的基线臂（默认 r3）；基线里有它才出 R′，新臂与它相同则不出
    --data-dir DIR               探针结果目录（默认 <仓库根>/.temp/skill-evolution/reader）
    --materials M,M              材料（默认 paper,webdoc,blog,paper2）
    --dir-map ARM[:READER]=DIR   某一臂（或某一臂的某个读者）改读 DIR 目录，可多次给；用于同批重测的漂移对照
    --seed N / --B N             bootstrap 种子与次数（默认 20261204 与 10,000；B 不少于 100）
    --repo DIR                   仓库根（默认由本文件位置推出）
    --json                       只输出机读结果（JSON），不输出人读的表
    --no-replication             不做 r3 复现核对
    --self-test                  自检：合成数据核对核心函数，数据目录在时另做 r3 复现核对
输出
    人读的表：结论一句、读入的格、每套的主分析、逐材料、要点级差、重采样单位与分析集的敏感性、哨兵，以及 R1 单列、字数比、要点级；
      新臂是 r3、材料是默认四份时另出 r3 复现核对（期望值取第四轮规划第 1 节与第 3.2 节的分叉表；「一致」指三位小数上相同，「容差内」指差不超过 ±0.005）。
    --json：同一份内容的 JSON（config、gate_passed、conclusion、cells、sets、pooled、r1、word_ratio、points、replication；
      cells 里逐臂带所读 results.json 的 sha256，供预注册登记）。
用法
    python3 -I evals/scripts/reader_noninf.py --new r3 --baseline noskill,noskill2 --seed 20261204 --B 10000
    python3 -I evals/scripts/reader_noninf.py --new r4 --baseline r3,noskill,noskill2 --seed 20261204 --B 10000
    python3 -I evals/scripts/reader_noninf.py --self-test
退出码
    0 算完；1 参数或输入错误（没有读到任何配对、同一格各臂的题库 sha256 不一致等）；2 命令行参数错误；3 r3 复现核对有对不上的数字。
"""
import argparse
import hashlib
import json
import os
import random
import re
import sys
import unicodedata

sys.dont_write_bytecode = True  # 不在仓库里留 __pycache__

MATERIALS = ('paper', 'webdoc', 'blog', 'paper2')
READERS = ('haiku', 'opus')
BANKS = {'paper': 'arxiv-2611.34662v1', 'webdoc': 'sqlite-architecture', 'blog': 'martinfowler-hybrid-clock', 'paper2': 'arxiv-2611.34615v1'}
RECALL_ITEM = 'R1'
LISTEN_TEST = 'listen'
MARGIN = -0.10
EPS = 1e-9
MIN_TRIALS = 30
WORD_RATIO = 1.20
CELL_DROP = 0.20
LISTEN_DROP = 5
FREEZE_DROP = {('paper', 'A2'): 5, ('paper', 'T3'): 4}   # 题库冻结记录预注册过的要点级敏感性：去掉这两条要点
S_SENTINEL = {'cell_or_listen': '清理删掉了读者用得到的内容', 'r1': '非劣靠练过的复述题撑着', 'sensitive': '结论对读者或分析集敏感'}
# r3 复现核对的期望值：plan-v1.md 第 1 节与第 3.2 节分叉表（套, 自由度, 均值差或 None, 下界, 上界）
EXPECT_R3 = [
    ('noskill', '题级簇重抽', -0.016, -0.104, 0.083), ('noskill2', '题级簇重抽', 0.027, -0.057, 0.117),
    ('noskill', '逐题重抽', None, -0.089, 0.057), ('noskill2', '逐题重抽', None, -0.045, 0.098),
    ('noskill', '去剔除', None, -0.109, 0.094), ('noskill2', '去剔除', None, -0.040, 0.126),
    ('noskill', '分读者：只看 opus', None, -0.177, 0.052), ('noskill2', '分读者：只看 opus', None, -0.129, 0.053),
    ('noskill2', '去论文二', -0.063, -0.125, 0.000), ('平均', '题级簇重抽', 0.044, -0.040, 0.131),
    ('合并', '去论文二', -0.039, None, None), ('合并', '只留不少于 30 次作答的格', 0.130, None, None),
]
TOL = 0.005
UNIT_KEY = {'逐题重抽': 'pair', '题级簇重抽': 'item', '按整篇文档重抽': 'doc'}
SENS_ROWS = ('分读者：只看 haiku', '分读者：只看 opus', '去剔除')   # 哨兵「结论对读者或分析集敏感」看的行


def repo_root():
    d = os.path.dirname(os.path.realpath(__file__))
    while True:
        if os.path.isfile(os.path.join(d, 'SKILL.md')):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def read_json(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def sha256_file(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def first_object(text):
    """判分原文里的首个 JSON 对象；没有或解析不了返回 None。"""
    if not isinstance(text, str):
        return None
    i = text.find('{')
    if i < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[i:])
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def count_words(text):
    """成稿字数，口径同 e2e 运行器的 word_count：CJK 字符数加 ASCII 单词数。"""
    return len(re.findall('[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]', text)) + len(re.findall('[A-Za-z0-9_]+', text))


# ---------- 读入 ----------

def bank_keyn(banks_dir, material):
    fp = os.path.join(banks_dir, BANKS.get(material, material) + '.json')
    if not os.path.isfile(fp):
        return {}
    return {it['id']: len(it.get('key') or []) for it in read_json(fp).get('items', [])}


def load_cell(path, arm, material, keyn):
    """读一格 results.json：逐题通过次数与作答次数、测项、要点级（首份判分首个 JSON 对象的读法）。没有 results.json 返回 None。"""
    fp = os.path.join(path, 'results.json')
    if not os.path.isfile(fp):
        return None
    res = read_json(fp)
    docs = res.get('docs') or {}
    recs = [r for r in res.get('records', []) if r.get('condition') == 'open' and r.get('passed') is not None]
    tagged = [r for r in recs if r.get('doc') == arm]   # 记录带着成稿标签且其中就有这个臂名时只取这些（防一份结果里混着几份成稿）
    recs = tagged or recs
    labels = {r.get('doc') for r in recs if r.get('doc')}
    doc = docs.get(arm) or (docs.get(next(iter(labels))) if len(labels) == 1 else {}) or {}
    c = {'dir': path, 'material': material, 'generated_at': res.get('generated_at'), 'pass': {}, 'n': {}, 'test': {}, 'points': {}, 'unread': 0, 'records': 0,
         'models': set(), 'bank_sha256': (res.get('config') or {}).get('bank_sha256'), 'doc_path': doc.get('path'), 'doc_sha256': doc.get('sha256'),
         'runs': (res.get('config') or {}).get('runs'), 'results_sha256': sha256_file(fp)}   # 预注册要登记每份结果的 sha256
    for r in recs:
        it = r['item_id']
        c['pass'][it] = c['pass'].get(it, 0) + (1 if r['passed'] else 0)
        c['n'][it] = c['n'].get(it, 0) + 1
        c['test'][it] = r.get('test')
        c['records'] += 1
        for side in ('reader', 'grader'):
            c['models'].update((r.get(side) or {}).get('models') or [])
        acc = c['points'].setdefault(it, [0, 0, 0, 0])   # 全部要点的通过数与条数、去掉冻结敏感性两条后的通过数与条数
        g = os.path.join(path, 'runs', r['job_id'] + '.grader.json')
        obj = None
        if os.path.isfile(g):
            try:
                obj = first_object(read_json(g).get('result'))
            except (ValueError, OSError):
                obj = None
        pts = obj.get('points') if obj else None
        n = keyn.get(it) or len(r.get('points') or [])
        if not isinstance(pts, list) or not n:
            c['unread'] += 1
            continue
        for p in pts:
            if not isinstance(p, dict) or p.get('index') not in range(1, n + 1) or p.get('pass') not in (0, 1):
                continue
            k = 1 if p['pass'] else 0
            acc[0] += k
            acc[1] += 1
            if FREEZE_DROP.get((material, it)) != p['index']:
                acc[2] += k
                acc[3] += 1
    return c


def load_all(data_dir, mats, arms, dir_map, banks_dir):
    """读全部格：{(材料, 读者): {'items': 题号升序, 'arms': {臂: 格}}}。"""
    cells = {}
    for m in mats:
        keyn = bank_keyn(banks_dir, m)
        for rd in READERS:
            got = {}
            for arm in arms:
                name = dir_map.get((arm, rd)) or dir_map.get((arm, None)) or f'open-{m}-{arm}-{rd}'
                c = load_cell(os.path.join(data_dir, name), arm, m, keyn)
                if c:
                    got[arm] = c
            if got:
                cells[(m, rd)] = {'items': sorted({it for c in got.values() for it in c['pass']}), 'arms': got}
    return cells


# ---------- 重抽 ----------

def groups_of(pairs, unit):
    """配对按重抽单位分簇：pair 每个配对一簇；item 材料 × 题；cell 材料 × 读者；doc 材料。"""
    if unit == 'pair':
        return [[p[3] - p[4]] for p in pairs]
    g = {}
    for m, rd, it, a, b in pairs:
        g.setdefault({'item': (m, it), 'cell': (m, rd), 'doc': m}[unit], []).append(a - b)
    return list(g.values())


def boot(groups, seed, B):
    """有放回地抽同样多的簇，统计量是抽到的全部配对的均值；返回升序的 B 个均值。"""
    rng = random.Random(seed)
    G = len(groups)
    out = []
    for _ in range(B):
        tot = n = 0
        for _ in range(G):
            for v in groups[rng.randrange(G)]:
                tot += v
                n += 1
        out.append(tot / n)
    out.sort()
    return out


def boot_two_stage(cells_, seed, B):
    """按格两段重抽：先整格重抽，再在抽到的格里对配对重抽。"""
    rng = random.Random(seed)
    G = len(cells_)
    out = []
    for _ in range(B):
        tot = n = 0
        for _ in range(G):
            c = cells_[rng.randrange(G)]
            for _ in range(len(c)):
                tot += c[rng.randrange(len(c))]
                n += 1
        out.append(tot / n)
    out.sort()
    return out


def interval(boots):
    B = len(boots)
    return [boots[B // 40], boots[min(B - 1, int(B * .975))]]


def summarize(pairs):
    d = [a - b for *_, a, b in pairs]
    return {'n': len(d), 'mean': sum(d) / len(d) if d else None, 'win': sum(x > EPS for x in d), 'lose': sum(x < -EPS for x in d),
            'tie': sum(abs(x) <= EPS for x in d)}


def verdict(lo, hi):
    if lo >= MARGIN:
        return '不低于'
    if hi < 0:
        return '落后'
    return '分不出高下'


def bound_verdict(lo):
    return '过' if lo >= MARGIN else '不过'


# ---------- 配对、重抽结果与敏感性 ----------

def build_pairs(cells, mats, new, bases):
    """配对（材料按给定顺序、题号升序、同一道题里读者按 haiku、opus；顺序决定逐题重抽的随机数落点，不随意改）：
    bases 多于一份时对手取各基线题级通过率的平均。"""
    out = []
    for m in mats:
        for it in sorted({it for rd in READERS for it in cells.get((m, rd), {}).get('arms', {}).get(new, {}).get('pass', ())}):
            for rd in READERS:
                c = cells.get((m, rd))
                if not c or new not in c['arms'] or it not in c['arms'][new]['pass']:
                    continue
                na = c['arms'][new]
                bs = [c['arms'][b]['pass'][it] / c['arms'][b]['n'][it] for b in bases if b in c['arms'] and it in c['arms'][b]['pass']]
                if bs:
                    out.append((m, rd, it, na['pass'][it] / na['n'][it], sum(bs) / len(bs)))
    return out


def excl_items(excl, m, rd):
    return set(excl.get(f'{m}-{rd}', []))


def attempts_excl(cell, ex):
    return sum(n for it, n in cell['n'].items() if it not in ex)


def pass1(cell, items):
    ks = [it for it in items if it in cell['pass']]
    return sum(cell['pass'][it] / cell['n'][it] for it in ks) / len(ks)


def cells_ok30(cells, excl, arms):
    """去剔除后作答不少于 30 次的格：以格内各臂（新臂与这一套的基线）里最少的作答次数为准。"""
    ok = set()
    for (m, rd), c in cells.items():
        n = [attempts_excl(c['arms'][a], excl_items(excl, m, rd)) for a in arms if a in c['arms']]
        if n and min(n) >= MIN_TRIALS:
            ok.add((m, rd))
    return ok


def row_of(name, kind, sub, unit, seed, B, ci_plan=None, note=''):
    """一行结果：sub 在 unit 下的均值差与区间，附判定词。sub 为 None 时只有说明。"""
    if sub is None:
        return {'name': name, 'kind': kind, 'n': 0, 'note': note}
    s = summarize(sub)
    groups = groups_of(sub, 'cell' if unit == '按格两段重抽' else UNIT_KEY[unit])
    ci = interval(boot_two_stage(groups, seed, B) if unit == '按格两段重抽' else boot(groups, seed, B))
    return {'name': name, 'kind': kind, 'n': s['n'], 'clusters': len(groups), 'mean': s['mean'], 'unit': unit, 'ci': ci,
            'verdict': verdict(*ci), 'bound_verdict': bound_verdict(ci[0]), 'ci_plan': ci_plan, 'note': note}


def sensitivity_rows(pairs, cells, excl, arms, seed, B):
    """重采样单位三行，加分析集的各子集（题级簇重抽的区间，附同一子集逐题重抽的区间，即复算表的口径）。"""
    ok30 = cells_ok30(cells, excl, arms)
    rows = [row_of('逐题重抽', 'unit', pairs, '逐题重抽', seed, B),
            row_of('按格两段重抽', 'unit', pairs, '按格两段重抽', seed, B),
            row_of('按整篇文档重抽', 'unit', pairs, '按整篇文档重抽', seed, B, note='只有材料数那么几个簇，只作参考')]
    subs = [
        ('分读者：只看 haiku', [p for p in pairs if p[1] == 'haiku']),
        ('分读者：只看 opus', [p for p in pairs if p[1] == 'opus']),
        ('去 R1', [p for p in pairs if p[2] != RECALL_ITEM]),
        ('去剔除', [p for p in pairs if p[2] not in excl_items(excl, p[0], p[1])]),
        ('去论文二', [p for p in pairs if p[0] != 'paper2'] if any(p[0] == 'paper2' for p in pairs) else None),
        (f'只留不少于 {MIN_TRIALS} 次作答的格', [p for p in pairs if (p[0], p[1]) in ok30]),
    ]
    for name, sub in subs:
        rows.append(row_of(name, 'subset', None, None, seed, B, note='不适用') if not sub
                    else row_of(name, 'subset', sub, '题级簇重抽', seed, B, ci_plan=interval(boot(groups_of(sub, 'pair'), seed, B))))
    return rows, ok30


def listen_passes(cells, arm):
    """听知题的通过次数，各格合计。"""
    return sum(c['arms'][arm]['pass'][it] for c in cells.values() if arm in c['arms']
               for it in c['arms'][arm]['pass'] if c['arms'][arm]['test'].get(it) == LISTEN_TEST)


def sentinels_of(new, bases, cells, main_bv, rows, is_gate):
    """一套的哨兵（只记录）。三条都是对着 R′ 说的：前两条只在 R′ 上算；第三条各套都列出低于 −0.10 的行，只在 R′ 上记触发。"""
    def off(note):
        return {'applicable': False, 'fired': False, 'note': note}

    no_r1 = next((r for r in rows if r['name'] == '去 R1' and r['n']), None)
    low = [{'name': r['name'], 'lower': r['ci'][0]} for r in rows if r['name'] in SENS_ROWS and r['n'] and r['ci'][0] < MARGIN]
    out = {'sensitive': {'rows': low, 'fired': bool(low) and is_gate}}
    if not is_gate:
        out['cell_or_listen'], out['r1'] = off('只对 R′ 算'), off('只对 R′ 算')
    elif all(b == new for b in bases):
        out['cell_or_listen'], out['r1'] = off('新臂与基线是同一臂，不适用'), off('新臂与基线是同一臂，不适用')
    else:
        worst = None   # 逐格 pass¹ 差最小的一格：按单份基线臂逐格算
        for (m, rd), c in cells.items():
            if new not in c['arms']:
                continue
            items = [it for it in c['items'] if it in c['arms'][new]['pass']]
            for b in bases:
                if b != new and b in c['arms']:
                    gap = pass1(c['arms'][new], items) - pass1(c['arms'][b], items)
                    if worst is None or gap < worst['gap']:
                        worst = {'gap': gap, 'cell': f'{m}/{rd}', 'baseline': b}
        li = listen_passes(cells, new)
        few = min(({'baseline': b, 'new_minus_baseline': li - listen_passes(cells, b)} for b in bases if b != new), key=lambda x: x['new_minus_baseline'])
        out['cell_or_listen'] = {'applicable': True, 'fired': worst['gap'] <= -(CELL_DROP - EPS) or few['new_minus_baseline'] <= -LISTEN_DROP,
                                 'min_cell_gap': worst, 'listen': dict(new=li, **few)}
        out['r1'] = {'applicable': bool(no_r1), 'fired': bool(no_r1 and main_bv == '过' and no_r1['bound_verdict'] == '不过'),
                     'main': main_bv, 'no_r1': no_r1['bound_verdict'] if no_r1 else None}
    out['fired'] = [S_SENTINEL[k] for k in ('cell_or_listen', 'r1', 'sensitive') if out[k]['fired']]
    return out


def point_diffs(pairs, ctx, bases):
    """一套配对的要点级差（逐对等权的均值，只作描述，不附区间）：全题库、去剔除，另报去掉冻结敏感性两条要点后的数。"""
    out = {}
    for tag in ('all', 'excl', 'freeze'):
        col = 2 if tag == 'freeze' else 0
        d = []
        for m, rd, it, *_ in pairs:
            arms = ctx['cells'][(m, rd)]['arms']
            if tag == 'excl' and it in excl_items(ctx['excl'], m, rd):
                continue
            na = arms[ctx['new']]['points'].get(it)
            bs = [v[col] / v[col + 1] for v in (arms.get(b, {}).get('points', {}).get(it) for b in bases) if v and v[col + 1]]
            if na and na[col + 1] and bs:
                d.append(na[col] / na[col + 1] - sum(bs) / len(bs))
        out[tag] = {'n': len(d), 'mean': sum(d) / len(d) if d else None}
    return out


def eval_set(name, role, bases, pairs, ctx):
    """一套：主分析（题级簇重抽）、重采样单位与分析集的各行、逐材料、要点级差、哨兵。没有配对返回 None。"""
    if not pairs:
        return None
    seed, B = ctx['seed'], ctx['B']
    s = summarize(pairs)
    main = row_of('题级簇重抽', 'main', pairs, '题级簇重抽', seed, B)
    rows, ok30 = sensitivity_rows(pairs, ctx['cells'], ctx['excl'], [ctx['new']] + bases, seed, B)
    by = []
    for m in ctx['mats']:
        sub = [p for p in pairs if p[0] == m]
        if sub:
            by.append(row_of(m, 'material', sub, '题级簇重抽', seed, B))
    return {'name': name, 'role': role, 'baselines': bases, 'n_pairs': s['n'], 'clusters': main['clusters'], 'mean': s['mean'], 'win': s['win'],
            'lose': s['lose'], 'tie': s['tie'], 'materials': [x['name'] for x in by], 'main': main, 'sensitivity': rows, 'by_material': by,
            'ok30_cells': sorted(f'{m}/{rd}' for m, rd in ok30), 'point_diffs': point_diffs(pairs, ctx, bases),
            'sentinels': sentinels_of(ctx['new'], bases, ctx['cells'], main['bound_verdict'], rows, role == 'R′')}


# ---------- 字数比与要点级 ----------

def word_rows(cells, arms, runs_dir, roots):
    """逐材料各臂的成稿字数：先取 done.json（按成稿 sha256 对回运行目录），对不上就直接数成稿文件。返回 {(材料, 臂): (字数或 None, 来路)}。"""
    index = {}
    if runs_dir and os.path.isdir(runs_dir):
        for d in sorted(os.listdir(runs_dir)):
            fp = os.path.join(runs_dir, d, 'done.json')
            if not os.path.isfile(fp):
                continue
            try:
                for doc in read_json(fp).get('docs') or []:
                    if doc.get('sha256') and doc.get('words') is not None:
                        index.setdefault(doc['sha256'], doc['words'])
            except (ValueError, OSError):
                continue
    out = {}
    for c in cells.values():
        for arm, x in c['arms'].items():
            if arm in arms and (x['material'], arm) not in out:
                w, src = (index[x['doc_sha256']], 'done.json') if x['doc_sha256'] in index else (None, None)
                if w is None and x['doc_path']:
                    for r in roots:
                        if os.path.isfile(os.path.join(r, x['doc_path'])):
                            with open(os.path.join(r, x['doc_path']), encoding='utf-8') as f:
                                w, src = count_words(f.read()), '直接数成稿文件'
                            break
                out[(x['material'], arm)] = (w, src)
    return out


def point_rows(cells, mats, arms, excl):
    """要点级（副终点，只报数）：每格各臂的全题库与去剔除通过数，另报去掉冻结敏感性两条要点后的数。"""
    out = []
    for m in mats:
        for rd in READERS:
            c = cells.get((m, rd))
            if not c:
                continue
            ex = excl_items(excl, m, rd)
            row = {'material': m, 'reader': rd, 'arms': {}}
            for arm in arms:
                x = c['arms'].get(arm)
                if not x:
                    continue
                pt = x['points']
                s = lambda col, ks: [sum(v[col] for it, v in pt.items() if it in ks), sum(v[col + 1] for it, v in pt.items() if it in ks)]
                ks_all, ks_ex = set(pt), set(pt) - ex
                row['arms'][arm] = {'all': s(0, ks_all), 'excl': s(0, ks_ex), 'freeze': s(2, ks_all), 'freeze_excl': s(2, ks_ex), 'unread': x['unread']}
            out.append(row)
    return out


# ---------- 人读输出 ----------

def fw(s):
    return sum(2 if unicodedata.east_asian_width(ch) in 'WF' else 1 for ch in s)


def pad(s, w):
    return s + ' ' * max(0, w - fw(s))


def fmt(x, signed=True):
    """三位小数，带符号；绝对值不足 0.0005 记 0.000（不写 −0.000）。"""
    if x is None:
        return '无'
    if abs(x) < 0.0005:
        return '0.000'
    return format(x, '+.3f' if signed else '.3f')


def rng(ci):
    """区间的人读写法；显示出来的下界正好压在 −0.10 上时附未舍入的值，判定用的是未舍入的下界。"""
    if not ci:
        return '不适用'
    s = f'{fmt(ci[0])} 到 {fmt(ci[1])}'
    return s + f'（下界未舍入 {ci[0]:.4f}）' if 5e-5 < abs(ci[0] - MARGIN) < 0.0005 else s


def table(head, rows, indent=''):
    w = [max([fw(h)] + [fw(r[i]) for r in rows]) for i, h in enumerate(head)]
    line = lambda cells: (indent + '  '.join(pad(c, w[i]) for i, c in enumerate(cells))).rstrip()
    return '\n'.join([line(head), indent + '  '.join('-' * x for x in w)] + [line(r) for r in rows])


def conclusion_of(res):
    """结论先行的一句：R′ 的门（只有它是门）与各套 R 的判定词。"""
    cfg = res['config']
    gate = next((st for st in res['sets'] if st['role'] == 'R′'), None)
    if gate:
        lo, hi = gate['main']['ci']
        head = f"R′（对 {gate['baselines'][0]}，必过）{'过' if lo >= MARGIN else '不过'}：题级簇重抽 {fmt(lo)} 到 {fmt(hi)}，下界{'不低于' if lo >= MARGIN else '低于'} −0.10；R（不当闸门）："
    elif cfg['new'] == cfg['gate_arm']:
        head = f"{cfg['new']} 代入 R 的探索性运行，没有 R′ 门，不写「过」："
    else:
        head = f'没有 R′ 门（{res["gate_note"]}）；R（不当闸门）：'
    return head + '；'.join(f"{st['name']}：{st['main']['verdict']}（题级簇重抽 {rng(st['main']['ci'])}）" for st in res['sets'] if st['role'] != 'R′')


def render(res):
    cfg = res['config']
    bases = [b for b in cfg['baselines'] if b != cfg['new']]
    L = [f"reader_noninf：新臂 {cfg['new']} 对基线 {'、'.join(bases)}；数据目录 {cfg['data_dir']}；材料 {'、'.join(cfg['materials'])}；读者 {'、'.join(READERS)}",
         '结论：' + res['conclusion'],
         f"bootstrap：B {cfg['B']}、种子 {cfg['seed']}、2.5 与 97.5 百分位；判定词：下界不低于 −0.10 记「不低于」，上界低于 0 记「落后」，其余记「分不出高下」；"
         '「界值 −0.10」只看下界，只有 R′ 把它当门']
    L += ['提示：' + w for w in res['warnings']]
    L.append('')
    L.append(f"读入的格（pass¹ 按全题库；「去剔除后作答」是剔除题以外的有效作答次数，{MIN_TRIALS} 次以下不判逐格结论）")
    head = ['格', f"{cfg['new']} pass¹（题数）"] + [f'{b} pass¹' for b in bases] + ['去剔除题数', '去剔除后作答', '备注']
    rows = []
    for c in res['cells']:
        x, row = c['arms'].get(cfg['new']), [f"{c['material']}/{c['reader']}"]
        row.append(f"{fmt(x['pass1'], False)}（{x['items']}）" if x else '无结果')
        row += [fmt(c['arms'][b]['pass1'], False) if b in c['arms'] else '无' for b in bases]
        row += [str(len(c['excl_items'])), str(c['attempts_excl']), '' if c['ok30'] else f'不足 {MIN_TRIALS} 次']
        rows.append(row)
    L.append(table(head, rows))
    L.append(f"   读入 {sum(len(c['arms']) for c in res['cells'])} 份 results.json，各份的 sha256 记在 --json 的 cells 里")
    short = [f"{c['material']}/{c['reader']}" for c in res['cells'] if not c['ok30']]
    L.append(f"去剔除后不足 {MIN_TRIALS} 次作答的格 {len(short)} 个" + (f"：{'、'.join(short)}（照常进合并数）" if short else ''))
    if res['pooled']:
        p = res['pooled']
        L.append(f"合并各基线的配对（同一道题重复计入，只作描述，不附区间）：{p['n']} 对，均值差 {fmt(p['mean'])}；"
                 f"去论文二 {p['no_paper2']['n']} 对 {fmt(p['no_paper2']['mean'])}；只留不少于 {MIN_TRIALS} 次作答的格 {p['ok30']['n']} 对 {fmt(p['ok30']['mean'])}")
    for st in res['sets']:
        m = st['main']
        L.append('')
        L.append(f"== {st['name']}（{st['role'] + '，主报告项' if st['role'] == 'R' else 'R′，必过'}）：{len(st['materials'])} 份材料（{'、'.join(st['materials'])}）、{st['n_pairs']} 对、{st['clusters']} 个题级簇")
        L.append(f"   均值差 {fmt(st['mean'])}；胜 {st['win']} / 负 {st['lose']} / 平 {st['tie']}")
        L.append(f"   题级簇重抽（主报告）：{rng(m['ci'])}；判定词：{m['verdict']}；界值 −0.10：{m['bound_verdict']}")
        L.append('   逐材料（题级簇重抽，只作描述）：' + '；'.join(f"{x['name']} {x['n']} 对 {fmt(x['mean'])}（{rng(x['ci'])}）" for x in st['by_material']))
        pd = st['point_diffs']
        L.append(f"   要点级差（逐对等权的均值，只作描述）：全题库 {fmt(pd['all']['mean'])}（{pd['all']['n']} 对）；去剔除 {fmt(pd['excl']['mean'])}（{pd['excl']['n']} 对）"
                 + (f"；去冻结敏感性那两条要点 {fmt(pd['freeze']['mean'])}（{pd['freeze']['n']} 对）" if pd['freeze'] != pd['all'] else ''))
        L.append('   重采样单位与分析集（主报告是题级簇重抽；末列是同一子集在逐题重抽下的区间，即复算表里分析集各行所用的单位）：')
        head = ['自由度', '重抽单位', '对数', '均值差', '区间', '判定词', '界值 −0.10', '同子集逐题重抽']
        rows = [[r['name'] + (f"（{r['note']}）" if r.get('note') else ''), '不适用', '0', '无', '不适用', '不适用', '不适用', '不适用'] if not r['n'] else
                [r['name'] + (f"（{r['note']}）" if r['note'] else ''), r['unit'], str(r['n']), fmt(r['mean']), rng(r['ci']), r['verdict'], r['bound_verdict'],
                 '不适用' if r['kind'] != 'subset' else (rng(r['ci_plan']) if r['ci_plan'] else '同左')] for r in st['sensitivity']]
        L.append(table(head, rows, indent='   '))
        sn = st['sentinels']
        low = sn['sensitive']['rows']
        rows_low = '、'.join(x['name'] + ' ' + fmt(x['lower']) for x in low) or '无'
        if st['role'] != 'R′':
            L.append(f'   哨兵只对 R′ 记；本套分读者与去剔除的题级簇下界低于 −0.10 的行：{rows_low}')
            continue
        c1 = sn['cell_or_listen']
        if c1['applicable']:
            g, li = c1['min_cell_gap'], c1['listen']
            L.append(f"   哨兵（只记录）：逐格 pass¹ 差最低 {fmt(g['gap'])}（{g['cell']} 对 {g['baseline']}，阈值 −0.20）；听知题通过 {li['new']} 次，对 {li['baseline']} "
                     f"{'多' if li['new_minus_baseline'] >= 0 else '少'} {abs(li['new_minus_baseline'])} 次（阈值少 5 次）" + (f"；触发「{S_SENTINEL['cell_or_listen']}」" if c1['fired'] else ''))
        else:
            L.append(f"   哨兵（只记录）：逐格与听知两条{c1['note']}")
        r1s = sn['r1']
        L.append('   哨兵（只记录）：含 R1 与去 R1：' + (f"含 R1 {r1s['main']}、去 R1 {r1s['no_r1'] or '不适用'}" if r1s['applicable'] else r1s['note'])
                 + (f"；触发「{S_SENTINEL['r1']}」" if r1s['fired'] else ''))
        L.append(f"   哨兵（只记录）：分读者与去剔除的题级簇下界低于 −0.10 的行：{rows_low}" + (f"；触发「{S_SENTINEL['sensitive']}」" if sn['sensitive']['fired'] else ''))
    L.append('')
    L.append('复述题 R1 单列（通过次数/作答次数）：')
    L += [f"   {r['cell']:<14s} " + '；'.join(f"{k} {v[0]}/{v[1]}" if v else f'{k} 无作答' for k, v in r['arms'].items()) for r in res['r1']] or ['   没有读到 R1 的作答']
    L.append('')
    L.append('字数比（成稿字数比对手成稿字数；超过 1.2 的单列，每千字通过数不报）：')
    L += [f"   {w['material']:<8s} {cfg['new']} {w['new'] if w['new'] is not None else '未取到'}（{w['new_source'] or '没有字数来源'}）；" + '；'.join(
        f"对 {b['baseline']} {b['words'] if b['words'] is not None else '未取到'}，比 {format(b['ratio'], '.2f') if b['ratio'] is not None else '无'}"
        + ('，超过 1.2' if b['over'] else '') for b in w['baselines']) for w in res['word_ratio']] or ['   没有取到成稿字数']
    L.append('')
    L.append('要点级（副终点，只报数；读首份判分原文的首个 JSON 对象；「去两条」是去掉冻结记录里预注册的两条要点后）：')
    head = ['格'] + res['point_arms']
    rows = []
    for p in res['points']:
        row = [f"{p['material']}/{p['reader']}"]
        for a in res['point_arms']:
            x = p['arms'].get(a)
            row.append('无' if not x else f"{x['all'][0]}/{x['all'][1]}，去剔除 {x['excl'][0]}/{x['excl'][1]}" + (
                f"，去两条 {x['freeze'][0]}/{x['freeze'][1]}，去剔除 {x['freeze_excl'][0]}/{x['freeze_excl'][1]}" if x['freeze'] != x['all'] else ''))
        rows.append(row)
    L.append(table(head, rows))
    un = sum(x['unread'] for p in res['points'] for x in p['arms'].values())
    L.append(f"   首份判分文件没读到或解析不了的作答 {un} 次" + ('' if un == 0 else '（不进要点级）'))
    if res['replication'] is not None:
        rep = res['replication']
        L.append('')
        L.append(f"r3 复现核对（期望值取第四轮规划第 1 节与第 3.2 节的分叉表；「一致」指三位小数上相同，「容差内」指差不超过 ±{TOL}；合并数两行没有区间，只核均值差）：")
        rows = [[r['set'], r['row'], fmt(r['expect'][0]) if r['expect'][0] is not None else '不核', fmt(r['got']['mean']),
                 rng(r['expect'][1:]) if r['expect'][1] is not None else '不核', rng(r['got']['ci']) if r['got']['ci'] else '不核', r['status']]
                for r in rep['rows']]
        L.append(table(['套', '自由度', '期望均值差', '实测均值差', '期望区间', '实测区间', '核对'], rows))
        L.append(f"   {rep['n']} 行：一致 {rep['exact']}，容差内 {rep['within']}，不一致 {rep['bad']}" + ('' if not rep['bad'] else '；对不上的见上表，退出码 3')
                 + ('' if rep['all_matched'] else f"；期望表共 {len(EXPECT_R3)} 行，有 {len(EXPECT_R3) - rep['n']} 行本次没有对应的套或自由度，未核"))
    return '\n'.join(L)


# ---------- 主流程 ----------

def compute(args):
    """读入、配对、逐套分析，返回人读与机读共用的结果字典。"""
    data_dir = args.data_dir
    fp = os.path.join(data_dir, 'exclusions.json')
    excl = read_json(fp) if os.path.isfile(fp) else {}
    mats = [m for m in args.materials.split(',') if m]
    bases = [b for b in args.baseline.split(',') if b]
    dir_map = {}
    for spec in args.dir_map or []:
        if '=' not in spec:
            raise ValueError(f'--dir-map 须写成 ARM[:READER]=DIR：{spec}')
        k, v = spec.split('=', 1)
        arm, _, rd = k.partition(':')
        dir_map[(arm, rd or None)] = v
    arms = [args.new] + [b for b in bases if b != args.new]
    cells = load_all(data_dir, mats, arms, dir_map, os.path.join(args.repo, 'evals', 'outcome', 'test-banks'))
    warnings = []
    if any(b == args.new for b in bases):
        warnings.append(f'基线里的 {args.new} 与新臂是同一臂，这一套不出。')
    if not os.path.isfile(fp):
        warnings.append(f'没有剔除清单 {fp}，「去剔除」与 30 次规则按无剔除题算。')
    for (m, rd), c in cells.items():   # 同一格各臂须是同一题库、同一作答次数、同一组模型名
        shas = {x['bank_sha256'] for x in c['arms'].values() if x['bank_sha256']}
        if len(shas) > 1:
            raise ValueError(f'{m}/{rd} 各臂的题库 sha256 不一致（{sorted(shas)}），不能配对')
        runs_ = {x['runs'] for x in c['arms'].values() if x['runs']}
        models = {tuple(x['models']) for x in c['arms'].values() if x['models']}
        if len(runs_) > 1:
            warnings.append(f'{m}/{rd} 各臂的每题作答次数不一致：{sorted(runs_)}')
        if len(models) > 1:
            warnings.append(f'{m}/{rd} 各臂记录到的模型名不一致：{sorted(models)}')
    for m in mats:
        if not any(k[0] == m for k in cells):
            warnings.append(f'材料 {m} 没有读到任何格。')
    ctx = {'seed': args.seed, 'B': args.B, 'cells': cells, 'excl': excl, 'mats': mats, 'new': args.new}
    sets, pairs_by = [], {}
    for b in bases:
        if b == args.new:
            continue
        pairs_by[b] = build_pairs(cells, mats, args.new, [b])
        st = eval_set(f'对 {b}', 'R′' if b == args.gate_arm else 'R', [b], pairs_by[b], ctx)
        if st:
            sets.append(st)
    r_bases = [b for b in bases if b != args.new and b != args.gate_arm]
    if not args.no_average:
        if len(r_bases) >= 2:
            st = eval_set(f'对 {"、".join(r_bases)} 按题平均', 'R', r_bases, build_pairs(cells, mats, args.new, r_bases), ctx)
            if st:
                sets.append(st)
        else:
            warnings.append('R′ 的基线以外的基线不足两份，不出按题平均的一套。')
    pooled = None   # 各套 R 的配对直接合并（同一道题重复计入，只作描述，不附区间）
    r_pairs = [p for b in r_bases for p in pairs_by.get(b, [])]
    if sum(1 for b in r_bases if b in pairs_by) >= 2 and r_pairs:
        ok = cells_ok30(cells, excl, [args.new] + r_bases)
        sub = {'no_paper2': [p for p in r_pairs if p[0] != 'paper2'], 'ok30': [p for p in r_pairs if (p[0], p[1]) in ok]}
        pooled = {'n': len(r_pairs), 'mean': summarize(r_pairs)['mean']}
        pooled.update({k: {'n': len(v), 'mean': summarize(v)['mean'] if v else None} for k, v in sub.items()})
    cell_rows = []
    for (m, rd), c in cells.items():
        ex = excl_items(excl, m, rd)
        att = min(attempts_excl(x, ex) for x in c['arms'].values())
        row = {'material': m, 'reader': rd, 'excl_items': sorted(ex), 'attempts_excl': att, 'ok30': att >= MIN_TRIALS, 'arms': {}}
        for arm, x in c['arms'].items():
            row['arms'][arm] = {'pass1': pass1(x, c['items']), 'items': len(x['pass']), 'attempts': sum(x['n'].values()),
                                'pass1_excl': pass1(x, [it for it in c['items'] if it not in ex]), 'models': sorted(x['models']),
                                'bank_sha256': x['bank_sha256'], 'generated_at': x['generated_at'], 'dir': x['dir'],
                                'results_sha256': x['results_sha256']}
        cell_rows.append(row)
    r1 = [{'cell': f'{m}/{rd}', 'arms': {arm: ([x['pass'][RECALL_ITEM], x['n'][RECALL_ITEM]] if RECALL_ITEM in x['pass'] else None) for arm, x in c['arms'].items()}}
          for (m, rd), c in cells.items() if any(RECALL_ITEM in x['pass'] for x in c['arms'].values())]
    words = word_rows(cells, arms, args.runs_dir, [args.repo, os.path.dirname(data_dir), os.getcwd()])
    wr = []
    for m in mats:
        have = [b for b in bases if b != args.new and (m, b) in words]   # 这份材料上读到了结果的基线才登记字数比
        if (m, args.new) not in words or not have:
            continue
        nw, src = words[(m, args.new)]
        row = {'material': m, 'new': nw, 'new_source': src, 'baselines': []}
        for b in have:
            bw = words[(m, b)]
            ratio = round(nw / bw[0], 4) if (nw and bw[0]) else None
            row['baselines'].append({'baseline': b, 'words': bw[0], 'source': bw[1], 'ratio': ratio, 'over': ratio is not None and ratio > WORD_RATIO})
        wr.append(row)
    gate = next((st for st in sets if st['role'] == 'R′'), None)
    gate_note = '' if gate else (f'新臂就是 {args.gate_arm}，这是它代入 R 的探索性运行' if args.gate_arm == args.new else f'基线里没有 {args.gate_arm}')
    res = {'config': {'new': args.new, 'baselines': bases, 'gate_arm': args.gate_arm, 'data_dir': data_dir, 'materials': mats, 'seed': args.seed, 'B': args.B,
                      'margin': MARGIN, 'min_trials': MIN_TRIALS, 'dir_map': {f'{k[0]}:{k[1] or ""}': v for k, v in dir_map.items()}},
           'gate': gate is not None, 'gate_passed': gate['main']['bound_verdict'] == '过' if gate else None, 'gate_note': gate_note, 'warnings': warnings,
           'cells': cell_rows, 'sets': sets, 'pooled': pooled, 'r1': r1, 'word_ratio': wr, 'points': point_rows(cells, mats, arms, excl), 'point_arms': arms}
    res['conclusion'] = conclusion_of(res)
    res['replication'] = replicate(res) if (args.new == 'r3' and not args.no_replication and mats == list(MATERIALS)) else None   # 只在预注册的四份材料上核
    return res


def replicate(res):
    """r3 复现核对：按 EXPECT_R3 逐行取实测值（区间按复算表的单位：主报告是题级簇重抽，分析集各行是逐题重抽）。"""
    by = {st['baselines'][0] if len(st['baselines']) == 1 else '平均': st for st in res['sets']}
    rows = []
    for name, row_name, e_mean, e_lo, e_hi in EXPECT_R3:
        got = None
        if name == '合并':
            if res['pooled']:
                got = {'mean': res['pooled']['ok30' if '30' in row_name else 'no_paper2']['mean'], 'ci': None}
        elif row_name == '题级簇重抽':
            got = {'mean': by[name]['mean'], 'ci': by[name]['main']['ci']} if name in by else None
        elif name in by:
            r = next((r for r in by[name]['sensitivity'] if r['name'] == row_name and r['n']), None)
            if r:
                got = {'mean': r['mean'], 'ci': r['ci_plan'] or r['ci']}
        if got is None:
            continue
        gaps = [(got['mean'], e_mean)] if e_lo is None else [(got['ci'][0], e_lo), (got['ci'][1], e_hi)] + ([(got['mean'], e_mean)] if e_mean is not None else [])
        dev = max(abs(x - y) for x, y in gaps)
        status = '一致' if dev < 0.0005 + 1e-9 else ('容差内' if dev <= TOL else '不一致')   # 一致含恰好落在末位一半的舍入差
        rows.append({'set': name, 'row': row_name, 'expect': (e_mean, e_lo, e_hi), 'got': got, 'max_dev': dev, 'status': status})
    n_bad = sum(1 for r in rows if r['status'] == '不一致')
    return {'rows': rows, 'n': len(rows), 'exact': sum(1 for r in rows if r['status'] == '一致'), 'within': sum(1 for r in rows if r['status'] == '容差内'), 'bad': n_bad,
            'all_matched': len(rows) == len(EXPECT_R3)}


def main(argv=None):
    ap = argparse.ArgumentParser(description='读者口径的配对差与非劣判定（第四轮预注册的 R′ 与 R）')
    ap.add_argument('--new', help='新成稿的臂名')
    ap.add_argument('--baseline', help='基线臂名，逗号分隔')
    ap.add_argument('--gate-arm', default='r3', help='R′ 门的基线臂（默认 r3）')
    ap.add_argument('--data-dir', help='探针结果目录（默认 <仓库根>/.temp/skill-evolution/reader）')
    ap.add_argument('--materials', default=','.join(MATERIALS), help='材料，逗号分隔（默认 %s）' % ','.join(MATERIALS))
    ap.add_argument('--dir-map', action='append', help='某一臂改读别的目录：ARM[:READER]=DIR，可多次给')
    ap.add_argument('--seed', type=int, default=20261204, help='bootstrap 种子（默认 20261204）')
    ap.add_argument('--B', type=int, default=10000, help='bootstrap 次数（默认 10,000，不少于 100）')
    ap.add_argument('--repo', help='仓库根（默认由本文件位置推出）')
    ap.add_argument('--json', action='store_true', help='只输出机读结果')
    ap.add_argument('--no-average', action='store_true', help='不出各基线按题平均的一套')
    ap.add_argument('--no-replication', action='store_true', help='不做 r3 复现核对')
    ap.add_argument('--self-test', action='store_true', help='自检')
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test(a)
    if not a.new or not a.baseline:
        ap.error('须给 --new 与 --baseline')
    if a.B < 100:
        ap.error('--B 不少于 100')
    a.repo = a.repo or repo_root()
    a.data_dir = a.data_dir or os.path.join(a.repo, '.temp', 'skill-evolution', 'reader')
    a.runs_dir = os.path.join(os.path.dirname(a.data_dir), 'e2e', 'runs')
    if not os.path.isdir(a.data_dir):
        print(f'数据目录不存在：{a.data_dir}', file=sys.stderr)
        return 1
    try:
        res = compute(a)
    except (ValueError, KeyError, TypeError, OSError) as e:
        print(f'输入错误：{e}', file=sys.stderr)
        return 1
    if not res['sets']:
        print('没有读到任何配对。', file=sys.stderr)
        L = [print('  ' + w, file=sys.stderr) for w in res['warnings']]
        return 1
    print(json.dumps(res, ensure_ascii=False, indent=1) if a.json else render(res))
    if res['replication'] and res['replication']['bad']:
        return 3
    return 0


# ---------- 自检 ----------

def self_test(a):
    fails = []

    def check(name, cond):
        print(('通过  ' if cond else '失败  ') + name)
        if not cond:
            fails.append(name)

    pairs = [('paper', 'haiku', 'A1', 1.0, 0.5), ('paper', 'opus', 'A1', 1.0, 0.5), ('paper', 'haiku', 'A2', 0.0, 0.5), ('paper2', 'opus', 'R1', 0.5, 0.5)]
    same = [(m, rd, it, 0.5, 0.0) for m, rd, it, *_ in pairs]
    r = row_of('x', 'main', same, '题级簇重抽', 1, 400)
    check('题级簇重抽：各簇数值相同时区间缩成一点，簇数是材料 × 题', r['clusters'] == 3 and r['ci'] == [0.5, 0.5])
    t = row_of('x', 'unit', same, '按格两段重抽', 7, 300)
    check('按格两段重抽：各格数值相同时区间缩成一点，簇数是材料 × 读者', t['clusters'] == 3 and t['ci'] == [0.5, 0.5])
    check('重抽单位的簇数：逐题 4、题级簇 3、格 3、文档 2', tuple(len(groups_of(pairs, u)) for u in ('pair', 'item', 'cell', 'doc')) == (4, 3, 3, 2))
    check('判定词：下界不低于 −0.10 记「不低于」，上界低于 0 记「落后」，其余「分不出高下」',
          (verdict(-0.05, -0.01), verdict(-0.2, -0.05), verdict(-0.2, 0.1), verdict(MARGIN, 0.2), verdict(-0.1000001, 0.2)) == ('不低于', '落后', '分不出高下', '不低于', '分不出高下'))
    mk = lambda p: {'pass': {it: k for it, (k, n) in p.items()}, 'n': {it: n for it, (k, n) in p.items()},
                    'test': {it: LISTEN_TEST if it == 'A1' else 'read' for it in p}, 'points': {}, 'models': set(), 'bank_sha256': 'x', 'runs': 3}
    cells = {('paper', 'haiku'): {'items': ['A1', 'A2'], 'arms': {'r4': mk({'A1': (3, 3), 'A2': (0, 3)}), 'r3': mk({'A1': (3, 3), 'A2': (3, 3)}), 'noskill': mk({'A1': (1, 3), 'A2': (3, 3)})}},
             ('paper', 'opus'): {'items': ['A1'], 'arms': {'r4': mk({'A1': (2, 3)}), 'r3': mk({'A1': (1, 3)})}},
             ('paper2', 'opus'): {'items': ['R1'], 'arms': {'r4': mk({'R1': (3, 3)}), 'noskill': mk({'R1': (0, 3)})}}}
    mats = ['paper', 'paper2']
    p1 = build_pairs(cells, mats, 'r4', ['r3'])
    p2 = build_pairs(cells, mats, 'r4', ['r3', 'noskill'])
    check('配对：两侧都有该题作答才成对；顺序是题优先，同一道题里 haiku 在 opus 前',
          [(p[0], p[1], p[2]) for p in p1] == [('paper', 'haiku', 'A1'), ('paper', 'opus', 'A1'), ('paper', 'haiku', 'A2')] and p1[1][3:] == (2 / 3, 1 / 3))
    check('按题平均的一套：对手是各基线通过率的平均，只有一份基线的格用那一份',
          len(p2) == 4 and abs(p2[0][4] - 2 / 3) < 1e-12 and p2[1][4] == 1 / 3 and p2[3][3:] == (1.0, 0.0))
    excl = {'paper-haiku': ['A2']}
    rows, ok30 = sensitivity_rows(p1, cells, excl, ['r4', 'r3'], 1, 200)
    by = {x['name']: x for x in rows}
    check('敏感性：分读者、去 R1、去剔除的对数', (by['分读者：只看 haiku']['n'], by['分读者：只看 opus']['n'], by['去 R1']['n'], by['去剔除']['n']) == (2, 1, 3, 2))
    check('敏感性：这一套没有论文二时「去论文二」记不适用', by['去论文二']['note'] == '不适用')
    check('30 次规则：去剔除后作答不足 30 次的格不留，全部不足时这一行为空', ok30 == set() and by['只留不少于 30 次作答的格']['n'] == 0)
    s1 = sentinels_of('r4', ['r3'], cells, '过', rows, True)
    s2 = sentinels_of('r4', ['noskill'], cells, '过', rows, True)
    check('哨兵：逐格差与听知次数按基线臂逐格算，差 0.20 以上触发', s1['cell_or_listen']['fired'] and s1['cell_or_listen']['min_cell_gap']['gap'] == -0.5
          and s1['cell_or_listen']['listen'] == {'new': 5, 'baseline': 'r3', 'new_minus_baseline': 1})
    check('哨兵：逐格差不到 0.20、听知不少 5 次时不触发', not s2['cell_or_listen']['fired'] and s2['cell_or_listen']['listen']['new_minus_baseline'] == 4)
    check('哨兵：新臂与基线是同一臂时不适用', not sentinels_of('r4', ['r4'], cells, '过', rows, True)['cell_or_listen']['applicable'])
    check('哨兵：不是 R′ 的套只列得出低于 −0.10 的行，不记触发', not sentinels_of('r4', ['r3'], cells, '过', rows, False)['cell_or_listen']['applicable']
          and not sentinels_of('r4', ['r3'], cells, '过', rows, False)['sensitive']['fired'])
    ctx = {'seed': 1, 'B': 200, 'cells': cells, 'excl': excl, 'mats': mats, 'new': 'r4'}
    for arm, pts in (('r4', [[4, 5, 4, 5], [1, 5, 1, 5]]), ('r3', [[2, 5, 2, 5], [5, 5, 5, 5]]), ('noskill', [[1, 5, 1, 5], [3, 5, 3, 5]])):
        cells[('paper', 'haiku')]['arms'][arm]['points'] = dict(zip(('A1', 'A2'), pts))
    pd = point_diffs(p1, ctx, ['r3'])
    check('要点级差：逐对等权的均值，去剔除后只留剩下的题', abs(pd['all']['mean'] - (-0.2)) < 1e-12 and pd['all']['n'] == 2 and pd['excl']['n'] == 1 and abs(pd['excl']['mean'] - 0.4) < 1e-12)
    check('要点级读法：只取首个 JSON 对象', first_object('前言 {"points":[{"index":1,"pass":1},{"index":2,"pass":0}]} 尾随 {"points":[]} 后记')
          == {'points': [{'index': 1, 'pass': 1}, {'index': 2, 'pass': 0}]})
    check('成稿字数：CJK 字符数加 ASCII 单词数', count_words('图注 abc12 你好') == 5)
    print(f'合成数据：{len(fails)} 条失败')
    repo = a.repo or repo_root()
    data_dir = a.data_dir or os.path.join(repo, '.temp', 'skill-evolution', 'reader')
    if os.path.isdir(data_dir):
        a.new, a.baseline, a.materials, a.B, a.seed, a.no_average, a.no_replication, a.dir_map, a.repo = 'r3', 'noskill,noskill2', ','.join(MATERIALS), 10000, 20261204, False, False, [], repo
        a.data_dir, a.runs_dir = data_dir, os.path.join(os.path.dirname(data_dir), 'e2e', 'runs')
        rep = compute(a)['replication']
        print(f"r3 复现核对：{rep['n']} 行，一致 {rep['exact']}，容差内 {rep['within']}，不一致 {rep['bad']}")
        for r in rep['rows']:
            if r['status'] != '一致':
                print(f"  {r['status']}：{r['set']} {r['row']}，期望 {r['expect']}，实测 {fmt(r['got']['mean'])} {rng(r['got']['ci'])}")
        if rep['bad'] or not rep['all_matched']:
            fails.append('r3 复现核对')
    else:
        print(f'r3 复现核对：数据目录不在（{data_dir}），未做')
    return 0 if not fails else 1


if __name__ == '__main__':
    sys.exit(main())
