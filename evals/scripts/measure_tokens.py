#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""measure_tokens.py：Skill 文本文件的 Token 实测（claude -p usage 配对基线差值法；Python 3 标准库）。

用途
    量一份文本经 claude -p 送进模型时占多少 input Token，默认量 SKILL.md 正文，给 SKILL.md 瘦身与预算复核提供同一把尺子。
口径
    差值 = (input_tokens + cache_creation_input_tokens + cache_read_input_tokens) − 基线；基线是只发固定提示的那次调用。
    配对设计：每个采样前后各测一次基线，取两次的均值作为该采样的基线；--runs N 采 N 次，条目取差值的中位数。
    正文 = SKILL.md 去掉 frontmatter 之后的部分；description 与全文只在 --parts all 时量。
    调用参数固定：--max-turns 1、--tools ""（禁用工具）、--strict-mcp-config、--settings '{"disableAllHooks":true}'（禁用钩子）、--model（默认 opus，显式传入；Token 数随模型变，跨版本比较须同模型）；
    子进程环境去掉 CLAUDECODE 与 CLAUDE_CODE_ENTRYPOINT，API_TIMEOUT_MS 未设置时补 1200000。
    每次调用的 num_turns 必须为 1，否则该采样作废；作废采样记在 invalid_samples 里，不参与中位数。
    中性 cwd 指不含 CLAUDE.md 与 .claude/ 的空目录，项目级上下文不混进基线；用户级上下文两侧都有，相减后抵消。
    仓库根由脚本位置推出（所在目录向上第一个含 SKILL.md 的目录），只用来查中性 cwd 到仓库根之间有没有项目级上下文，并记进输出；
    三个位置参数按调用方的工作目录解析相对路径，从任意目录调用都行。
输入
    <输出 json>   结果落盘路径；每量完一个采样写一次，中途失败也留得下已量的部分
    <中性 cwd>    claude -p 的工作目录
    <文件...>     待测文本文件；文件名为 SKILL.md 的按 Skill 口径处理，其余按整文件量
    --runs N      每个条目的采样次数（默认 2；每个采样 3 次调用）
    --parts       SKILL.md 量哪些部分：body（默认，只量正文）或 all（正文、description、全文）
    --timeout     单次调用超时秒数（默认 600）
    --model      嵌套调用的模型（默认 opus）
输出
    JSON：method、runs、model_arg（传入的 --model）、model（API 回报的模型名，与 model_arg 并存，用来发现别名漂移）、baseline（全部基线读数的中位数）；每个条目记 tokens、samples、seconds、paired_baselines、chars、bytes；
    files 记每个输入文件的 sha256。终端同步打印进度，结束时再打印整份 JSON。
退出码
    0 每个条目至少有一个有效采样；1 参数或环境错误、有条目没有任何有效采样、输出写不进去
用法
    python3 -I evals/scripts/measure_tokens.py <输出 json> <中性 cwd> SKILL.md
    python3 -I evals/scripts/measure_tokens.py <输出 json> <中性 cwd> --runs 1 --parts all SKILL.md references/lecture-format.md
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
sys.dont_write_bytecode = True  # 不在仓库里留 __pycache__

import time

FIXED = '下面是一段文本，读完后只回复 OK，不要做别的。\n\n'
ENV_TO_DROP = ('CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT')
API_TIMEOUT_MS_DEFAULT = '1200000'
USAGE_KEYS = ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens')
ITEM_BODY, ITEM_DESC, ITEM_FULL = 'SKILL.md 正文（去 frontmatter）', 'SKILL.md description', 'SKILL.md 全文'
METHOD = ('claude -p usage differential; paired baseline before/after each sample; tools and hooks disabled; '
          'num_turns must be 1; median of runs')


class CallError(Exception):
    """一次 claude -p 调用失败：超时、非零退出、输出不是 JSON、num_turns 不为 1。"""


def child_env():
    env = {k: v for k, v in os.environ.items() if k not in ENV_TO_DROP}
    env.setdefault('API_TIMEOUT_MS', API_TIMEOUT_MS_DEFAULT)
    return env


def usage_tokens(text, cwd, env, timeout, model):
    """发一次文本，返回 (input 三项之和, 模型名或 None, 耗时秒)。"""
    cmd = ['claude', '-p', '--output-format', 'json', '--max-turns', '1', '--tools', '', '--strict-mcp-config',
           '--model', model, '--settings', '{"disableAllHooks":true}']
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, input=text, capture_output=True, text=True, encoding='utf-8', errors='replace',
                           cwd=cwd, env=env, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise CallError('超过 %d 秒未返回' % timeout)
    except OSError as e:
        raise CallError('无法启动 claude：' + str(e))
    secs = round(time.monotonic() - t0, 1)
    if p.returncode != 0:
        raise CallError('claude -p 退出码 %d：%s' % (p.returncode, (p.stderr or '').strip()[:300]))
    try:
        d = json.loads(p.stdout)
    except ValueError:
        raise CallError('输出不是 JSON：' + p.stdout.strip()[:200])
    if not isinstance(d, dict) or d.get('num_turns') != 1:
        raise CallError('num_turns=%s ≠ 1，样本作废' % (d.get('num_turns') if isinstance(d, dict) else None))
    u = d.get('usage') or {}
    total = sum(int(u.get(k) or 0) for k in USAGE_KEYS)
    model = ','.join(sorted((d.get('modelUsage') or {}).keys())) or None
    return total, model, secs


def call_step(label, text, cwd, env, timeout, say, model):
    """带进度打印的一次调用；返回 (total, model, secs)。"""
    total, model, secs = usage_tokens(text, cwd, env, timeout, model)
    say('%s：%d Token，%.1f s' % (label, total, secs))
    return total, model, secs


def paired_sample(key, text, cwd, env, timeout, say, index, runs, model):
    """一个采样：基线（前）、送入文本、基线（后）三次调用；任何一次失败即整个采样作废（抛 CallError）。"""
    head = '%s 第 %d/%d 次采样' % (key, index, runs)
    b1, _, _ = call_step(head + '，基线（前）', FIXED, cwd, env, timeout, say, model)
    got, model, secs = call_step(head + '，送入文本', FIXED + text, cwd, env, timeout, say, model)
    b2, _, _ = call_step(head + '，基线（后）', FIXED, cwd, env, timeout, say, model)
    rec = {'delta': got - (b1 + b2) / 2, 'seconds': secs, 'paired_baselines': [b1, b2]}
    say(head + '差值：%.1f Token' % rec['delta'])
    return rec, model


def skill_items(path, full, parts):
    """SKILL.md 拆成待量条目 [(名称, 文本)]；其余文件或没有 frontmatter 的 SKILL.md 按整文件量。"""
    m = re.match(r'\A---\n.*?\n---\n', full, flags=re.S)
    if os.path.basename(path) != 'SKILL.md' or not m:
        return [(os.path.basename(path), full)]
    items = [(ITEM_BODY, full[m.end():])]
    if parts == 'all':
        desc = re.search(r'^description:[ \t]*(.*)$', m.group(0), flags=re.M)
        if desc:
            items.append((ITEM_DESC, desc.group(1).strip()))
        items.append((ITEM_FULL, full))
    return items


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


def project_context_dirs(cwd, repo):
    """从中性 cwd 往上到仓库根（cwd 在仓库内时）逐级找 CLAUDE.md 与 .claude/；返回命中的目录。"""
    hits, d = [], cwd
    while True:
        if os.path.exists(os.path.join(d, 'CLAUDE.md')) or os.path.exists(os.path.join(d, '.claude')):
            hits.append(d)
        if repo is None or d == repo:
            break
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return hits


def neutral_cwd_notes(cwd, repo):
    """中性 cwd 到仓库根之间不该有项目级上下文；有则告警，不阻止运行。"""
    hits = project_context_dirs(cwd, repo)
    return ['中性 cwd 到仓库根之间有项目级上下文（CLAUDE.md 或 .claude/）：' + '、'.join(hits)
            + '；它会在两侧各进一次基线，相减可抵消，仍建议换一个空目录'] if hits else []


def save(path, res):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        fh.write(json.dumps(res, ensure_ascii=False, indent=1) + '\n')
    os.replace(tmp, path)


def fmt_tokens(x):
    return ('%.1f' % x).rstrip('0').rstrip('.')


def parse_args(argv):
    ap = argparse.ArgumentParser(description='Skill 文本文件的 Token 实测（claude -p usage 配对基线差值法）')
    ap.add_argument('out', help='输出 json')
    ap.add_argument('cwd', help='中性 cwd（不含 CLAUDE.md 与 .claude/ 的空目录）')
    ap.add_argument('files', nargs='+', help='待测文本文件')
    ap.add_argument('--runs', type=int, default=2, help='每个条目的采样次数（默认 2；每个采样 3 次调用）')
    ap.add_argument('--parts', choices=('body', 'all'), default='body',
                    help='SKILL.md 量哪些部分：body 只量正文（默认），all 量正文、description 与全文')
    ap.add_argument('--timeout', type=int, default=600, help='单次调用超时秒数（默认 600）')
    ap.add_argument('--model', default='opus', help='嵌套调用的模型（默认 opus，显式传入，不随宿主默认模型漂移；Token 数随模型变，跨版本比较须同模型）')
    return ap.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.runs < 1 or args.timeout < 1:
        print('--runs 与 --timeout 须不小于 1')
        return 1
    cwd = os.path.abspath(os.path.expanduser(args.cwd))
    if not os.path.isdir(cwd):
        print('中性 cwd 不是目录：' + cwd)
        return 1
    missing = [p for p in args.files if not os.path.isfile(p)]
    if missing:
        print('文件不存在：' + '、'.join(missing))
        return 1
    if not shutil.which('claude'):
        print('PATH 里找不到 claude CLI')
        return 1
    out = os.path.abspath(os.path.expanduser(args.out))
    try:
        os.makedirs(os.path.dirname(out), exist_ok=True)
    except OSError as e:
        print('输出目录无法创建：' + str(e))
        return 1
    plan, fseen = [], []    # plan：[(条目名, 文本)]；fseen：去重后的文件记录
    keys = set()
    for path in args.files:
        with open(path, 'rb') as fh:
            raw = fh.read()
        frec = {'path': path, 'sha256': hashlib.sha256(raw).hexdigest(), 'items': []}
        if not any(frec is f for f in fseen):
            fseen.append(frec)
        for name, text in skill_items(path, raw.decode('utf-8'), args.parts):
            key = name if name not in keys else path      # 同名文件（两份 README.md）用路径区分
            keys.add(key)
            frec['items'].append(key)
            plan.append((key, text))
    env, timeout, repo = child_env(), args.timeout, infer_repo_root()
    for note in neutral_cwd_notes(cwd, repo):
        print('告警：' + note)
    print('开始：条目 %d 个，每个采样 3 次调用，共 %d 次；单次超时 %d 秒；API_TIMEOUT_MS=%s'
          % (len(plan), len(plan) * args.runs * 3, timeout, env['API_TIMEOUT_MS']), flush=True)

    def say(msg):
        print('[' + time.strftime('%H:%M:%S') + '] ' + msg, flush=True)

    res = {'tool': 'measure_tokens.py', 'method': METHOD, 'runs': args.runs, 'parts': args.parts, 'timeout_s': timeout,
           'calls_planned': len(plan) * args.runs * 3, 'measured_at': time.strftime('%Y-%m-%d %H:%M'), 'cwd': cwd,
           'api_timeout_ms': env['API_TIMEOUT_MS'], 'repo_root': repo, 'model_arg': args.model, 'model': None, 'baseline': None,
           'files': fseen}
    models, baselines, all_ok = set(), [], True
    for key, text in plan:
        rec = {'tokens': None, 'samples': [], 'seconds': [], 'paired_baselines': [], 'invalid_samples': [],
               'chars': len(text), 'bytes': len(text.encode('utf-8'))}
        res[key] = rec
        for index in range(1, args.runs + 1):
            try:
                sample, model = paired_sample(key, text, cwd, env, timeout, say, index, args.runs, args.model)
            except CallError as e:
                rec['invalid_samples'].append({'run': index, 'error': str(e)})
                say('%s 第 %d/%d 次采样作废：%s' % (key, index, args.runs, e))
            else:
                rec['samples'].append(sample['delta'])
                rec['seconds'].append(sample['seconds'])
                rec['paired_baselines'].append(sample['paired_baselines'])
                baselines.extend(sample['paired_baselines'])
                if model:
                    models.add(model)
            if baselines:
                res['baseline'] = statistics.median(baselines)
            rec['tokens'] = statistics.median(rec['samples']) if rec['samples'] else None
            res['model'] = ','.join(sorted(models)) or None
            save(out, res)
        if rec['samples']:
            say('%s：%s Token（有效采样 %d 次；字符 %d，字节 %d）' % (
                key, fmt_tokens(rec['tokens']), len(rec['samples']), rec['chars'], rec['bytes']))
        else:
            all_ok = False
            say('%s：没有有效采样' % key)
    save(out, res)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if all_ok else 1


if __name__ == '__main__':
    sys.exit(main())
