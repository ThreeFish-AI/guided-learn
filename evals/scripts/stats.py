#!/usr/bin/env python3
"""guided-learn 评测统计库与命令行（Python 3 标准库，不装依赖）。

用途：给评测各层（触发、门禁、Checker、读者探针、盲评、端到端）算区间、检验、效应量、多重校正与样本量。
口径依据：docs/research/skill-theory-and-practice-survey.md 的 §7.2（统计规范）与 §7.9（六层评估协议骨架）。
    - 比例一律附 Wilson 95% CI；零失败或全过时另给 Clopper-Pearson（精确）区间作对照。
    - 配对二元结果用 McNemar：不一致对数 b+c < 25 用精确二项法，否则用带连续性校正的卡方（--method 可强制）。
    - sign test 两种平局口径：drop（剔除平局）与 half（平局各计半胜，k 非整数时取 floor 与 ceil 两个精确 p 中较大者，偏保守）。
    - Wilcoxon 符号秩：剔除零差，平局取平均秩；n <= 25 用精确分布（含平局的精确条件分布），否则正态近似（平局校正加连续性校正）。
    - 置换检验 p 值按 (c+1)/(B+1) 记，不会记成 0。
    - 小样本（n < 60）在输出里标注「小样本，只能检出大效应」并给出 80% 功效下可检出的最小胜率。
函数（可 import）：wilson、clopper_pearson、binom_test、mcnemar、sign_test、wilcoxon_signed_rank、paired_bootstrap、
    permutation_test_paired、cohen_d、hedges_g、d_z、cliffs_delta、rank_biserial_paired、holm、bonferroni、
    n_one_proportion、power_one_proportion、n_one_proportion_exact、power_one_proportion_exact、mde_one_proportion、
    n_two_proportions、n_mcnemar、small_sample_note。
命令行输入：JSON 文件路径、`-`（stdin）或 --data '<JSON 字符串>'；各子命令的 JSON 形态见 SUBCOMMAND_HELP。
输出：人读表（简体中文，默认）或 --json（机器读）。
用法：
    python3 -I evals/scripts/stats.py proportion --data '{"k":35,"n":35}'
    python3 -I evals/scripts/stats.py proportion --data '[{"label":"注入TPR","k":40,"n":48},{"label":"干净TNR","k":47,"n":50}]' --json
    python3 -I evals/scripts/stats.py mcnemar --data '{"b":2,"c":8}'
    python3 -I evals/scripts/stats.py sign --data '{"wins":8,"losses":2,"ties":2}'
    python3 -I evals/scripts/stats.py bootstrap results.json --stat median --B 10000 --seed 7
    python3 -I evals/scripts/stats.py power --p0 0.5 --p1 0.6 --power 0.8 [--exact]
    python3 -I evals/scripts/stats.py power --mode mcnemar --delta 0.2 --psi 0.3
    python3 -I evals/scripts/stats.py wilcoxon | permutation | effect | adjust ...
    python3 -I evals/scripts/stats.py --selftest
"""
import argparse
import bisect
import itertools
import json
import math
import random
import statistics
import sys

sys.dont_write_bytecode = True  # 不在仓库里留 __pycache__

ALPHA = 0.05
SMALL_N = 60
SMALL_NOTE = '小样本，只能检出大效应'
_ND = statistics.NormalDist()


def z_of(conf):
    """双侧置信水平对应的 z（0.95 → 1.959964）。"""
    return _ND.inv_cdf(1 - (1 - conf) / 2)


# ---------- 二项分布基础 ----------

def _log_pmf(i, n, p):
    if p <= 0:
        return 0.0 if i == 0 else -math.inf
    if p >= 1:
        return 0.0 if i == n else -math.inf
    return (math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
            + i * math.log(p) + (n - i) * math.log1p(-p))


def binom_pmf_list(n, p):
    return [math.exp(_log_pmf(i, n, p)) for i in range(n + 1)]


def binom_cdf(k, n, p):
    """P(X <= k)。"""
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    return min(1.0, sum(math.exp(_log_pmf(i, n, p)) for i in range(0, k + 1)))


def binom_sf(k, n, p):
    """P(X >= k)。"""
    if k <= 0:
        return 1.0
    if k > n:
        return 0.0
    return min(1.0, sum(math.exp(_log_pmf(i, n, p)) for i in range(k, n + 1)))


# ---------- 比例区间与二项检验 ----------

def wilson(k, n, conf=0.95):
    """Wilson score 区间；k 可为非整数（sign test 平局计半时）。n=0 返回 (None, None)。"""
    if n <= 0:
        return (None, None)
    z = z_of(conf)
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(max(p * (1 - p) / n + z * z / (4 * n * n), 0.0)) / den
    return (max(0.0, mid - half), min(1.0, mid + half))


def clopper_pearson(k, n, conf=0.95, sided='two'):
    """精确区间；sided='upper' 给一侧上界（零失败上界即此）。"""
    if n <= 0:
        return (None, None)
    a = (1 - conf) / 2 if sided == 'two' else (1 - conf)

    def solve(f, target):
        lo, hi = 0.0, 1.0
        for _ in range(100):
            mid = (lo + hi) / 2
            if f(mid) < target:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2

    lower = 0.0 if k == 0 else solve(lambda p: binom_sf(k, n, p), a)
    upper = 1.0 if k == n else 1 - solve(lambda q: binom_sf(n - k, n, q), a)
    if sided == 'upper':
        return (0.0, upper)
    return (lower, upper)


def binom_test(k, n, p0=0.5, alternative='two-sided'):
    """精确二项检验；双侧按「概率不大于观测值」累加（minlike，与 R binom.test、scipy 一致）。"""
    if n <= 0:
        return 1.0
    if alternative == 'greater':
        return binom_sf(k, n, p0)
    if alternative == 'less':
        return binom_cdf(k, n, p0)
    pm = binom_pmf_list(n, p0)
    d = pm[k] * (1 + 1e-7)
    return min(1.0, sum(x for x in pm if x <= d))


# ---------- 配对二元：McNemar ----------

def mcnemar(b, c, method='auto'):
    """b、c 为两类不一致对数（如 旧过新不过、旧不过新过）。auto：b+c<25 用精确二项法，否则卡方连续性校正。"""
    m = b + c
    if method == 'auto':
        method = 'exact' if m < 25 else 'chi2cc'
    if m == 0:
        return {'b': b, 'c': c, 'discordant': 0, 'method': method, 'statistic': None, 'p': 1.0}
    if method == 'exact':
        return {'b': b, 'c': c, 'discordant': m, 'method': 'exact', 'statistic': min(b, c),
                'p': binom_test(min(b, c), m, 0.5)}
    if method == 'chi2cc':
        x = (abs(b - c) - 1) ** 2 / m
    elif method == 'chi2':
        x = (b - c) ** 2 / m
    else:
        raise ValueError('method 只能是 auto、exact、chi2cc、chi2')
    return {'b': b, 'c': c, 'discordant': m, 'method': method, 'statistic': x, 'p': math.erfc(math.sqrt(x / 2))}


# ---------- sign test ----------

def sign_test(wins, losses, ties=0, ties_policy='drop'):
    """drop：去平局后 wins/(wins+losses) 对 0.5 精确检验；half：平局各计半，n 含平局。"""
    if ties_policy == 'drop':
        n, k = wins + losses, wins
        p = binom_test(k, n, 0.5)
    elif ties_policy == 'half':
        n, k = wins + losses + ties, wins + ties / 2
        p = max(binom_test(math.floor(k), n, 0.5), binom_test(math.ceil(k), n, 0.5)) if n else 1.0
    else:
        raise ValueError('ties_policy 只能是 drop 或 half')
    lo, hi = wilson(k, n)
    return {'policy': ties_policy, 'wins': wins, 'losses': losses, 'ties': ties, 'n': n, 'k': k,
            'rate': (k / n) if n else None, 'ci95': [lo, hi], 'p': p}


def _diffs(a=None, b=None, diffs=None):
    if diffs is not None:
        return [float(x) for x in diffs]
    if a is None or b is None or len(a) != len(b):
        raise ValueError('配对数据需要等长的 a 与 b，或直接给 diffs')
    return [float(x) - float(y) for x, y in zip(a, b)]


def counts_from_diffs(d):
    return sum(1 for x in d if x > 0), sum(1 for x in d if x < 0), sum(1 for x in d if x == 0)


# ---------- Wilcoxon 符号秩 ----------

def _avg_ranks(vals):
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    r = [0.0] * len(vals)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        for t in range(i, j + 1):
            r[order[t]] = (i + j) / 2 + 1
        i = j + 1
    return r


def wilcoxon_signed_rank(diffs, exact='auto', exact_max_n=25):
    """剔除零差；平局平均秩。exact=auto 时 n<=exact_max_n 用精确条件分布（秩翻倍成整数后 DP），否则正态近似。"""
    nz = [x for x in diffs if x != 0]
    n0 = len(diffs) - len(nz)
    n = len(nz)
    if n == 0:
        return {'n': 0, 'n_zero': n0, 'W_plus': 0.0, 'W_minus': 0.0, 'p': 1.0, 'method': 'none', 'r_rb': None}
    ranks = _avg_ranks([abs(x) for x in nz])
    wp = sum(r for r, x in zip(ranks, nz) if x > 0)
    wm = sum(r for r, x in zip(ranks, nz) if x < 0)
    use_exact = (n <= exact_max_n) if exact == 'auto' else bool(exact)
    if use_exact:
        dr = [int(round(2 * r)) for r in ranks]
        tot = sum(dr)
        dist = [0] * (tot + 1)
        dist[0] = 1
        for v in dr:
            for s in range(tot, v - 1, -1):
                dist[s] += dist[s - v]
        all_ = 2 ** n
        w2 = int(round(2 * wp))
        lo = sum(dist[:w2 + 1]) / all_
        hi = sum(dist[w2:]) / all_
        p = min(1.0, 2 * min(lo, hi))
        method, z = 'exact', None
    else:
        mu = n * (n + 1) / 4
        tie = 0.0
        for v in set(ranks):
            t = ranks.count(v)
            tie += t ** 3 - t
        sd = math.sqrt(n * (n + 1) * (2 * n + 1) / 24 - tie / 48)
        dlt = wp - mu
        z = (dlt - 0.5 * (1 if dlt > 0 else -1 if dlt < 0 else 0)) / sd if sd > 0 else 0.0
        p = min(1.0, 2 * (1 - _ND.cdf(abs(z))))
        method = 'normal'
    return {'n': n, 'n_zero': n0, 'W_plus': wp, 'W_minus': wm, 'p': p, 'method': method, 'z': z,
            'r_rb': (wp - wm) / (wp + wm)}


# ---------- 重采样 ----------

def _median(xs):
    return statistics.median(xs)


def paired_bootstrap(a=None, b=None, diffs=None, stat='mean', B=10000, seed=12345, conf=0.95):
    """按配对单元重采样的 percentile CI。stat：mean（差的均值）、median（差的中位数）、median_diff（中位数之差 med(a)-med(b)）。"""
    rng = random.Random(seed)
    if stat == 'median_diff':
        if a is None or b is None:
            raise ValueError('median_diff 需要 a 与 b')
        pairs = list(zip([float(x) for x in a], [float(y) for y in b]))
        f = lambda ps: _median([p[0] for p in ps]) - _median([p[1] for p in ps])
        data = pairs
    else:
        data = _diffs(a, b, diffs)
        f = statistics.fmean if stat == 'mean' else _median
    n = len(data)
    if n == 0:
        raise ValueError('没有数据')
    est = f(data)
    boots = sorted(f([data[rng.randrange(n)] for _ in range(n)]) for _ in range(B))
    lo_i = max(0, int(math.floor((1 - conf) / 2 * B)))
    hi_i = min(B - 1, int(math.ceil((1 - (1 - conf) / 2) * B)) - 1)
    return {'stat': stat, 'n': n, 'estimate': est, 'ci': [boots[lo_i], boots[hi_i]], 'conf': conf, 'B': B, 'seed': seed}


def permutation_test_paired(diffs, B=20000, seed=12345, exact_max_n=16):
    """配对置换（符号翻转）检验，统计量为差的均值，双侧。n<=exact_max_n 全枚举，否则随机 B 次，p=(c+1)/(B+1)。"""
    d = [float(x) for x in diffs]
    n = len(d)
    if n == 0:
        return {'n': 0, 'p': 1.0, 'method': 'none'}
    obs = abs(sum(d))
    eps = 1e-12 * max(1.0, obs)
    if n <= exact_max_n:
        c = 0
        for signs in itertools.product((1, -1), repeat=n):
            if abs(sum(s * x for s, x in zip(signs, d))) >= obs - eps:
                c += 1
        return {'n': n, 'p': c / 2 ** n, 'method': 'exact', 'B': 2 ** n, 'mean_diff': sum(d) / n}
    rng = random.Random(seed)
    c = 0
    for _ in range(B):
        if abs(sum(x if rng.random() < 0.5 else -x for x in d)) >= obs - eps:
            c += 1
    return {'n': n, 'p': (c + 1) / (B + 1), 'method': 'monte-carlo', 'B': B, 'seed': seed, 'mean_diff': sum(d) / n}


# ---------- 效应量 ----------

def cohen_d(x, y):
    """独立两组，合并标准差（ddof=1）。"""
    nx, ny = len(x), len(y)
    sp = math.sqrt(((nx - 1) * statistics.variance(x) + (ny - 1) * statistics.variance(y)) / (nx + ny - 2))
    return (statistics.fmean(x) - statistics.fmean(y)) / sp if sp > 0 else math.inf


def hedges_g(x, y):
    nx, ny = len(x), len(y)
    return cohen_d(x, y) * (1 - 3 / (4 * (nx + ny) - 9))


def d_z(diffs):
    """配对效应量：差的均值 / 差的标准差（ddof=1）。"""
    sd = statistics.stdev(diffs)
    return statistics.fmean(diffs) / sd if sd > 0 else math.inf


def cliffs_delta(x, y):
    """P(X>Y) - P(X<Y)；独立两组的 rank-biserial 与之相等。"""
    gt = sum(1 for a in x for b in y if a > b)
    lt = sum(1 for a in x for b in y if a < b)
    return (gt - lt) / (len(x) * len(y))


def rank_biserial_paired(diffs):
    """配对 rank-biserial：(W+ - W-) / (W+ + W-)。"""
    return wilcoxon_signed_rank(diffs, exact=False)['r_rb']


# ---------- 多重比较 ----------

def holm(pvals):
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    adj = [0.0] * m
    run = 0.0
    for rank, i in enumerate(order):
        run = max(run, min(1.0, (m - rank) * pvals[i]))
        adj[i] = run
    return adj


def bonferroni(pvals):
    return [min(1.0, len(pvals) * p) for p in pvals]


# ---------- 样本量与功效 ----------

def n_one_proportion(p0, p1, alpha=ALPHA, power=0.8):
    """单组比例对 p0 双侧检验（正态近似）所需样本量。"""
    za, zb = z_of(1 - alpha), _ND.inv_cdf(power)
    return math.ceil(((za * math.sqrt(p0 * (1 - p0)) + zb * math.sqrt(p1 * (1 - p1))) / (p1 - p0)) ** 2)


def power_one_proportion(n, p0, p1, alpha=ALPHA):
    za = z_of(1 - alpha)
    s0, s1 = math.sqrt(p0 * (1 - p0)), math.sqrt(p1 * (1 - p1))
    t = (abs(p1 - p0) * math.sqrt(n) - za * s0) / s1
    return _ND.cdf(t)


def _reject_region(n, p0, alpha):
    pm = binom_pmf_list(n, p0)
    srt = sorted(pm)
    cum = list(itertools.accumulate(srt))
    rej = []
    for k in range(n + 1):
        j = bisect.bisect_right(srt, pm[k] * (1 + 1e-7))
        if cum[j - 1] <= alpha:
            rej.append(k)
    return rej


def power_one_proportion_exact(n, p0, p1, alpha=ALPHA):
    """精确二项检验（双侧 minlike）在真值 p1 下的功效。"""
    return sum(math.exp(_log_pmf(k, n, p1)) for k in _reject_region(n, p0, alpha))


def n_one_proportion_exact(p0, p1, alpha=ALPHA, power=0.8, n_max=20000):
    """功效首次达到目标的最小 n（精确功效有锯齿，结果之后的个别 n 可能略低于目标）。"""
    start = max(1, n_one_proportion(p0, p1, alpha, power) // 2)
    for n in range(start, n_max + 1):
        if power_one_proportion_exact(n, p0, p1, alpha) >= power:
            return n
    return None


def mde_one_proportion(n, p0=0.5, alpha=ALPHA, power=0.8, exact=True):
    """给定 n，80% 功效下可检出的最小真实比例（p1 > p0 一侧）。"""
    f = (lambda p: power_one_proportion_exact(n, p0, p, alpha)) if exact else (lambda p: power_one_proportion(n, p0, p, alpha))
    lo, hi = p0, 1.0
    if f(1.0 - 1e-12) < power:
        return None
    for _ in range(40):
        mid = (lo + hi) / 2
        if f(mid) >= power:
            hi = mid
        else:
            lo = mid
    return hi


def n_two_proportions(p1, p2, alpha=ALPHA, power=0.8):
    """非配对两组比例（每组）样本量，正态近似。"""
    za, zb = z_of(1 - alpha), _ND.inv_cdf(power)
    pb = (p1 + p2) / 2
    return math.ceil((za * math.sqrt(2 * pb * (1 - pb)) + zb * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))) ** 2 / (p1 - p2) ** 2)


def n_mcnemar(delta, psi, alpha=ALPHA, power=0.8):
    """配对 McNemar（Connor 1987 正态近似）：delta 为两版通过率之差，psi 为不一致对比例。"""
    za, zb = z_of(1 - alpha), _ND.inv_cdf(power)
    return math.ceil((za * math.sqrt(psi) + zb * math.sqrt(psi - delta * delta)) ** 2 / (delta * delta))


def small_sample_note(n, p0=0.5):
    """n < SMALL_N 时返回提示与 80% 功效下可检出的最小胜率（对 p0 的精确二项检验）。"""
    if n >= SMALL_N or n <= 0:
        return None
    mde = mde_one_proportion(n, p0)
    tail = ('；n=%d 时 80%% 功效下只能检出真实比例 ≥ %.2f（对 %.2f）' % (n, mde, p0)) if mde else ('；n=%d 时任何效应都检不出' % n)
    return SMALL_NOTE + tail


# ---------- 命令行 ----------

SUBCOMMAND_HELP = {
    'proportion': '{"k":35,"n":35} 或其列表（可带 label）；--p0 指定检验的原假设比例（默认 0.5）',
    'mcnemar': '{"b":2,"c":8} 或 {"a":[0,1,..],"b":[1,1,..]}（两版逐单元 0/1；b=旧过新不过，c=旧不过新过）',
    'sign': '{"wins":8,"losses":2,"ties":2} 或 {"a":[..],"b":[..]} 或 {"diffs":[..]}',
    'wilcoxon': '{"a":[..],"b":[..]} 或 {"diffs":[..]}',
    'bootstrap': '{"a":[..],"b":[..]} 或 {"diffs":[..]}；--stat mean|median|median_diff|all，--B，--seed',
    'permutation': '{"a":[..],"b":[..]} 或 {"diffs":[..]}；--B，--seed',
    'effect': '{"x":[..],"y":[..]}（独立两组：Cohen d、Hedges g、Cliff delta）或 {"a":[..],"b":[..]}/{"diffs":[..]}（配对：d_z、rank-biserial）',
    'adjust': '{"p":[0.01,0.04,..]} 或 [{"label":..,"p":..},..]',
    'power': '可不给 JSON；--mode one|two|mcnemar，--p0 --p1 --alpha --power --n --delta --psi --exact',
}


def _fmt(x, nd=4):
    if x is None:
        return '-'
    if isinstance(x, float):
        if x != 0 and abs(x) < 1e-4:
            return '%.3e' % x
        return ('%.' + str(nd) + 'f') % x
    return str(x)


def _table(headers, rows):
    w = [max(len(str(h)), *(len(str(r[i])) for r in rows)) if rows else len(str(h)) for i, h in enumerate(headers)]
    out = ['| ' + ' | '.join(str(h).ljust(w[i]) for i, h in enumerate(headers)) + ' |',
           '|' + '|'.join('-' * (x + 2) for x in w) + '|']
    for r in rows:
        out.append('| ' + ' | '.join(str(c).ljust(w[i]) for i, c in enumerate(r)) + ' |')
    return '\n'.join(out)


def _load(args):
    if args.data is not None:
        return json.loads(args.data)
    if args.input in (None, ''):
        return None
    if args.input == '-':
        return json.load(sys.stdin)
    with open(args.input, encoding='utf-8') as fh:
        return json.load(fh)


def _as_list(obj):
    return obj if isinstance(obj, list) else [obj]


def cmd_proportion(obj, args):
    res = []
    for i, it in enumerate(_as_list(obj)):
        k, n = it['k'], it['n']
        w, cp = wilson(k, n, args.conf), clopper_pearson(k, n, args.conf)
        res.append({'label': it.get('label', '#%d' % (i + 1)), 'k': k, 'n': n, 'rate': k / n if n else None,
                    'wilson': list(w), 'clopper_pearson': list(cp),
                    'binom_p': binom_test(int(round(k)), n, args.p0) if n else None, 'p0': args.p0,
                    'note': small_sample_note(n, args.p0)})
    rows = [[r['label'], '%s/%s' % (_fmt(r['k'], 1) if isinstance(r['k'], float) else r['k'], r['n']), _fmt(r['rate'], 3),
             '%s–%s' % (_fmt(r['wilson'][0], 3), _fmt(r['wilson'][1], 3)),
             '%s–%s' % (_fmt(r['clopper_pearson'][0], 3), _fmt(r['clopper_pearson'][1], 3)), _fmt(r['binom_p'])] for r in res]
    text = _table(['项', 'k/n', '比例', 'Wilson %d%% CI' % round(args.conf * 100), 'Clopper-Pearson', '精确二项 p（对 %.2f）' % args.p0], rows)
    notes = ['%s：%s' % (r['label'], r['note']) for r in res if r['note']]
    return res, text + ('\n' + '\n'.join(notes) if notes else '')


def cmd_mcnemar(obj, args):
    if 'a' in obj:
        a, b = obj['a'], obj['b']
        bb = sum(1 for x, y in zip(a, b) if x and not y)
        cc = sum(1 for x, y in zip(a, b) if y and not x)
    else:
        bb, cc = obj['b'], obj['c']
    r = mcnemar(bb, cc, args.method)
    r['note'] = small_sample_note(r['discordant'])
    if r['note']:
        r['note'] += '（此处 n 为不一致对数，比例指不一致对中偏向一方的占比）'
    alt = mcnemar(bb, cc, 'chi2cc' if r['method'] == 'exact' else 'exact') if r['discordant'] else None
    text = _table(['b（旧过新不过）', 'c（旧不过新过）', '不一致对', '方法', '统计量', 'p'],
                  [[bb, cc, r['discordant'], r['method'], _fmt(r['statistic']), _fmt(r['p'])]])
    if alt:
        text += '\n对照口径 %s：p=%s' % (alt['method'], _fmt(alt['p']))
        r['alt'] = alt
    if r['note']:
        text += '\n' + r['note']
    return r, text


def cmd_sign(obj, args):
    if 'wins' in obj:
        w, l, t = obj['wins'], obj['losses'], obj.get('ties', 0)
    else:
        w, l, t = counts_from_diffs(_diffs(obj.get('a'), obj.get('b'), obj.get('diffs')))
    res = [sign_test(w, l, t, 'drop'), sign_test(w, l, t, 'half')]
    for r in res:
        r['note'] = small_sample_note(r['n'])
    rows = [['剔除平局' if r['policy'] == 'drop' else '平局计半', '%s/%s' % (_fmt(r['k'], 1) if isinstance(r['k'], float) else r['k'], r['n']),
             _fmt(r['rate'], 3), '%s–%s' % (_fmt(r['ci95'][0], 3), _fmt(r['ci95'][1], 3)), _fmt(r['p'])] for r in res]
    text = '胜 %d / 负 %d / 平 %d\n' % (w, l, t) + _table(['口径', '胜/n', '胜率', 'Wilson 95% CI', '精确 p（对 0.5）'], rows)
    if res[0]['note']:
        text += '\n' + res[0]['note']
    return res, text


def cmd_wilcoxon(obj, args):
    d = _diffs(obj.get('a'), obj.get('b'), obj.get('diffs'))
    r = wilcoxon_signed_rank(d)
    r['note'] = small_sample_note(r['n'])
    text = _table(['n（非零）', '零差', 'W+', 'W-', '方法', 'p', 'rank-biserial'],
                  [[r['n'], r['n_zero'], _fmt(r['W_plus'], 1), _fmt(r['W_minus'], 1), r['method'], _fmt(r['p']), _fmt(r['r_rb'], 3)]])
    return r, text + ('\n' + r['note'] if r['note'] else '')


def cmd_bootstrap(obj, args):
    stats_ = ['mean', 'median', 'median_diff'] if args.stat == 'all' else [args.stat]
    if 'a' not in obj:
        stats_ = [s for s in stats_ if s != 'median_diff']
    res = [paired_bootstrap(obj.get('a'), obj.get('b'), obj.get('diffs'), s, args.B, args.seed, args.conf) for s in stats_]
    note = small_sample_note(res[0]['n'])
    name = {'mean': '差的均值', 'median': '差的中位数', 'median_diff': '中位数之差'}
    rows = [[name[r['stat']], r['n'], _fmt(r['estimate']), '%s–%s' % (_fmt(r['ci'][0]), _fmt(r['ci'][1])), r['B'], r['seed']] for r in res]
    text = _table(['统计量', 'n', '点估计', 'percentile %d%% CI' % round(args.conf * 100), 'B', 'seed'], rows)
    return {'results': res, 'note': note}, text + ('\n' + note if note else '')


def cmd_permutation(obj, args):
    d = _diffs(obj.get('a'), obj.get('b'), obj.get('diffs'))
    r = permutation_test_paired(d, args.B, args.seed)
    r['note'] = small_sample_note(r['n'])
    text = _table(['n', '差的均值', '方法', '置换数', 'p'], [[r['n'], _fmt(r.get('mean_diff')), r['method'], r.get('B'), _fmt(r['p'])]])
    return r, text + ('\n' + r['note'] if r['note'] else '')


def cmd_effect(obj, args):
    if 'x' in obj:
        x, y = [float(v) for v in obj['x']], [float(v) for v in obj['y']]
        dl = cliffs_delta(x, y)
        r = {'design': 'independent', 'cohen_d': cohen_d(x, y), 'hedges_g': hedges_g(x, y), 'cliffs_delta': dl,
             'rank_biserial': dl, 'n': [len(x), len(y)]}
        text = _table(['设计', 'n', 'Cohen d', 'Hedges g', 'Cliff delta（=rank-biserial）'],
                      [['独立两组', '%d/%d' % (len(x), len(y)), _fmt(r['cohen_d'], 3), _fmt(r['hedges_g'], 3), _fmt(dl, 3)]])
        r['note'] = small_sample_note(min(len(x), len(y)))
    else:
        d = _diffs(obj.get('a'), obj.get('b'), obj.get('diffs'))
        dz = d_z(d)
        rng = random.Random(args.seed)
        boots = []
        for _ in range(args.B):
            s = [d[rng.randrange(len(d))] for _ in d]
            try:
                v = d_z(s)
            except statistics.StatisticsError:
                continue
            if math.isfinite(v):
                boots.append(v)
        boots.sort()
        ci = [boots[int(0.025 * len(boots))], boots[min(len(boots) - 1, int(0.975 * len(boots)))]] if boots else [None, None]
        r = {'design': 'paired', 'd_z': dz, 'd_z_ci95_bootstrap': ci, 'rank_biserial': rank_biserial_paired(d), 'n': len(d), 'seed': args.seed, 'B': args.B}
        text = _table(['设计', 'n', 'd_z', 'd_z 95% CI（bootstrap）', 'rank-biserial'],
                      [['配对', len(d), _fmt(dz, 3), '%s–%s' % (_fmt(ci[0], 3), _fmt(ci[1], 3)), _fmt(r['rank_biserial'], 3)]])
        r['note'] = small_sample_note(len(d))
    text += '\n量级不套 Cohen 0.2/0.5/0.8 一类通用阈值，以新旧配对差为参照解读。'
    return r, text + ('\n' + r['note'] if r['note'] else '')


def cmd_adjust(obj, args):
    items = obj['p'] if isinstance(obj, dict) else [it['p'] for it in obj]
    labels = ['#%d' % (i + 1) for i in range(len(items))] if isinstance(obj, dict) else [it.get('label', '#%d' % (i + 1)) for i, it in enumerate(obj)]
    h, bo = holm(items), bonferroni(items)
    res = [{'label': l, 'p': p, 'holm': a, 'bonferroni': c} for l, p, a, c in zip(labels, items, h, bo)]
    text = _table(['项', '原始 p', 'Holm', 'Bonferroni', 'Holm 下 α=0.05 拒绝'],
                  [[r['label'], _fmt(r['p']), _fmt(r['holm']), _fmt(r['bonferroni']), '是' if r['holm'] <= ALPHA else '否'] for r in res])
    return res, text


def cmd_power(obj, args):
    o = obj or {}
    g = lambda k, d=None: getattr(args, k) if getattr(args, k) is not None else o.get(k, d)
    mode, alpha, pw = g('mode', 'one'), g('alpha', ALPHA), g('power', 0.8)
    if mode == 'mcnemar':
        delta, psi = g('delta'), g('psi')
        n = n_mcnemar(delta, psi, alpha, pw)
        r = {'mode': mode, 'delta': delta, 'psi': psi, 'alpha': alpha, 'power': pw, 'n_pairs': n}
        return r, _table(['设计', '通过率差 δ', '不一致比例 ψ', 'α', '功效', '所需配对数'], [['配对 McNemar（正态近似）', delta, psi, alpha, pw, n]])
    if mode == 'two':
        p0, p1 = g('p0'), g('p1')
        n = n_two_proportions(p0, p1, alpha, pw)
        r = {'mode': mode, 'p0': p0, 'p1': p1, 'alpha': alpha, 'power': pw, 'n_per_group': n}
        return r, _table(['设计', 'p0', 'p1', 'α', '功效', '每组 n'], [['非配对两组（正态近似）', p0, p1, alpha, pw, n]])
    p0, p1, n_given = g('p0', 0.5), g('p1'), g('n')
    r = {'mode': 'one', 'p0': p0, 'alpha': alpha, 'power': pw}
    rows = []
    if p1 is not None:
        r['p1'] = p1
        r['n_normal'] = n_one_proportion(p0, p1, alpha, pw)
        rows.append(['所需 n（正态近似）', '%s 对 %s' % (p1, p0), r['n_normal']])
        if g('exact', False):
            r['n_exact'] = n_one_proportion_exact(p0, p1, alpha, pw)
            rows.append(['所需 n（精确二项，首次达标）', '%s 对 %s' % (p1, p0), r['n_exact']])
    if n_given:
        r['n'] = n_given
        if p1 is not None:
            r['power_normal_at_n'] = power_one_proportion(n_given, p0, p1, alpha)
            r['power_exact_at_n'] = power_one_proportion_exact(n_given, p0, p1, alpha)
            rows.append(['n=%d 的功效（正态 / 精确）' % n_given, '%s 对 %s' % (p1, p0),
                         '%s / %s' % (_fmt(r['power_normal_at_n'], 3), _fmt(r['power_exact_at_n'], 3))])
        r['mde_exact'] = mde_one_proportion(n_given, p0, alpha, pw)
        rows.append(['n=%d 可检出的最小比例（精确，功效 %.2f）' % (n_given, pw), '对 %s' % p0, _fmt(r['mde_exact'], 3)])
        r['note'] = small_sample_note(n_given, p0)
    if not rows:
        raise SystemExit('power 需要 --p1 或 --n')
    text = _table(['项', '比较', '结果'], rows) + '\n双侧 α=%s；功效目标 %s。' % (alpha, pw)
    return r, text + ('\n' + r['note'] if r.get('note') else '')


COMMANDS = {'proportion': cmd_proportion, 'mcnemar': cmd_mcnemar, 'sign': cmd_sign, 'wilcoxon': cmd_wilcoxon,
            'bootstrap': cmd_bootstrap, 'permutation': cmd_permutation, 'effect': cmd_effect, 'adjust': cmd_adjust,
            'power': cmd_power}


# ---------- 自检 ----------

def selftest():
    rows, ok_all = [], True

    def check(name, got, want, tol=None):
        nonlocal ok_all
        if tol is None:
            ok = got == want
        elif isinstance(want, (list, tuple)):
            ok = all(abs(g - w) <= tol for g, w in zip(got, want))
        else:
            ok = got is not None and abs(got - want) <= tol
        ok_all &= ok
        rows.append(['通过' if ok else '失败', name, _fmt(got) if not isinstance(got, (list, tuple)) else '[' + ', '.join(_fmt(x) for x in got) + ']',
                     _fmt(want) if not isinstance(want, (list, tuple)) else '[' + ', '.join(_fmt(x) for x in want) + ']'])

    check('Wilson 下界 35/35', wilson(35, 35)[0], 0.901, 0.0005)
    check('Wilson 下界 30/30（0.8865，四舍五入约 0.887）', wilson(30, 30)[0], 0.8865, 0.0005)
    check('Wilson 下界 100/100', wilson(100, 100)[0], 0.963, 0.0005)
    check('Wilson 24/30（期望：0.63–0.90）', [round(x, 2) for x in wilson(24, 30)], [0.63, 0.90], 0.0051)
    check('Wilson 40/50（0.67–0.89）', [round(x, 2) for x in wilson(40, 50)], [0.67, 0.89], 0.0051)
    check('Wilson 80/100（0.71–0.87）', [round(x, 2) for x in wilson(80, 100)], [0.71, 0.87], 0.0051)
    check('Clopper-Pearson 7/10', list(clopper_pearson(7, 10)), [0.3475, 0.9333], 0.0001)
    check('零失败一侧 95% 上界 n=50（5.8%）', clopper_pearson(0, 50, sided='upper')[1], 1 - 0.05 ** (1 / 50), 1e-9)
    check('零失败一侧 95% 上界 n=100（2.95%）', clopper_pearson(0, 100, sided='upper')[1], 0.0295, 0.0001)
    check('二项检验 7/10 双侧', binom_test(7, 10), 0.34375, 1e-12)
    check('二项检验 9/10 双侧', binom_test(9, 10), 0.021484375, 1e-12)
    check('二项检验 3/10 对 0.3（非对称，R 给 1.0）', binom_test(3, 10, 0.3), 1.0, 1e-9)
    check('二项检验 1/10 对 0.3（minlike 手算 0.2996）', binom_test(1, 10, 0.3), 0.2996, 0.0001)
    check('McNemar 精确 b=2,c=8', mcnemar(2, 8)['p'], 0.109375, 1e-12)
    check('McNemar auto 在 b+c<25 选精确', mcnemar(2, 8)['method'], 'exact')
    m = mcnemar(121, 59)
    check('McNemar 经典例 b=121,c=59 卡方（校正）', m['statistic'], 20.6722, 0.0001)
    check('McNemar 经典例 p', m['p'], 5.45e-6, 0.02e-6)
    check('McNemar 未校正卡方 21.3556', mcnemar(121, 59, 'chi2')['statistic'], 21.3556, 0.0001)
    check('sign test 9 胜 1 负', sign_test(9, 1)['p'], 0.021484375, 1e-12)
    check('sign test 8/2/2 剔除平局', sign_test(8, 2, 2, 'drop')['p'], 0.109375, 1e-12)
    check('sign test 8/2/2 平局计半（9/12）', sign_test(8, 2, 2, 'half')['p'], 598 / 4096, 1e-12)
    check('sign test 8/2/1 平局计半（8.5/11，取较大 p）', sign_test(8, 2, 1, 'half')['p'], max(binom_test(8, 11), binom_test(9, 11)), 1e-12)
    check('Wilcoxon 精确 1..10 全正', wilcoxon_signed_rank(list(range(1, 11)))['p'], 2 / 1024, 1e-12)
    check('Wilcoxon 精确 [-1,2,3,4,5]', wilcoxon_signed_rank([-1, 2, 3, 4, 5])['p'], 4 / 32, 1e-12)
    w = wilcoxon_signed_rank([1, 1, -2, 3, 3, 3, 4, 5, -5, 6])
    check('Wilcoxon 带平局精确 p 落在 (0,1]', 0 < w['p'] <= 1, True)
    wn = wilcoxon_signed_rank(list(range(1, 31)))
    check('Wilcoxon n=30 走正态近似', wn['method'], 'normal')
    check('Wilcoxon n=30 全正 p（z=4.7817）', wn['p'], 2 * (1 - _ND.cdf((465 - 232.5 - 0.5) / math.sqrt(30 * 31 * 61 / 24))), 1e-12)
    check('rank-biserial 全正 = 1', rank_biserial_paired([1, 2, 3]), 1.0, 1e-12)
    check('置换检验精确 1..10 全正', permutation_test_paired(list(range(1, 11)))['p'], 2 / 1024, 1e-12)
    pm = permutation_test_paired([0.3] * 25, B=2000, seed=1)
    check('置换检验随机 p 不为 0（=1/2001）', pm['p'], 1 / 2001, 1e-12)
    bs = paired_bootstrap(diffs=[2.0] * 12, stat='mean', B=500, seed=3)
    check('bootstrap 常数差 CI 退化为点', bs['ci'], [2.0, 2.0], 1e-12)
    b1 = paired_bootstrap(diffs=[1, 2, 3, 4, 10], stat='median', B=2000, seed=7)
    b2 = paired_bootstrap(diffs=[1, 2, 3, 4, 10], stat='median', B=2000, seed=7)
    check('bootstrap 同种子可复现', b1['ci'] == b2['ci'], True)
    check('Cohen d [1..5] 对 [3..7]', cohen_d([1, 2, 3, 4, 5], [3, 4, 5, 6, 7]), -2 / math.sqrt(2.5), 1e-12)
    check('d_z [1,2,3]', d_z([1, 2, 3]), 2.0, 1e-12)
    check('Cliff delta 完全分离 = -1', cliffs_delta([1, 2, 3], [4, 5, 6]), -1.0, 1e-12)
    check('Cliff delta [1,2,3,4] 对 [2,3]', cliffs_delta([1, 2, 3, 4], [2, 3]), 0.0, 1e-12)
    check('Holm [0.01,0.04,0.03,0.005]', holm([0.01, 0.04, 0.03, 0.005]), [0.03, 0.06, 0.06, 0.02], 1e-12)
    check('Bonferroni 同上', bonferroni([0.01, 0.04, 0.03, 0.005]), [0.04, 0.16, 0.12, 0.02], 1e-12)
    check('样本量 60% 对 50%，80% 功效（正态近似）', n_one_proportion(0.5, 0.6), 194)
    check('样本量 60% 对 50%，80% 功效（精确，期望：199）', n_one_proportion_exact(0.5, 0.6, power=0.8), 199)
    check('样本量 60% 对 50%，90% 功效（精确，期望：263）', n_one_proportion_exact(0.5, 0.6, power=0.9), 263)
    check('n=30 可检出最小胜率（期望：0.75，按百分位向上取整）', math.ceil(mde_one_proportion(30) * 100) / 100, 0.75, 1e-9)
    check('n=50 可检出最小胜率（期望：0.71，按百分位向上取整）', math.ceil(mde_one_proportion(50) * 100) / 100, 0.71, 1e-9)
    check('n=100 可检出最小胜率（期望：0.65，按百分位向上取整）', math.ceil(mde_one_proportion(100) * 100) / 100, 0.65, 1e-9)
    check('非配对 40% 对 60%，80% 功效（期望：97）', n_two_proportions(0.4, 0.6), 97)
    check('McNemar δ=0.20 ψ=0.30（期望：57）', n_mcnemar(0.2, 0.3), 57)
    check('McNemar δ=0.10 ψ=0.20（期望：155）', n_mcnemar(0.1, 0.2), 155)
    check('小样本标注 n=13', (small_sample_note(13) or '').startswith(SMALL_NOTE), True)
    check('n=60 不标小样本', small_sample_note(60), None)
    print(_table(['结果', '用例', '实际', '期望'], rows))
    print('自检 %d 项，%s' % (len(rows), '全部通过' if ok_all else '有失败'))
    return 0 if ok_all else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description='guided-learn 评测统计（标准库）', formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog='\n'.join('%-12s %s' % kv for kv in SUBCOMMAND_HELP.items()))
    ap.add_argument('command', nargs='?', choices=sorted(COMMANDS))
    ap.add_argument('input', nargs='?', help='JSON 文件路径或 -（stdin）')
    ap.add_argument('--data', help='内联 JSON 字符串')
    ap.add_argument('--json', action='store_true', help='输出 JSON')
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--conf', type=float, default=0.95)
    ap.add_argument('--p0', type=float, default=None)
    ap.add_argument('--p1', type=float, default=None)
    ap.add_argument('--n', type=int, default=None)
    ap.add_argument('--alpha', type=float, default=None)
    ap.add_argument('--power', type=float, default=None)
    ap.add_argument('--mode', choices=['one', 'two', 'mcnemar'], default=None)
    ap.add_argument('--delta', type=float, default=None)
    ap.add_argument('--psi', type=float, default=None)
    ap.add_argument('--exact', action='store_true', default=None)
    ap.add_argument('--method', default='auto', help='McNemar：auto|exact|chi2cc|chi2')
    ap.add_argument('--stat', default='all', choices=['mean', 'median', 'median_diff', 'all'])
    ap.add_argument('--B', type=int, default=10000)
    ap.add_argument('--seed', type=int, default=12345)
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.command:
        ap.error('需要子命令或 --selftest')
    if args.command == 'proportion' and args.p0 is None:
        args.p0 = 0.5
    obj = _load(args)
    if obj is None and args.command != 'power':
        ap.error('%s 需要 JSON 输入：%s' % (args.command, SUBCOMMAND_HELP[args.command]))
    res, text = COMMANDS[args.command](obj, args)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
