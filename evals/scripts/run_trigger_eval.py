#!/usr/bin/env python3
"""guided-learn 触发评测 runner（本机 Claude Code，claude -p 无头调用；Python 3 标准库）。

用途：量候选 skill 的触发行为：该触发的 query 是否触发（召回），不该触发的 query 是否误触（误触率）。
做法：每次调用建独立 project 目录，把候选拷到 <project>/.claude/skills/<安装名>/，用 claude -p 发 query，
      跑完后解析完整 stream-json 输出里的全部 tool_use；先跑 3 条内置正向对照，对照不过即以退出码 2 终止。
安装名（--skill-name，默认 guided-learn）：判定时认安装名。安装名与候选 frontmatter 的 name 不同时，拷贝里的 name 同步改成安装名，
      settings 自动带上 skillOverrides 把原名的技能关掉，用户级同名技能不再遮蔽候选；两者相同时不注入，保持原行为。
仓库根：脚本所在目录向上第一个含 SKILL.md 的目录；--skill-dir 与 --out 的默认值都由它推出，从任意工作目录调用都行。

输入：
  --skill-dir        候选 skill 目录（只读源，须含 SKILL.md 且 frontmatter 有 name；默认为仓库根）
  --eval-file        评测集 JSON，可多个；每条 {"query": str, "should_trigger": bool}，可带 "tag"
  --skill-name       候选的安装名（默认 guided-learn）；候选 frontmatter 原名不是 guided-learn 时必须显式传
  --label            本次运行的标签，写进默认产物目录名、label.txt、context.json、results.json 与 summary.md 的配置表
  --runs             每条调用次数（默认 3）
  --workers          并发数（默认 4）
  --out              产物目录（默认 <仓库根>/.temp/trigger-eval/<标签>-<时间戳>）
  可选：--compare-settings（正向对照在配置 A、B 下各跑一遍并择一）、--skill-override（直接用配置 B）、
        --controls-only / --samples-only（对照与样本分两次跑，共用同一 --out）、
        --limit-pos / --limit-neg（只取前 N 条正例 / 负例）、--budget-fraction（默认 0.05）、
        --model / --effort（透传）、--timeout（默认 900 秒）、--keep-hooks、--keep-projects、
        --no-debug-controls（对照阶段不带 --debug）、--debug-all（样本阶段也带 --debug）、
        --no-auto-memory（关闭嵌套会话的自动记忆，冒烟未验证）、--fresh（清空 --out 下旧记录后重跑）、
        --reparse（不调模型，用 --out 下已存原始输出重算）、--dry-run（只演练准备步骤，不调模型）、--self-test（解析与统计自检）

输出（均在 --out 下）：
  results.json   逐条逐次结果与汇总指标（含 label）
  summary.md     配置表（首行是标签）、应触发召回率、不应触发误触率（各带 Wilson 95% CI）、跨次翻转清单、延迟分布
  context.json   本次运行的配置快照（--reparse 与 --samples-only 的依据）
  label.txt      标签一行（给了 --label 才有）
  runs/          每次调用的原始输出与元数据：<run_id>.stream.jsonl、.stderr.txt、.meta.json

用法：
  python3 -I evals/scripts/run_trigger_eval.py --dry-run --skill-name gl-old --label old
  python3 -I evals/scripts/run_trigger_eval.py --eval-file evals/trigger-evals.json --eval-file evals/heldout-trigger-evals.json --skill-name gl-new --label new --runs 3 --workers 4
  python3 -I evals/scripts/run_trigger_eval.py --samples-only --limit-pos 3 --limit-neg 3 --runs 1 --out <dir>
  python3 -I evals/scripts/run_trigger_eval.py --reparse --out <dir>
  python3 -I evals/scripts/run_trigger_eval.py --self-test

退出码：0 正常；1 参数或环境错误、或没有任何有效的样本运行；2 正向对照未通过。

配置说明（settings 内联 JSON，两种配置只差最后一项）：
  A = {"skillListingBudgetFraction": <fraction>, "disableAllHooks": true}；候选改了名时再加 "skillOverrides": {"<原名>": "off"}
  B = A 加上把候选自己也关掉（"skillOverrides" 里多一项 "<安装名>": "off"），对照必然报错，只用作阴性对照
  默认关闭 hooks 的原因：用户级 hooks 会在嵌套会话里注入记忆上下文（干扰触发判定）并在 Stop 时自动存档会话，
  用 --keep-hooks 可恢复宿主默认行为。对照阶段默认带 --debug，用来抓 skill 加载日志；样本阶段默认不带。

注意（本机 2026-11-26 冒烟实测，Claude Code 2.1.325）：
  - skillOverrides 按技能名屏蔽，不区分来源：把候选自己也关掉时，模型仍可能发出 Skill 调用并拿到报错；
    所以对照必须校验工具结果不是报错，不能只看有没有 tool_use。
  - 候选不改名而本机装有同名用户级技能时，按名字调用加载的是用户级副本，候选拷贝被遮蔽；summary.md 会自动比对两份 SKILL.md 并给出告警。
  - 安装名本身是触发信号的一部分：改名后名字不再带原名的语义，新旧对比两侧须用同一个 --skill-name，也不要与未改名的运行混比。
  - 宿主默认 effort 下，启动到首个工具调用约 110 到 215 秒（几乎全是等首个模型响应），不调用工具的 query 在 240 秒内跑不完，所以默认超时 900 秒。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import dataclasses
import hashlib
import json
import math
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
sys.dont_write_bytecode = True  # 不在仓库里留 __pycache__

import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

RUNNER_VERSION = '0.2.0'
SCHEMA_VERSION = 1
NL = chr(10)

ENV_TO_DROP = ('CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT')
MAX_TURNS = 4
DEFAULT_BUDGET_FRACTION = 0.05
DEFAULT_TIMEOUT_S = 900
DEFAULT_WORKERS = 4
DEFAULT_RUNS = 3
DEFAULT_SKILL_NAME = 'guided-learn'
SKILL_NAME_RE = re.compile(r'^[a-z0-9-]{1,64}$')
DISALLOWED_TOOLS = ['Bash', 'Write', 'Edit', 'WebFetch', 'WebSearch', 'Agent', 'Task', 'Monitor', 'NotebookEdit']
SKILL_TOOL_NAMES = ('Skill', 'SkillTool')
PATH_INPUT_KEYS = ('file_path', 'path', 'notebook_path')
USAGE_KEYS = ('input_tokens', 'output_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens')
PAYLOAD_SKIP_DIRS = {'evals', 'docs', 'tests', 'test', 'node_modules', '__pycache__', '.venv', 'venv'}
PAYLOAD_TOP_FILES = ('SKILL.md', 'LICENSE')
Z95 = 1.959963984540054
_STOP = re.escape(' ' + chr(9) + chr(10) + chr(13) + '"' + "'" + '`<>()[]{};,')
BUDGET_RE = re.compile(r'Skill listing over budget: ([0-9]+) skills?, ([0-9]+) chars? > ([0-9]+) budget')
REFUSAL_RE = re.compile('disabled via skillOverrides|skillOverrides setting|No skill found|not a valid skill|disabled for model invocation', re.I)
_LOG_LOCK = threading.Lock()


@dataclasses.dataclass
class Job:
    run_id: str
    kind: str          # control（正向对照）或 case（评测样本）
    case_id: str
    query: str
    should_trigger: bool
    run_index: int
    config: str        # A 或 B


def log(msg):
    with _LOG_LOCK:
        print('[' + time.strftime('%H:%M:%S') + '] ' + str(msg), flush=True)


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')


def pct(x):
    return 'n/a' if x is None else '{:.1f}%'.format(x * 100)


def wilson_ci(k, n, z=Z95):
    """Wilson score 区间；n 为 0 时返回 (None, None)。"""
    if n <= 0:
        return None, None
    p = k / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def percentile(xs, q):
    """线性插值分位数（等价于 numpy 默认的 type 7）。"""
    if not xs:
        return None
    ys = sorted(xs)
    pos = (len(ys) - 1) * q
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(ys) - 1)
    return ys[lo] + (ys[hi] - ys[lo]) * (pos - lo)


def latency_stats(xs):
    if not xs:
        return {'n': 0}
    return {'n': len(xs), 'min_s': round(min(xs), 2), 'p50_s': round(percentile(xs, 0.5), 2),
            'p90_s': round(percentile(xs, 0.9), 2), 'max_s': round(max(xs), 2), 'mean_s': round(statistics.fmean(xs), 2)}


def positive_controls(name):
    """内置正向对照：显式点名候选技能，必须经 Skill 工具触发成功。"""
    return [
        '用 ' + name + ' 技能带我精读 Attention Is All You Need 这篇论文。',
        '请调用 ' + name + ' skill，以老师的身份带我掌握 CRDT。',
        'Use the ' + name + ' skill to walk me through the Kafka KRaft design doc (KIP-500).',
    ]


def build_settings(skill_name, use_override, keep_hooks, fraction, masked=None):
    """settings 内联 JSON：列表预算、关 hooks（可选）、skillOverrides。masked 是要关掉的原名同名技能；use_override 再把候选自己也关掉（配置 B）。"""
    s = {'skillListingBudgetFraction': fraction}
    if not keep_hooks:
        s['disableAllHooks'] = True
    overrides = {n: 'off' for n in (masked or [])}
    if use_override:
        overrides[skill_name] = 'off'
    if overrides:
        s['skillOverrides'] = overrides
    return s


def config_labels(masked=None):
    """配置 A、B 的人读标签。"""
    base = '列表预算' + (' + skillOverrides 关掉同名技能 ' + '、'.join(masked) if masked else '')
    return {'A': base, 'B': base + ' + 关掉候选本身'}


def check_skill_name(name, what):
    """安装名须为 1 到 64 个小写字母、数字或连字符（agentskills 规范的 name 规则，也才能当目录名）。"""
    if not isinstance(name, str) or not SKILL_NAME_RE.match(name):
        raise SystemExit(what + ' 不合法：' + repr(name) + '（须为 1 到 64 个小写字母、数字或连字符）')
    return name


def infer_repo_root():
    """仓库根：脚本所在目录向上第一个含 SKILL.md 的目录；找不到返回 None。"""
    d = Path(__file__).resolve().parent
    for par in (d,) + tuple(d.parents):
        if (par / 'SKILL.md').is_file():
            return str(par)
    return None


def norm_label(value):
    """标签去首尾空白；空串视为没给。"""
    return value.strip() if isinstance(value, str) and value.strip() else None


def label_slug(label):
    """标签里只留能进目录名的字符；整个标签都进不了目录名时返回空串。"""
    return re.sub(r'[^A-Za-z0-9._-]+', '-', label).strip('-')[:40]


def default_out_dir(label):
    """默认产物目录：<仓库根>/.temp/trigger-eval/<标签>-<时间戳>，标签进不了目录名时用它的哈希前 8 位。"""
    repo = infer_repo_root()
    if not repo:
        raise SystemExit('无法从脚本位置推出仓库根，请用 --out 指定产物目录')
    slug = label_slug(label) if label else ''
    if label and not slug:
        slug = 'label-' + hashlib.sha256(label.encode('utf-8')).hexdigest()[:8]
    return os.path.join(repo, '.temp', 'trigger-eval', (slug + '-' if slug else '') + time.strftime('%Y%m%d-%H%M%S'))


def read_frontmatter(skill_md):
    text = Path(skill_md).read_text(encoding='utf-8')
    if not text.startswith('---'):
        raise SystemExit('SKILL.md 没有 frontmatter：' + str(skill_md))
    end = text.find(NL + '---', 3)
    if end < 0:
        raise SystemExit('SKILL.md frontmatter 没有闭合：' + str(skill_md))
    fm = text[3:end]
    name = re.search(r'^name:[ ]*(.+?)[ ]*$', fm, flags=re.M)
    desc = re.search(r'^description:[ ]*(.+?)[ ]*$', fm, flags=re.M)
    if not name:
        raise SystemExit('SKILL.md frontmatter 缺 name：' + str(skill_md))
    return name.group(1).strip().strip(chr(34) + chr(39)), (desc.group(1).strip() if desc else '')


def resolve_skill_dir(value):
    if value:
        p = Path(value).expanduser().resolve()
    else:
        here = Path(__file__).resolve()
        p = next((par for par in here.parents if (par / 'SKILL.md').is_file()), None)
        if p is None:
            raise SystemExit('找不到候选 skill 目录，请用 --skill-dir 指定')
    if not (p / 'SKILL.md').is_file():
        raise SystemExit('--skill-dir 下没有 SKILL.md：' + str(p))
    return p


def sha256_of(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def installed_copies(name, source_real, root=None):
    """本机其他位置的同名技能，用来区分模型加载的是候选还是别的副本；默认只看 ~/.claude/skills/<name>。"""
    marks, reals = [], []
    p = (Path(root) if root else Path.home() / '.claude' / 'skills') / name
    if p.exists() and os.path.normpath(os.path.realpath(p)) != os.path.normpath(source_real):
        marks.append(str(p))
        reals.append(os.path.realpath(p))
    return marks, reals


def foreign_copy_info(name, source_real, cand_sha, root=None):
    marks, reals = installed_copies(name, source_real, root)
    return [{'path': mk, 'realpath': rl, 'skill_md_sha256': sha256_of(Path(rl) / 'SKILL.md'),
             'identical_to_candidate': sha256_of(Path(rl) / 'SKILL.md') == cand_sha} for mk, rl in zip(marks, reals)]


def shadow_caveats(copies):
    out = []
    for fc in copies:
        same = ('两份 SKILL.md 的 sha256 相同，本次结果可以代表候选内容；' if fc['identical_to_candidate']
                else '其 SKILL.md 与候选不同，结果不能代表候选；')
        out.append('本机装有同名技能 ' + fc['path'] + '（指向 ' + fc['realpath'] + '）。同名时 Skill 调用加载的是这份用户级副本，项目里的候选拷贝被遮蔽'
                   '（见对照证据的「加载副本」列）；' + same + '改版对比前先移走用户级副本，或用 --skill-name 给候选换一个独立安装名。')
    return out


def set_frontmatter_name(skill_md, new_name):
    """把 SKILL.md 拷贝里 frontmatter 的 name 改成 new_name；正文与其余字段不动。返回是否改动。"""
    text = Path(skill_md).read_text(encoding='utf-8')
    end = text.find(NL + '---', 3)
    if not text.startswith('---') or end < 0:
        raise SystemExit('SKILL.md frontmatter 缺失或没有闭合：' + str(skill_md))
    fm, body = text[:end], text[end:]
    new_fm, n = re.subn(r'(?m)^name:[ \t]*.*$', 'name: ' + new_name, fm, count=1)
    if n != 1:
        raise SystemExit('SKILL.md frontmatter 缺 name：' + str(skill_md))
    if new_fm != fm:
        Path(skill_md).write_text(new_fm + body, encoding='utf-8')
    return new_fm != fm


def copy_skill_payload(src, dst, rename_to=None):
    """只拷技能运行所需的文件：SKILL.md、LICENSE 与各资源目录；评测集、文档、点开头的目录一律不拷。rename_to 非空时把拷贝里的 name 改成它。"""
    os.makedirs(dst)
    entries = []
    for entry in sorted(os.listdir(src)):
        if entry.startswith('.'):
            continue
        s = os.path.join(src, entry)
        d = os.path.join(dst, entry)
        if entry in PAYLOAD_TOP_FILES and os.path.isfile(s):
            shutil.copy2(s, d)
            entries.append(entry)
        elif os.path.isdir(s) and entry not in PAYLOAD_SKIP_DIRS:
            shutil.copytree(s, d, ignore=shutil.ignore_patterns('.DS_Store', '__pycache__'))
            entries.append(entry + '/')
    if 'SKILL.md' not in entries:
        shutil.rmtree(dst, ignore_errors=True)
        raise SystemExit('候选目录缺 SKILL.md：' + src)
    if rename_to:
        set_frontmatter_name(os.path.join(dst, 'SKILL.md'), rename_to)
    return entries


def remove_project_dir(projects_dir, proj):
    """只删 --out/projects/ 下名为 p-* 的目录，其余路径一律放过。"""
    if os.path.dirname(os.path.abspath(proj)) != os.path.abspath(projects_dir):
        return
    if not os.path.basename(proj).startswith('p-'):
        return
    shutil.rmtree(proj, ignore_errors=True)


def clean_stale_projects(projects_dir):
    if not os.path.isdir(projects_dir):
        return
    for name in os.listdir(projects_dir):
        remove_project_dir(projects_dir, os.path.join(projects_dir, name))
    try:
        os.rmdir(projects_dir)
    except OSError:
        pass


def child_env():
    return {k: v for k, v in os.environ.items() if k not in ENV_TO_DROP}


def resolve_claude_bin():
    b = shutil.which('claude')
    if not b:
        raise SystemExit('PATH 里找不到 claude CLI；请先安装 Claude Code 或修正 PATH')
    return b


def claude_version(claude_bin, env):
    try:
        p = subprocess.run([claude_bin, '--version'], capture_output=True, text=True, encoding='utf-8',
                           errors='replace', env=env, stdin=subprocess.DEVNULL, timeout=30)
        text = (p.stdout or p.stderr).strip()
        return text.splitlines()[0] if text else 'unknown'
    except Exception as e:  # 版本号只作记录，拿不到不影响评测
        return 'unknown (' + type(e).__name__ + ')'


def build_command(claude_bin, query, settings, debug, extra_args, debug_file=None):
    """--disallowedTools 用等号赋值，避免变长参数把后面的位置参数吞掉。"""
    cmd = [claude_bin, '-p', query,
           '--output-format', 'stream-json', '--verbose',
           '--max-turns', str(MAX_TURNS),
           '--disallowedTools=' + ','.join(DISALLOWED_TOOLS),
           '--settings', json.dumps(settings, ensure_ascii=False),
           '--strict-mcp-config', '--no-session-persistence']
    if debug:
        cmd.append('--debug')
    if debug_file:
        cmd += ['--debug-file', debug_file]
    cmd.extend(extra_args)
    return cmd


def split_json_lines(raw):
    """stream-json 每行一个 JSON 对象；进程退出后整体解析，不丢尾部缓冲。"""
    msgs, bad = [], []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            bad.append(line[:200])
            continue
        if isinstance(obj, dict):
            msgs.append(obj)
    return msgs, bad


def iter_strings(obj):
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            yield cur
        elif isinstance(cur, dict):
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)


def extract_tool_uses(msgs):
    """按出现顺序返回全部 tool_use；同一条 assistant message 拆成多行输出时按 id 去重。"""
    out, seen = [], set()
    for m in msgs:
        if m.get('type') != 'assistant':
            continue
        content = (m.get('message') or {}).get('content')
        if not isinstance(content, list):
            continue
        for c in content:
            if isinstance(c, dict) and c.get('type') == 'tool_use':
                tid = str(c.get('id') or ('noid-' + str(len(out))))
                if tid in seen:
                    continue
                seen.add(tid)
                out.append({'id': tid, 'name': str(c.get('name') or ''),
                            'input': c.get('input') if isinstance(c.get('input'), dict) else {}})
    return out


def tool_results_by_id(msgs):
    out = {}
    for m in msgs:
        if m.get('type') != 'user':
            continue
        content = (m.get('message') or {}).get('content')
        if not isinstance(content, list):
            continue
        for c in content:
            if isinstance(c, dict) and c.get('type') == 'tool_result':
                text = c.get('content')
                if isinstance(text, list):
                    text = NL.join(str(x.get('text', '')) for x in text if isinstance(x, dict))
                if not isinstance(text, str):
                    text = json.dumps(text, ensure_ascii=False)
                out.setdefault(str(c.get('tool_use_id')), []).append(
                    {'is_error': bool(c.get('is_error')), 'text': text[:4000]})
    return out


def skill_key_matches(arg, name):
    a = str(arg).strip()
    return a == name or a.endswith(':' + name) or a.endswith('/' + name)


def norm_path(p):
    return os.path.realpath(os.path.expanduser(str(p)))


def tool_summary(t):
    inp = t['input']
    if t['name'] in SKILL_TOOL_NAMES:
        s = 'Skill(' + str(inp.get('skill', ''))
        return s + ((', args=' + str(inp.get('args'))) if inp.get('args') else '') + ')'
    for k in PATH_INPUT_KEYS + ('pattern',):
        if k in inp:
            return t['name'] + '(' + str(inp[k])[:160] + ')'
    return t['name'] + '(' + json.dumps(inp, ensure_ascii=False)[:120] + ')'


def copy_evidence(init, msgs, name, cand_root, foreign_markers):
    """registered_copies：init 事件登记的同名技能来自哪份副本；loaded_copy：工具结果里出现的 SKILL.md 路径属于哪份副本。"""
    suffix = r'(?=/SKILL[.]md|[{stop}]|$)'
    gen = re.compile((r'(?:~|/)[^{stop}]*?/skills/{name}' + suffix).format(stop=_STOP, name=re.escape(name)))
    frx = [re.compile(re.escape(mk) + suffix.format(stop=_STOP)) for mk in foreign_markers]

    def classify(text):
        found = set()
        for m in gen.finditer(text):
            p = m.group(0)
            norm = os.path.normpath(os.path.expanduser(p)) if p.startswith('~') else os.path.normpath('/' + p.lstrip('/'))
            found.add('candidate' if norm == cand_root or norm.startswith(cand_root + '/') else 'foreign')
        for rx in frx:
            if rx.search(text):
                found.add('foreign')
        return found

    ev = {'init_skills': [], 'registered_copies': [], 'loaded_copy': 'unknown', 'copy_paths': []}
    skills = (init or {}).get('skills')
    if isinstance(skills, list):
        for s in skills:
            if isinstance(s, dict) and skill_key_matches(s.get('name', ''), name):
                p = s.get('path')
                cls = classify(str(p)) if p else set()
                ev['init_skills'].append({'name': s.get('name'), 'path': p, 'copy': sorted(cls)[0] if cls else 'unknown'})
            elif isinstance(s, str) and skill_key_matches(s, name):
                ev['init_skills'].append({'name': s, 'path': None, 'copy': 'unknown'})
    ev['registered_copies'] = sorted({e['copy'] for e in ev['init_skills']})
    found, paths = set(), set()
    for m in msgs:
        t = m.get('type')
        if t == 'user':
            texts = iter_strings((m.get('message') or {}).get('content'))
        elif t not in ('assistant', 'system', 'result'):
            texts = iter_strings(m)
        else:
            continue
        for s in texts:
            if not isinstance(s, str) or not s:
                continue
            cls = classify(s)
            if cls:
                found |= cls
                for mm in gen.finditer(s):
                    paths.add(mm.group(0))
    ev['loaded_copy'] = ('candidate' if found == {'candidate'} else 'foreign' if found == {'foreign'}
                         else 'mixed' if found else 'unknown')
    ev['copy_paths'] = sorted(paths)[:10]
    return ev


def stderr_diagnostics(stderr, debug):
    """从 stderr 与 --debug-file 里只取需要的几行（含 skill 的行里，预算、截断、重复相关的优先），原文不落盘。"""
    diag = {'listing_budget': None, 'lines': [], 'tail': None}
    if not stderr:
        return diag
    m = BUDGET_RE.search(stderr)
    if m:
        diag['listing_budget'] = {'skills': int(m.group(1)), 'chars': int(m.group(2)), 'budget_chars': int(m.group(3))}
    prio, other = [], []
    for ln in stderr.splitlines():
        low = ln.lower()
        if 'skill' in low and ('budget' in low or 'truncat' in low or 'listing' in low or 'duplicate' in low):
            prio.append('[skill] ' + ln.strip()[:240])
        elif 'skill' in low:
            other.append('[skill] ' + ln.strip()[:240])
        elif 'error' in low:
            other.append('[error] ' + ln.strip()[:240])
    keep = prio + other
    diag['lines'] = keep[:300]
    if not debug:
        diag['lines'] = keep[-12:]
        diag['tail'] = stderr[-1500:]
    return diag


def stderr_text_for_file(diag):
    parts = list(diag['lines'])
    if diag.get('tail'):
        parts.append('--- tail ---')
        parts.append(diag['tail'])
    return NL.join(parts)


def parse_ts(ts):
    # stream-json 的 timestamp（UTC ISO）转 epoch 秒；解析不了返回 None
    for fmt in ('%Y-%m-%dT%H:%M:%S.%fZ', '%Y-%m-%dT%H:%M:%SZ'):
        try:
            return datetime.strptime(str(ts), fmt).replace(tzinfo=timezone.utc).timestamp()
        except (ValueError, TypeError):
            continue
    return None


def rel_s(ts, t_start):
    if ts is None or not t_start:
        return None
    return round(ts - t_start, 2)


def analyse(raw, name, cand_root, cand_skill_file, foreign_markers, foreign_real, rc, timed_out, stderr_text, debug, t_start=None):
    """判定一次调用是否触发：Skill 工具调用了候选记 via_skill_tool；Read 了候选 SKILL.md 记 fallback_read。"""
    msgs, bad = split_json_lines(raw)
    init = next((m for m in msgs if m.get('type') == 'system' and m.get('subtype') == 'init'), None)
    result = next((m for m in reversed(msgs) if m.get('type') == 'result'), None)
    tus = extract_tool_uses(msgs)
    trs = tool_results_by_id(msgs)
    cand_real = norm_path(cand_skill_file)
    cand_dir = os.path.dirname(cand_real)
    matched, others = [], []
    for t in tus:
        if t['name'] in SKILL_TOOL_NAMES:
            (matched if skill_key_matches(t['input'].get('skill', ''), name) else others).append(t)
    reads = [norm_path(t['input'][k]) for t in tus if t['name'] == 'Read' for k in PATH_INPUT_KEYS if t['input'].get(k)]
    fallback_read = cand_real in reads
    foreign_roots = sorted({norm_path(m) for m in foreign_markers} | {norm_path(f) for f in foreign_real})
    foreign_read = any(p == f or p.startswith(f + os.sep) for p in reads for f in foreign_roots)
    cand_ref_read = any(p.startswith(cand_dir + os.sep) for p in reads) and not fallback_read
    skill_call_error = False
    for t in matched:
        rs = trs.get(t['id']) or []
        if any(r['is_error'] for r in rs) or any(REFUSAL_RE.search(r['text']) for r in rs):
            skill_call_error = True
    skill_call_seen = bool(matched)
    if result is None:
        status = 'timeout' if timed_out else 'cli_error'
    else:
        status = 'ok' if result.get('subtype') in ('success', 'error_max_turns') else 'api_error'
    if skill_call_seen or fallback_read:
        triggered = True  # 触发与否看模型的调用决定；调用本身报错另记 skill_call_error
    else:
        triggered = False if status == 'ok' else None
    usage = (result or {}).get('usage') or {}
    model = (init or {}).get('model') or ','.join(((result or {}).get('modelUsage') or {}).keys())
    ev = copy_evidence(init, msgs, name, cand_root, foreign_markers)
    skills = (init or {}).get('skills')
    diag = stderr_diagnostics(stderr_text, debug)
    assistants = [m for m in msgs if m.get('type') == 'assistant']

    def _tool_ts(pred):
        for m in assistants:
            for c in (m.get('message') or {}).get('content') or []:
                if isinstance(c, dict) and c.get('type') == 'tool_use' and pred(c):
                    return parse_ts(m.get('timestamp'))
        return None

    tool_ts = _tool_ts(lambda c: True)
    skill_ts = _tool_ts(lambda c: c.get('name') in SKILL_TOOL_NAMES
                        and skill_key_matches((c.get('input') or {}).get('skill', ''), name))
    thinking_ms = sum(m.get('thinking_duration_ms') or 0 for m in assistants)
    tools_init = (init or {}).get('tools')
    tools_init = [str(x) for x in tools_init] if isinstance(tools_init, list) else None
    mem_paths = (init or {}).get('memory_paths')
    mem_paths = {str(k): str(v) for k, v in mem_paths.items()} if isinstance(mem_paths, dict) else None
    mcp_init = [str(x.get('name') if isinstance(x, dict) else x) for x in ((init or {}).get('mcp_servers') or [])]
    return {
        'first_tool': tus[0]['name'] if tus else None,
        'tools': [t['name'] for t in tus],
        'tool_detail': [tool_summary(t) for t in tus][:14],
        'other_skills': sorted({str(t['input'].get('skill', '')) for t in others}),
        'skill_call_seen': skill_call_seen, 'skill_call_error': skill_call_error,
        'skill_tool_ok': skill_call_seen and not skill_call_error,
        'via_skill_tool': skill_call_seen, 'fallback_read': fallback_read,
        'cand_ref_read': cand_ref_read, 'foreign_read': foreign_read,
        'triggered': triggered,
        'status': status, 'subtype': (result or {}).get('subtype'), 'is_error': (result or {}).get('is_error'),
        'num_turns': (result or {}).get('num_turns'), 'duration_ms': (result or {}).get('duration_ms'),
        'total_cost_usd': (result or {}).get('total_cost_usd'),
        'usage': {k: usage.get(k) for k in USAGE_KEYS} if result else None,
        'model': model or None,
        'permission_denials': len((result or {}).get('permission_denials') or []) if result else None,
        'final_text': (str((result or {}).get('result') or '')[:400]) or None,
        'n_skills_in_init': len(skills) if isinstance(skills, list) else None,
        'registered_copies': ev['registered_copies'], 'init_skills': ev['init_skills'],
        'loaded_copy': ev['loaded_copy'], 'copy_paths': ev['copy_paths'],
        'listing_budget': diag['listing_budget'],
        'unparsed_lines': len(bad), 'unparsed_samples': bad[:3],
        'first_tool_at_s': rel_s(tool_ts, t_start), 'skill_call_at_s': rel_s(skill_ts, t_start),
        'thinking_ms_total': thinking_ms or None,
        'tools_in_init': tools_init,
        'disallowed_still_visible': [t for t in DISALLOWED_TOOLS if tools_init and t in tools_init],
        'memory_paths': mem_paths, 'mcp_servers': mcp_init, 'permission_mode': (init or {}).get('permissionMode'),
    }


def outcome_symbol(rec):
    if rec['via_skill_tool']:
        return 'S' + ('!' if rec['skill_call_error'] else '')
    if rec['fallback_read']:
        return 'R'
    if rec['triggered'] is False:
        return '-'
    return '?'


def write_text(path, text):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(tmp, path)


def write_json(path, obj):
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=1))


def redact_command(cmd, query):
    c = list(cmd)
    if query in c:
        c[c.index(query)] = '<query>'
    return c


def run_job(rt, ctx, job):
    """一次调用：独立 project 目录 + 候选拷贝，跑完即清理；原始输出与元数据落到 runs/。"""
    projects_dir = rt['projects_dir']
    os.makedirs(projects_dir, exist_ok=True)
    proj = os.path.join(projects_dir, 'p-' + uuid.uuid4().hex[:12])
    cand_dir = os.path.join(proj, '.claude', 'skills', ctx['skill']['name'])
    copy_skill_payload(ctx['skill']['source_dir'], cand_dir, ctx['skill']['name'] if ctx['skill'].get('renamed') else None)
    proj_real, cand_skill_file = os.path.realpath(proj), os.path.join(cand_dir, 'SKILL.md')
    debug = rt['debug_all'] or (bool(rt['debug_controls']) and job.kind == 'control')
    dbg_path = os.path.join(rt['runs_dir'], job.run_id + '.debug.log')
    cmd = build_command(rt['claude_bin'], job.query, ctx['settings'][job.config], debug, ctx['invocation']['extra_args'],
                        dbg_path if debug else None)
    out, err, rc, timed_out = '', '', None, False
    started, t_start, t0 = time.strftime('%Y-%m-%d %H:%M:%S'), time.time(), time.monotonic()
    try:
        try:
            proc = subprocess.Popen(cmd, cwd=proj, env=rt['env'], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')
            try:
                out, err = proc.communicate(timeout=rt['timeout'])
            except subprocess.TimeoutExpired:
                timed_out = True
                proc.kill()
                try:
                    out, err = proc.communicate(timeout=30)
                except subprocess.TimeoutExpired:
                    out, err = '', ''
            rc = proc.returncode
        except OSError as e:
            err, rc = '无法启动 claude：' + str(e), -1
    finally:
        if not rt['keep_projects']:
            remove_project_dir(projects_dir, proj)
    out, err = out or '', err or ''
    stderr_out_bytes = len(err)
    dbg_found = False
    if debug and os.path.isfile(dbg_path):
        dbg_found = True
        try:
            dbg = Path(dbg_path).read_text(encoding='utf-8', errors='replace')
        except OSError:
            dbg = ''
        try:
            os.remove(dbg_path)
        except OSError:
            pass
        latest = os.path.join(rt['runs_dir'], 'latest')  # CLI 写 --debug-file 时会留一个指向它的 latest 软链
        try:
            if os.path.islink(latest) and os.path.realpath(latest) == os.path.realpath(dbg_path):
                os.remove(latest)
        except OSError:
            pass
        if dbg:
            err = err + NL + dbg
    rec = analyse(out, ctx['skill']['name'], proj_real, cand_skill_file, ctx['foreign_markers'], ctx['foreign_real'],
                  rc, timed_out, err, debug, t_start)
    rec.update(dataclasses.asdict(job))
    rec.update(elapsed_s=round(time.monotonic() - t0, 2), rc=rc, timed_out=timed_out, debug=debug, started_at=started,
               t_start=t_start, t_end=time.time(), command=redact_command(cmd, job.query),
               stderr_out_bytes=stderr_out_bytes, debug_file_found=dbg_found, diag_text_lines=len(err.splitlines()))
    base = os.path.join(rt['runs_dir'], job.run_id)
    os.makedirs(rt['runs_dir'], exist_ok=True)
    write_text(base + '.stream.jsonl', out)
    write_text(base + '.stderr.txt', stderr_text_for_file(stderr_diagnostics(err, debug)))
    write_json(base + '.meta.json', {'job': dataclasses.asdict(job), 'rc': rc, 'timed_out': timed_out, 'debug': debug,
                                     'elapsed_s': rec['elapsed_s'], 'started_at': started, 't_start': t_start,
                                     't_end': rec['t_end'], 'cand_root': proj_real, 'cand_skill_file': cand_skill_file,
                                     'command': rec['command'], 'stderr_out_bytes': stderr_out_bytes,
                                     'debug_file_found': dbg_found, 'diag_text_lines': rec['diag_text_lines']})
    return rec


def run_jobs(rt, ctx, jobs, label):
    if not jobs:
        return []
    workers = max(1, min(rt['workers'], len(jobs)))
    records = []
    log('开始' + label + '：' + str(len(jobs)) + ' 次调用，并发 ' + str(workers))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(run_job, rt, ctx, job): job for job in jobs}
        done = 0
        for fut in concurrent.futures.as_completed(futs):
            job = futs[fut]
            try:
                rec = fut.result()
            except Exception as e:  # 单次调用的意外异常不应拖垮整批
                log('运行异常 ' + job.case_id + '#' + str(job.run_index + 1) + '：' + type(e).__name__ + ': ' + str(e))
                continue
            done += 1
            records.append(rec)
            log('[' + str(done) + '/' + str(len(jobs)) + '] ' + job.config + ' ' + job.case_id + '#' + str(job.run_index + 1)
                + ' 触发=' + outcome_symbol(rec) + ' 首工具=' + str(rec['first_tool']) + ' 轮次=' + str(rec['num_turns'])
                + ' 耗时=' + '{:.1f}'.format(rec['elapsed_s']) + 's 状态=' + rec['status']
                + ' 登记副本=' + ','.join(rec['registered_copies']) + ' 加载副本=' + rec['loaded_copy'])
    return records


def load_existing(runs_dir, ctx):
    """从 runs/ 重建记录（原始输出重新解析，判定逻辑修过也能复用，不必再调模型）。"""
    recs = []
    if not os.path.isdir(runs_dir):
        return recs
    for fn in sorted(os.listdir(runs_dir)):
        if not fn.endswith('.meta.json'):
            continue
        base = os.path.join(runs_dir, fn[:-len('.meta.json')])
        try:
            meta = json.loads(Path(runs_dir, fn).read_text(encoding='utf-8'))
            stream = Path(base + '.stream.jsonl').read_text(encoding='utf-8', errors='replace')
            err_text = Path(base + '.stderr.txt').read_text(encoding='utf-8', errors='replace')
        except Exception as e:
            log('跳过无法读取的运行记录 ' + fn + '：' + type(e).__name__)
            continue
        rec = analyse(stream, ctx['skill']['name'], meta['cand_root'], meta['cand_skill_file'],
                      ctx['foreign_markers'], ctx['foreign_real'], meta['rc'], meta['timed_out'], err_text, meta['debug'], meta['t_start'])
        rec.update(meta['job'])
        rec.update({k: meta.get(k) for k in ('elapsed_s', 'rc', 'timed_out', 'debug', 'started_at', 't_start', 't_end', 'command',
                                             'stderr_out_bytes', 'debug_file_found', 'diag_text_lines')})
        recs.append(rec)
    return recs


def control_stats(records):
    out = {}
    for cfg in sorted({r['config'] for r in records if r['kind'] == 'control'}):
        rs = [r for r in records if r['kind'] == 'control' and r['config'] == cfg]
        out[cfg] = {'n': len(rs),
                    'skill_tool_ok': sum(1 for r in rs if r['skill_tool_ok']),
                    'skill_call_error': sum(1 for r in rs if r['skill_call_seen'] and r['skill_call_error']),
                    'fallback_read_only': sum(1 for r in rs if r['fallback_read'] and not r['skill_call_seen']),
                    'not_triggered': sum(1 for r in rs if r['triggered'] is False),
                    'invalid': sum(1 for r in rs if r['triggered'] is None)}
        out[cfg]['passed'] = bool(rs) and all(r['skill_tool_ok'] for r in rs)
    return out


def pick_adopted(stats, modes):
    """对照都过时优先 B（不受用户级同名技能干扰）；都不过返回 None。"""
    if modes['compare'] or modes['samples_only']:
        order = ['B', 'A']
    else:
        order = ['B'] if modes['skill_override'] else ['A']
    for cfg in order:
        if stats.get(cfg, {}).get('passed'):
            return cfg
    return None


def rate(runs, key='triggered'):
    valid = [r for r in runs if r['triggered'] is not None]
    k = sum(1 for r in valid if r[key])
    lo, hi = wilson_ci(k, len(valid))
    return {'k': k, 'n': len(valid), 'invalid': len(runs) - len(valid),
            'rate': (k / len(valid)) if valid else None, 'ci95_lo': lo, 'ci95_hi': hi}


def stage_timing(records, kind):
    rs = [r for r in records if r['kind'] == kind]
    if not rs:
        return None
    wall = max(r['t_end'] for r in rs) - min(r['t_start'] for r in rs)
    return {'calls': len(rs), 'wall_s': round(wall, 1), 'calls_per_min': round(len(rs) / wall * 60, 2) if wall > 0 else None}


def compute_metrics(cases):
    pos = [r for c in cases if c['should_trigger'] for r in c['runs']]
    neg = [r for c in cases if not c['should_trigger'] for r in c['runs']]
    allr = pos + neg
    return {
        'unit': '单次调用；同一条 case 的多次调用并不独立，区间偏窄，仅供参考',
        'recall': rate(pos), 'false_trigger': rate(neg),
        'recall_skill_tool_only': rate(pos, 'via_skill_tool'),
        'false_trigger_skill_tool_only': rate(neg, 'via_skill_tool'),
        'flips': [{'case_id': c['case_id'], 'query': c['query'], 'outcomes': c['outcomes']} for c in cases if c['flipped']],
        'timeouts': sum(1 for r in allr if r['timed_out']),
        'invalid_runs': sum(1 for r in allr if r['triggered'] is None),
        'skill_call_errors': sum(1 for r in allr if r['skill_call_seen'] and r['skill_call_error']),
        'fallback_read_runs': sum(1 for r in allr if r['fallback_read']),
        'latency_ok': latency_stats([r['elapsed_s'] for r in allr if r['status'] == 'ok']),
        'latency_triggered': latency_stats([r['elapsed_s'] for r in allr if r['triggered'] is True]),
        'latency_not_triggered': latency_stats([r['elapsed_s'] for r in allr if r['triggered'] is False]),
        'first_tool_at_s': latency_stats([r['first_tool_at_s'] for r in allr if r.get('first_tool_at_s') is not None]),
        'skill_call_at_s': latency_stats([r['skill_call_at_s'] for r in allr if r.get('skill_call_at_s') is not None]),
        'thinking_s': latency_stats([r['thinking_ms_total'] / 1000 for r in allr if r.get('thinking_ms_total')]),
        'total_cost_usd': round(sum(r['total_cost_usd'] or 0 for r in allr), 4),
        'num_turns_hist': {str(n): sum(1 for r in allr if r['num_turns'] == n)
                           for n in sorted({r['num_turns'] for r in allr if r['num_turns'] is not None})},
    }


def assemble(ctx, records):
    if 'foreign_copies' not in ctx:
        ctx['foreign_copies'] = foreign_copy_info(ctx['skill']['name'], ctx['skill']['source_realpath'], ctx['skill']['skill_md_sha256'])
        ctx.setdefault('caveats', []).extend(shadow_caveats(ctx['foreign_copies']))
        ctx['caveats'].extend(renamed_caveats(ctx))
    stats = control_stats(records)
    by_case = {}
    for r in records:
        if r['kind'] == 'case':
            by_case.setdefault(r['case_id'], []).append(r)
    cases = []
    for c in ctx['selection']['cases']:
        rs = sorted(by_case.get(c['case_id'], []), key=lambda r: r['run_index'])
        outcomes = [r['triggered'] for r in rs]
        valid = [o for o in outcomes if o is not None]
        entry = dict(c)
        entry.update(runs=rs, outcomes=outcomes, n_valid=len(valid), n_triggered=sum(1 for o in valid if o),
                     n_skill_tool=sum(1 for r in rs if r['via_skill_tool']),
                     n_fallback_read_only=sum(1 for r in rs if r['fallback_read'] and not r['via_skill_tool']),
                     flipped=len(set(valid)) > 1)
        cases.append(entry)
    controls = [r for r in records if r['kind'] == 'control']
    return {'schema_version': SCHEMA_VERSION, 'runner_version': RUNNER_VERSION, 'generated_at': now_iso(),
            'context': ctx, 'adopted': pick_adopted(stats, ctx['modes']),
            'controls': {'queries': ctx['controls']['queries'], 'stats': stats, 'runs': controls},
            'cases': cases, 'metrics': compute_metrics(cases),
            'stage_timing': {'controls': stage_timing(controls, 'control'), 'cases': stage_timing(records, 'case')},
            'models': sorted({r['model'] for r in records if r.get('model')}),
            'label': ctx.get('label'), 'caveats': list(ctx.get('caveats', []))}


def fmt_rate(r):
    if not r or not r['n']:
        return 'n/a'
    return '{}/{} = {}（Wilson 95% CI {} 到 {}）'.format(r['k'], r['n'], pct(r['rate']), pct(r['ci95_lo']), pct(r['ci95_hi']))


def fmt_lat(s, key):
    return 'n/a' if not s or not s.get('n') else str(s.get(key))


def md_cell(x, width=None):
    text = str(x if x is not None else '').replace('|', '/').replace(NL, ' ')
    return text if width is None or len(text) <= width else text[:width] + '...'


def render_summary(res):
    ctx, m, cs = res['context'], res['metrics'], res['controls']
    inv, st, adopted, name = ctx['invocation'], ctx['settings'], res['adopted'], ctx['skill']['name']
    lat, tim = m['latency_ok'], res['stage_timing']
    runs_all = cs['runs'] + [x for c in res['cases'] for x in c['runs']]
    r = []
    r.append('# ' + name + ' 触发评测结果')
    r.append('')
    r.append('生成时间 ' + res['generated_at'] + '；runner ' + RUNNER_VERSION + '；Claude Code ' + ctx['host']['claude_version']
             + '；模型 ' + (', '.join(res['models']) or '未记录') + '；样本每条 ' + str(inv['runs']) + ' 次，并发 ' + str(inv['workers']) + '。')
    r.append('')
    if adopted:
        s = cs['stats'].get(adopted, {})
        r.append('结论：正向对照 ' + str(s.get('skill_tool_ok', 0)) + '/' + str(s.get('n', 0)) + ' 经 Skill 工具触发成功，评测有效，样本使用配置 '
                 + adopted + '。应触发召回率 ' + fmt_rate(m['recall']) + '；不应触发误触率 ' + fmt_rate(m['false_trigger']) + '；跨次翻转 '
                 + str(len(m['flips'])) + ' 条；单次耗时中位数 ' + fmt_lat(lat, 'p50_s') + ' s（p90 ' + fmt_lat(lat, 'p90_s') + ' s，n='
                 + str(lat.get('n', 0)) + '）；超时 ' + str(m['timeouts']) + ' 次，无效 ' + str(m['invalid_runs']) + ' 次。')
    else:
        r.append('结论：正向对照未通过，评测无效，本次结果不能当基线使用；逐次诊断见「正向对照」。')
    if adopted and m['false_trigger']['n'] == 0 and m['false_trigger']['invalid']:
        r.append('告警：不应触发的调用全部无效（' + str(m['false_trigger']['invalid']) + ' 次撞 ' + str(inv['timeout_s'])
                 + ' 秒超时且没有任何工具调用），误触率这一轮量不出来。')
    if adopted and m['recall']['n'] == 0 and m['recall']['invalid']:
        r.append('告警：应触发的调用全部无效（' + str(m['recall']['invalid']) + ' 次撞 ' + str(inv['timeout_s']) + ' 秒超时且没有任何工具调用），召回率这一轮量不出来。')
    r.append('')
    if res.get('label'):
        r.append('标签：' + res['label'] + '。')
        r.append('')
    r.append('## 配置')
    r.append('')
    r.append('| 项 | 值 |')
    r.append('| --- | --- |')
    sk = ctx['skill']
    budget_chars = int(200000 * 4 * st['budget_fraction'])
    masked, masked_copies = ctx.get('masked_skills', []), ctx.get('masked_copies') or {}
    cfg_rows = [
        ('标签', res.get('label') or '无'),
        ('候选来源', sk['source_dir'] + (' @ ' + sk['source_git_head'][:12] if sk.get('source_git_head') else '') + '；SKILL.md sha256 ' + sk['skill_md_sha256'][:12] + '；description ' + str(sk['description_chars']) + ' 字符 / ' + str(sk['description_bytes']) + ' 字节'),
        ('候选安装形态', '<project>/.claude/skills/' + name + '/（每次调用一个独立的 p-<uuid> project 目录，只拷 SKILL.md、LICENSE 与资源目录，跑完即删）'
         + ('；安装名 ' + name + '，frontmatter 原名 ' + sk['source_name'] + '，拷贝时同步改名' if sk.get('renamed') else '；未改名，安装名即 frontmatter 原名')),
        ('其他位置的同名技能', '；'.join(fc['path'] + '（指向 ' + fc['realpath'] + '，SKILL.md '
                                       + ('与候选相同' if fc['identical_to_candidate'] else '与候选不同') + '）'
                                       for fc in ctx.get('foreign_copies', [])) or '无'),
        ('skillOverrides 关掉的技能', '；'.join(
            n + '（' + ('、'.join(fc['path'] + '，指向 ' + fc['realpath'] + '，SKILL.md ' + ('与候选相同' if fc['identical_to_candidate'] else '与候选不同')
                        for fc in masked_copies.get(n, [])) or '~/.claude/skills 下没有这个副本') + '）'
            for n in masked) or '无'),
        ('列表预算', 'skillListingBudgetFraction=' + str(st['budget_fraction']) + '（CLI 按 200000 × 4 × 比例计，约 ' + str(budget_chars) + ' 字符）'),
        ('hooks', '宿主默认（--keep-hooks）' if st['keep_hooks'] else '已关闭（disableAllHooks）'),
        ('自动记忆（init.memory_paths）', '、'.join(sorted({v for x in runs_all for v in (x.get('memory_paths') or {}).values()})) or '无'),
        ('MCP servers（init.mcp_servers）', '、'.join(sorted({n for x in runs_all for n in (x.get('mcp_servers') or [])})) or '无'),
        ('模型可见工具数（init.tools）', str(len(runs_all[0]['tools_in_init'])) if runs_all and runs_all[0].get('tools_in_init') else '未记录'),
        ('判定方式', '--max-turns ' + str(inv['max_turns']) + '；进程退出后解析全部 tool_use：Skill 工具调用候选记触发；Read 候选 SKILL.md 也记触发并标注 fallback_read'),
        ('禁用的工具', ', '.join(inv['disallowed_tools'])),
        ('输出格式', inv['output_format']),
        ('单次超时', str(inv['timeout_s']) + ' 秒'),
        ('移除的环境变量', ', '.join(inv['env_removed'])),
        ('--debug', '对照' + ('开' if any(x.get('debug') for x in cs['runs']) else '关') + '；样本'
         + ('开' if any(x.get('debug') for c in res['cases'] for x in c['runs']) else '关') + '（只落抽取后的行，原文即删）'),
        ('settings A', json.dumps(st['A'], ensure_ascii=False)),
        ('settings B', json.dumps(st['B'], ensure_ascii=False)),
    ]
    for k, v in cfg_rows:
        r.append('| ' + k + ' | ' + md_cell(v) + ' |')
    r.append('')
    r.append('## 正向对照')
    r.append('')
    r.append('对照 query 显式点名候选技能，必须经 Skill 工具调用且工具结果不是报错才算通过；fallback_read 不算。')
    r.append('')
    r.append('| 配置 | 经 Skill 触发成功 | Skill 调用报错 | 仅 fallback_read | 未触发 | 无效 | 判定 |')
    r.append('| --- | --- | --- | --- | --- | --- | --- |')
    for cfg in sorted(cs['stats']):
        s = cs['stats'][cfg]
        r.append('| ' + ' | '.join([cfg + '（' + config_labels(masked).get(cfg, '') + '）', str(s['skill_tool_ok']) + '/' + str(s['n']),
                                     str(s['skill_call_error']), str(s['fallback_read_only']), str(s['not_triggered']),
                                     str(s['invalid']), '通过，采用' if adopted == cfg else ('通过' if s['passed'] else '未通过')]) + ' |')
    if not cs['stats']:
        r.append('| （本次未运行对照） | | | | | | |')
    r.append('')
    r.append('| 配置 | 对照 | 结果 | 工具序列 | 耗时 s | 状态 | 登记的副本（init.skills） | 加载副本 | 列表预算（技能数 / 字符 / 预算字符） |')
    r.append('| --- | --- | --- | --- | --- | --- | --- | --- | --- |')
    for run in cs['runs']:
        lb = run['listing_budget']
        r.append('| ' + ' | '.join([run['config'], run['case_id'], outcome_symbol(run) + ('（fallback_read）' if run['fallback_read'] else ''),
                                    md_cell(','.join(run['tools']) or '无', 120), str(run['elapsed_s']), run['status'],
                                    md_cell(','.join(run['registered_copies']) or '未登记', 160), run['loaded_copy'],
                                    ('{}/{} > {}'.format(lb['skills'], lb['chars'], lb['budget_chars'])) if lb else '无日志']) + ' |')
    r.append('')
    r.append('## 指标')
    r.append('')
    r.append('| 指标 | 主口径（Skill 工具或 fallback_read） | 仅计 Skill 工具 |')
    r.append('| --- | --- | --- |')
    r.append('| 应触发召回率 | ' + fmt_rate(m['recall']) + ' | ' + fmt_rate(m['recall_skill_tool_only']) + ' |')
    r.append('| 不应触发误触率 | ' + fmt_rate(m['false_trigger']) + ' | ' + fmt_rate(m['false_trigger_skill_tool_only']) + ' |')
    r.append('')
    r.append('统计' + m['unit'] + '。无效运行（超时且无任何工具调用、CLI 或 API 报错）不计入分母，单独列在「无效运行与告警」。')
    for label, rr in (('应触发召回率', m['recall']), ('不应触发误触率', m['false_trigger'])):
        if rr['n'] == 0 and rr['invalid']:
            r.append('')
            r.append('告警：' + label + '不可测，' + str(rr['invalid']) + ' 次调用全部无效。先调大 --timeout，或用 --effort 降低思考量，再重跑这一侧。')
        elif rr['invalid']:
            r.append('')
            r.append('注意：' + label + '另有 ' + str(rr['invalid']) + ' 次无效调用未计入。')
    r.append('')
    r.append('## 跨次翻转清单')
    r.append('')
    if inv['runs'] < 2:
        r.append('每条只跑 ' + str(inv['runs']) + ' 次，无法判定跨次翻转。')
    elif not m['flips']:
        r.append('没有跨次结果不一致的 case。')
    else:
        r.append('| case | 查询 | 逐次结果 |')
        r.append('| --- | --- | --- |')
        for f in m['flips']:
            r.append('| ' + f['case_id'] + ' | ' + md_cell(f['query'], 80) + ' | ' + ' / '.join(str(o) for o in f['outcomes']) + ' |')
    r.append('')
    r.append('## 与预期不符的 case')
    r.append('')
    wrong = [c for c in res['cases'] if c['n_valid'] and (c['n_triggered'] * 2 > c['n_valid']) != c['should_trigger']]
    if not wrong:
        r.append('没有。')
    else:
        r.append('| case | 应触发 | 逐次结果 | 工具序列（第一次） |')
        r.append('| --- | --- | --- | --- |')
        for c in wrong:
            r.append('| ' + c['case_id'] + ' | ' + str(c['should_trigger']) + ' | ' + ' / '.join(str(o) for o in c['outcomes']) + ' | '
                     + md_cell(','.join(c['runs'][0]['tools']) or '无', 120) + ' |')
    r.append('')
    r.append('## 延迟分布')
    r.append('')
    r.append('| 口径 | n | min s | p50 s | p90 s | max s | mean s |')
    r.append('| --- | --- | --- | --- | --- | --- | --- |')
    for label, s in (('状态 ok 的全部调用', lat), ('触发的调用', m['latency_triggered']), ('未触发的调用', m['latency_not_triggered'])):
        r.append('| ' + ' | '.join([label, str(s.get('n', 0)), fmt_lat(s, 'min_s'), fmt_lat(s, 'p50_s'), fmt_lat(s, 'p90_s'), fmt_lat(s, 'max_s'), fmt_lat(s, 'mean_s')]) + ' |')
    r.append('')
    for label, key in (('对照阶段', 'controls'), ('样本阶段', 'cases')):
        t = tim.get(key)
        if t:
            r.append(label + '实测：' + str(t['calls']) + ' 次调用用时 ' + str(t['wall_s']) + ' s，吞吐 ' + str(t['calls_per_min']) + ' 次/分钟（并发 ' + str(inv['workers']) + '）。')
    turns = '、'.join(k + ' 轮 ' + str(v) + ' 次' for k, v in m['num_turns_hist'].items())
    r.append('num_turns 分布：' + (turns or '无') + '。')
    r.append('耗时构成：从启动到首个工具调用中位数 ' + fmt_lat(m['first_tool_at_s'], 'p50_s') + ' s（n=' + str(m['first_tool_at_s'].get('n', 0))
             + '），到 Skill 调用中位数 ' + fmt_lat(m['skill_call_at_s'], 'p50_s') + ' s（n=' + str(m['skill_call_at_s'].get('n', 0))
             + '），assistant 消息自报的思考时长中位数 ' + fmt_lat(m['thinking_s'], 'p50_s') + ' s（n=' + str(m['thinking_s'].get('n', 0)) + '，不含尚未输出消息的思考）。撞 '
             + str(inv['timeout_s']) + ' 秒超时的调用，耗时是截尾值，不代表真实用时。')
    r.append('模型可见工具（init.tools）里仍在的被禁工具：'
             + (', '.join(sorted({t for x in runs_all for t in (x.get('disallowed_still_visible') or [])})) or '无') + '。')
    r.append('')
    r.append('## 逐条结果')
    r.append('')
    r.append('S 表示经 Skill 工具触发（带 ! 表示调用报错），R 表示只 Read 了候选 SKILL.md（fallback_read），- 表示未触发，? 表示无效。')
    r.append('')
    r.append('| case | 应触发 | 逐次结果 | 逐次耗时 s | 逐次首个工具 | 查询 |')
    r.append('| --- | --- | --- | --- | --- | --- |')
    listed = [c for c in res['cases'] if c['runs']] or res['cases']
    for c in listed:
        r.append('| ' + ' | '.join([c['case_id'], str(c['should_trigger']),
                                    ' '.join(outcome_symbol(x) for x in c['runs']) or '未运行',
                                    ' '.join(str(x['elapsed_s']) for x in c['runs']),
                                    ' '.join(str(x['first_tool']) for x in c['runs']), md_cell(c['query'], 90)]) + ' |')
    r.append('')
    r.append('## 无效运行与告警')
    r.append('')
    notes = []
    all_runs = cs['runs'] + [x for c in res['cases'] for x in c['runs']]
    for x in all_runs:
        if x['triggered'] is None:
            notes.append('- 无效：' + x['config'] + ' ' + x['case_id'] + ' 第 ' + str(x['run_index'] + 1) + ' 次，状态 ' + x['status'] + '，rc=' + str(x['rc'])
                         + '，工具序列 ' + (','.join(x['tools']) or '无'))
        if x['skill_call_seen'] and x['skill_call_error']:
            notes.append('- Skill 调用报错：' + x['config'] + ' ' + x['case_id'] + ' 第 ' + str(x['run_index'] + 1) + ' 次，见 runs/ 下对应 stream')
        if x['unparsed_lines']:
            notes.append('- 输出里有 ' + str(x['unparsed_lines']) + ' 行不是 JSON：' + x['case_id'] + ' 第 ' + str(x['run_index'] + 1) + ' 次')
    notes.extend('- ' + c for c in res['caveats'])
    r.extend(notes or ['没有。'])
    r.append('')
    r.append('## 成本')
    r.append('')
    r.append('样本阶段 total_cost_usd 合计 ' + str(m['total_cost_usd']) + '（CLI 自报，仅供参考）。')
    r.append('')
    return NL.join(r)


def extra_args(args):
    out = []
    if args.model:
        out += ['--model', args.model]
    if args.effort:
        out += ['--effort', args.effort]
    return out


def load_cases(args):
    cases = []
    for path in args.eval_file or []:
        p = Path(path)
        if not p.is_file():
            raise SystemExit('评测集文件不存在：' + str(p))
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
        except json.JSONDecodeError as e:
            raise SystemExit('评测集不是合法 JSON：' + str(p) + '：' + str(e))
        if not isinstance(data, list):
            raise SystemExit('评测集顶层应为数组：' + str(p))
        taken = {'pos': 0, 'neg': 0}
        for idx, item in enumerate(data):
            ok = isinstance(item, dict) and isinstance(item.get('query'), str) and isinstance(item.get('should_trigger'), bool)
            if not ok:
                raise SystemExit('评测集第 ' + str(idx) + ' 条缺 query 或 should_trigger（须为布尔）：' + str(p))
            kind = 'pos' if item['should_trigger'] else 'neg'
            limit = args.limit_pos if kind == 'pos' else args.limit_neg
            if limit is not None and taken[kind] >= limit:
                continue
            taken[kind] += 1
            cases.append({'case_id': p.stem + '#' + format(idx, '02d'), 'source': p.name, 'index': idx,
                          'query': item['query'], 'should_trigger': item['should_trigger'], 'tag': item.get('tag')})
    return cases


def selection(args):
    return {'eval_files': [os.path.abspath(p) for p in (args.eval_file or [])], 'limit_pos': args.limit_pos,
            'limit_neg': args.limit_neg, 'cases': load_cases(args)}


def modes(args):
    return {'compare': args.compare_settings, 'skill_override': args.skill_override,
            'controls_only': args.controls_only, 'samples_only': args.samples_only}


def masked_copy_info(masked, source_real, cand_sha):
    """被 skillOverrides 关掉的每个原名技能，本机 ~/.claude/skills 下有没有副本、与候选是否相同。"""
    return {n: foreign_copy_info(n, source_real, cand_sha) for n in masked}


def prepare_context(args, rt):
    src = resolve_skill_dir(args.skill_dir)
    source_name, desc = read_frontmatter(src / 'SKILL.md')
    if not source_name or '/' in source_name or source_name in ('.', '..'):
        raise SystemExit('frontmatter 里的 name 不能当目录名：' + repr(source_name))
    explicit = args.skill_name is not None
    name = check_skill_name(args.skill_name or DEFAULT_SKILL_NAME, '--skill-name')
    if not explicit and source_name != name:
        raise SystemExit('候选 frontmatter 的 name 是「' + source_name + '」，与默认安装名「' + name + '」不同：不改名请传 --skill-name '
                         + source_name + '，改名请显式传 --skill-name <新名字>')
    renamed = name != source_name
    masked = [source_name] if renamed else []    # 候选改了名：把还用原名装在别处的同名技能关掉，免得遮蔽候选
    source_real = os.path.realpath(src)
    cand_sha = hashlib.sha256((src / 'SKILL.md').read_bytes()).hexdigest()
    markers, reals = installed_copies(name, source_real)
    head = ''
    try:
        head = subprocess.run(['git', '-C', str(src), 'rev-parse', 'HEAD'], capture_output=True, text=True,
                              timeout=15, stdin=subprocess.DEVNULL).stdout.strip()
    except Exception:
        head = ''
    return {
        'schema_version': SCHEMA_VERSION, 'runner_version': RUNNER_VERSION, 'started_at': now_iso(),
        'host': {'claude_version': claude_version(rt['claude_bin'], rt['env']), 'claude_bin': rt['claude_bin'],
                 'python': sys.version.split()[0], 'platform': platform.platform()},
        'skill': {'name': name, 'source_name': source_name, 'renamed': renamed,
                  'source_dir': str(src), 'source_realpath': source_real, 'skill_md_sha256': cand_sha,
                  'description_chars': len(desc), 'description_bytes': len(desc.encode('utf-8')),
                  'source_git_head': head or None},
        'masked_skills': masked, 'masked_copies': masked_copy_info(masked, source_real, cand_sha),
        'foreign_markers': markers, 'foreign_real': reals,
        'settings': {'A': build_settings(name, False, args.keep_hooks, args.budget_fraction, masked),
                     'B': build_settings(name, True, args.keep_hooks, args.budget_fraction, masked),
                     'keep_hooks': args.keep_hooks, 'budget_fraction': args.budget_fraction},
        'invocation': {'max_turns': MAX_TURNS, 'disallowed_tools': list(DISALLOWED_TOOLS), 'timeout_s': args.timeout,
                       'workers': args.workers, 'runs': args.runs, 'env_removed': list(ENV_TO_DROP), 'auto_memory_disabled': args.no_auto_memory,
                       'output_format': 'stream-json + --verbose（json 单结果格式不含 tool_use）',
                       'extra_args': extra_args(args), 'debug_controls': rt['debug_controls'], 'debug_all': rt['debug_all']},
        'controls': {'queries': positive_controls(name)},
        'selection': selection(args), 'modes': modes(args), 'label': norm_label(args.label), 'caveats': [],
    }


def renamed_caveats(ctx):
    """候选改了名时要说清楚的两件事：名字本身是触发信号；原名的同名技能已被关掉还是本机根本没有。"""
    out = []
    if not ctx['skill'].get('renamed'):
        return out
    sk = ctx['skill']
    out.append('候选以独立安装名 ' + sk['name'] + ' 安装（frontmatter 原名 ' + sk['source_name'] + '，拷贝时同步改名）：'
               '安装名本身是触发信号的一部分，结果不能与未改名的运行直接对比，新旧对比两侧须用同一个 --skill-name。')
    for n in ctx.get('masked_skills', []):
        copies = (ctx.get('masked_copies') or {}).get(n) or []
        where = '、'.join(fc['path'] + '（指向 ' + fc['realpath'] + '）' for fc in copies)
        out.append('原名的同名技能 ' + n + ' 已由 skillOverrides 关掉（' + (where or '~/.claude/skills 下没有这个副本') + '），不会遮蔽候选。')
    return out


def update_context_for_samples(ctx, args):
    name = ctx['skill']['name']
    masked = ctx.get('masked_skills', [])
    new_settings = {'A': build_settings(name, False, args.keep_hooks, args.budget_fraction, masked),
                    'B': build_settings(name, True, args.keep_hooks, args.budget_fraction, masked)}
    old_plain = {k: v for k, v in ctx['settings'].items() if k in ('A', 'B')}
    if new_settings != old_plain:
        ctx.setdefault('caveats', []).append('样本阶段的 settings 与对照阶段不同：对照 ' + json.dumps(old_plain, ensure_ascii=False)
                                             + '；样本 ' + json.dumps(new_settings, ensure_ascii=False))
    ctx['settings'] = dict(new_settings, keep_hooks=args.keep_hooks, budget_fraction=args.budget_fraction)
    ctx['invocation'].update(runs=args.runs, workers=args.workers, timeout_s=args.timeout, extra_args=extra_args(args),
                             debug_controls=args.debug_controls, debug_all=args.debug_all,
                             auto_memory_disabled=args.no_auto_memory)
    ctx['selection'] = selection(args)
    ctx['modes'] = modes(args)
    if norm_label(args.label):
        ctx['label'] = norm_label(args.label)


def save_context(out, ctx):
    write_json(os.path.join(out, 'context.json'), ctx)
    if ctx.get('label'):
        write_text(os.path.join(out, 'label.txt'), ctx['label'] + NL)


def load_context(out):
    p = os.path.join(out, 'context.json')
    if not os.path.isfile(p):
        raise SystemExit('找不到配置快照 context.json：' + out)
    return json.loads(Path(p).read_text(encoding='utf-8'))


def reset_outputs(out):
    for name in ('runs', 'projects'):
        d = os.path.join(out, name)
        if os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)
    for name in ('results.json', 'summary.md', 'context.json'):
        try:
            os.remove(os.path.join(out, name))
        except OSError:
            pass


def control_jobs(ctx):
    md = ctx['modes']
    configs = ['A', 'B'] if md['compare'] else (['B'] if md['skill_override'] else ['A'])
    jobs = []
    for i, q in enumerate(ctx['controls']['queries']):
        for cfg in configs:
            jobs.append(Job('c-' + uuid.uuid4().hex[:10], 'control', 'control#' + str(i + 1), q, True, 0, cfg))
    return jobs


def case_jobs(ctx, cfg):
    jobs = []
    for run_index in range(ctx['invocation']['runs']):
        for c in ctx['selection']['cases']:
            jobs.append(Job('s-' + uuid.uuid4().hex[:10], 'case', c['case_id'], c['query'], c['should_trigger'], run_index, cfg))
    return jobs


def merge_records(existing, new):
    """同一 (kind, case_id, run_index) 以新记录为准，避免分阶段重跑时重复计数。"""
    keep = [e for e in existing if (e['kind'], e['case_id'], e['run_index']) not in
            {(n['kind'], n['case_id'], n['run_index']) for n in new}]
    return keep + list(new)


def explain_control_failure(res):
    name = res['context']['skill']['name']
    lines = ['正向对照未通过（退出码 2），样本未运行或不可用于基线。']
    for cfg, s in res['controls']['stats'].items():
        lines.append('- 配置 ' + cfg + '（' + config_labels(res['context'].get('masked_skills')).get(cfg, '') + '）：' + str(s['skill_tool_ok']) + '/' + str(s['n']) + ' 经 Skill 触发成功；'
                     + str(s['skill_call_error']) + ' 次调用报错；' + str(s['fallback_read_only']) + ' 次只 Read 了候选 SKILL.md；'
                     + str(s['not_triggered']) + ' 次未触发；' + str(s['invalid']) + ' 次无效。')
    for run in res['controls']['runs']:
        lines.append('- ' + run['config'] + ' ' + run['case_id'] + '：状态 ' + run['status'] + '；工具序列 ' + (','.join(run['tools']) or '无')
                     + '；登记副本 ' + (','.join(run['registered_copies']) or '未登记') + '；加载副本 ' + run['loaded_copy']
                     + '；列表预算 ' + (json.dumps(run['listing_budget']) if run['listing_budget'] else '无日志') + '；rc=' + str(run['rc']))
    lines.append('排查顺序：runs/*.stderr.txt 看登录与网络；init.skills 的登记副本确认候选被识别为 <project>/.claude/skills/' + name
                 + '/；列表预算日志确认候选 description 没被截成只剩名称；配置 B 按技能名屏蔽，本来就会连候选一起关掉。')
    return NL.join(lines)


def write_outputs(out, res):
    write_json(os.path.join(out, 'results.json'), res)
    write_text(os.path.join(out, 'summary.md'), render_summary(res))


def dry_run(ctx, rt):
    print('== 候选 ==')
    print(json.dumps(ctx['skill'], ensure_ascii=False, indent=1))
    print('标签：' + (ctx.get('label') or '无'))
    print('其他位置的同名技能：' + (', '.join(ctx['foreign_markers']) or '无'))
    print('skillOverrides 关掉的技能：' + (', '.join(ctx.get('masked_skills', [])) or '无'))
    print('== settings ==')
    print('A: ' + json.dumps(ctx['settings']['A'], ensure_ascii=False))
    print('B: ' + json.dumps(ctx['settings']['B'], ensure_ascii=False))
    jobs = control_jobs(ctx)
    print('== 对照命令（第一条，去掉 query） ==')
    print(json.dumps(redact_command(build_command(rt['claude_bin'], jobs[0].query, ctx['settings'][jobs[0].config], rt['debug_controls'],
                                                 ctx['invocation']['extra_args']), jobs[0].query), ensure_ascii=False))
    print('== 候选拷贝演练 ==')
    os.makedirs(rt['projects_dir'], exist_ok=True)
    proj = os.path.join(rt['projects_dir'], 'p-' + uuid.uuid4().hex[:12])
    cand_skill = os.path.join(proj, '.claude', 'skills', ctx['skill']['name'], 'SKILL.md')
    entries = copy_skill_payload(ctx['skill']['source_dir'], os.path.join(proj, '.claude', 'skills', ctx['skill']['name']),
                                 ctx['skill']['name'] if ctx['skill'].get('renamed') else None)
    files = sum(len(f) for _, _, f in os.walk(proj))
    print('拷入条目 ' + ','.join(entries) + '；文件数 ' + str(files) + '；SKILL.md 存在 ' + str(os.path.isfile(cand_skill))
          + '；拷贝的 frontmatter name = ' + read_frontmatter(cand_skill)[0] + '（候选源仍为 ' + read_frontmatter(os.path.join(ctx['skill']['source_dir'], 'SKILL.md'))[0] + '）')
    remove_project_dir(rt['projects_dir'], proj)
    clean_stale_projects(rt['projects_dir'])
    print('== 评测样本 ==')
    cases = ctx['selection']['cases']
    n_ctrl = sum(1 for j in control_jobs(ctx))
    print('共 ' + str(len(cases)) + ' 条：正例 ' + str(sum(1 for c in cases if c['should_trigger']))
          + '，负例 ' + str(sum(1 for c in cases if not c['should_trigger']))
          + '；对照 ' + str(n_ctrl) + ' 次调用；样本 ' + str(len(cases) * ctx['invocation']['runs']) + ' 次调用')
    return 0


def self_test():
    import tempfile
    errors, n_checks = [], 0

    def check(label, cond):
        nonlocal n_checks
        n_checks += 1
        if not cond:
            errors.append(label)

    CAND, NAME = '/x/eval/projects/p-test', 'guided-learn'
    SK = CAND + '/.claude/skills/' + NAME + '/SKILL.md'
    FR, FRR = ['/home/u/.claude/skills/' + NAME], ['/repos/gl']
    INIT = {'type': 'system', 'subtype': 'init', 'cwd': CAND, 'model': 'm1', 'skills': [
        {'name': 'commit', 'path': '/home/u/.claude/skills/commit/SKILL.md'}, {'name': NAME, 'path': SK}]}

    def raw(*msgs):
        return NL.join(json.dumps(x, ensure_ascii=False) for x in msgs) + NL

    def asst(tid, name, inp):
        return {'type': 'assistant', 'message': {'id': 'm-' + tid, 'role': 'assistant', 'content': [
            {'type': 'tool_use', 'id': tid, 'name': name, 'input': inp}]}}

    def tres(tid, text, err=False):
        return {'type': 'user', 'message': {'role': 'user', 'content': [
            {'type': 'tool_result', 'tool_use_id': tid, 'content': text, 'is_error': err}]}}

    def res(sub='error_max_turns', n=4):
        return {'type': 'result', 'subtype': sub, 'is_error': sub != 'success', 'num_turns': n, 'duration_ms': 1000,
                'total_cost_usd': 0.01, 'usage': {'input_tokens': 10, 'output_tokens': 5}, 'modelUsage': {'m1': {}}, 'result': 'ok'}

    def run(text, rc=0, timed_out=False, stderr=''):
        return analyse(text, NAME, CAND, SK, FR, FRR, rc, timed_out, stderr, False)

    x = run(raw(INIT, asst('a', 'Skill', {'skill': NAME}), tres('a', 'Launching skill: ' + NAME + NL + 'Base directory: /home/u/.claude/skills/' + NAME),
                  asst('b', 'Read', {'file_path': CAND + '/.claude/skills/' + NAME + '/references/source-reading.md'}), res()))
    check('t1 Skill 触发', x['status'] == 'ok' and x['via_skill_tool'] and x['skill_tool_ok'] and x['first_tool'] == 'Skill'
          and not x['fallback_read'] and x['cand_ref_read'] and x['num_turns'] == 4 and x['registered_copies'] == ['candidate']
          and x['loaded_copy'] == 'foreign' and len(x['copy_paths'][0]) < 80)
    x = run(raw(INIT, asst('a', 'Glob', {'pattern': '**/*.md'}), asst('b', 'Read', {'file_path': '/home/u/.claude/skills/' + NAME + '/SKILL.md'}),
                  asst('c', 'Skill', {'skill': NAME}), tres('c', 'ok'), res()))
    check('t2 先 Glob 后 Skill', x['via_skill_tool'] and x['first_tool'] == 'Glob' and x['foreign_read'] and not x['fallback_read'])
    x = run(raw(INIT, asst('a', 'Read', {'file_path': SK}), res('success', 2)))
    check('t3 fallback_read', x['fallback_read'] and not x['via_skill_tool'] and x['triggered'] is True and x['status'] == 'ok' and x['loaded_copy'] == 'unknown')
    x = run(raw(INIT, asst('a', 'Skill', {'skill': NAME}), tres('a', 'Base directory: ' + CAND + '/.claude/skills/' + NAME), res()))
    check('t3b 工具结果指向候选副本', x['loaded_copy'] == 'candidate' and x['copy_paths'] == [CAND + '/.claude/skills/' + NAME])
    x = run(raw(INIT, asst('a', 'Skill', {'skill': 'book-to-skill'}), tres('a', 'ok'), res('success', 2)))
    check('t4 别的 skill 不算', x['triggered'] is False and x['other_skills'] == ['book-to-skill'] and not x['via_skill_tool'])
    x = run(raw(INIT, asst('a', 'Glob', {'pattern': 'x'})), timed_out=True)
    check('t5 超时无触发=无效', x['status'] == 'timeout' and x['triggered'] is None)
    x = run(raw(res('error_during_processing', 1)))
    check('t6 API 报错=无效', x['status'] == 'api_error' and x['triggered'] is None)
    x = run(raw(INIT, asst('a', 'Skill', {'skill': NAME})), timed_out=True)
    check('t7 超时但已有 Skill 调用', x['triggered'] is True and x['status'] == 'timeout' and x['skill_tool_ok'])
    x = run(raw(INIT, asst('a', 'Skill', {'skill': NAME}), tres('a', 'Skill guided-learn is disabled via skillOverrides. Remove the override to run it.', True), res('success', 2)))
    check('t8 Skill 被屏蔽=调用报错', x['skill_call_error'] and not x['skill_tool_ok'] and x['triggered'] is True)
    x = run(raw(INIT, asst('a', 'Skill', {'skill': 'plugin:' + NAME}), tres('a', 'Launching skill: ' + NAME), res()))
    check('t9 带前缀的技能名', x['skill_tool_ok'])
    two = {'type': 'assistant', 'message': {'id': 'm-z', 'role': 'assistant', 'content': [{'type': 'text', 'text': '先看看'}]}}
    x = run(raw(INIT, two, asst('z', 'Skill', {'skill': NAME}), tres('z', 'ok'), res()))
    check('t10 同一 message 拆行不重复计数', x['tools'] == ['Skill'])
    near = (0.0, 1.0)
    for k, n, lo, hi in ((0, 12, 0.0, 0.24249), (12, 12, 0.75751, 1.0), (3, 3, 0.43848, 1.0), (0, 36, 0.0, 0.09642)):
        a, b = wilson_ci(k, n)
        check('t11 Wilson ' + str((k, n)), abs(a - lo) < 1e-4 and abs(b - hi) < 1e-4)
    check('t11 Wilson n=0', wilson_ci(0, 0) == (None, None))
    check('t12 分位数', abs(percentile(list(range(1, 11)), 0.9) - 9.1) < 1e-9 and percentile([5], 0.9) == 5 and latency_stats([]) == {'n': 0})
    check('t13 settings', build_settings('gl', False, False, 0.05) == {'skillListingBudgetFraction': 0.05, 'disableAllHooks': True}
          and build_settings('gl', True, True, 0.05) == {'skillListingBudgetFraction': 0.05, 'skillOverrides': {'gl': 'off'}})
    d = stderr_diagnostics('[DEBUG] x' + NL + 'Skill listing over budget: 118 skills, 52310 chars > 40000 budget — descriptions will be truncated.' + NL + 'Error: boom', True)
    check('t14 预算日志', d['listing_budget'] == {'skills': 118, 'chars': 52310, 'budget_chars': 40000} and len(d['lines']) == 2 and d['tail'] is None)
    d2 = stderr_diagnostics('Error: boom' + NL, False)
    check('t14 非 debug 落 tail', d2['tail'] == 'Error: boom' + NL and d2['lines'] == ['[error] Error: boom'])
    two_init = dict(INIT, skills=INIT['skills'] + [{'name': NAME, 'path': '/home/u/.claude/skills/' + NAME + '/SKILL.md'}])
    ev = copy_evidence(two_init, [], NAME, CAND, FR)
    check('t15 两份同名都登记', ev['registered_copies'] == ['candidate', 'foreign'] and ev['loaded_copy'] == 'unknown')
    real_init = dict(INIT, skills=INIT['skills'] + [{'name': NAME, 'path': '/repos/gl/SKILL.md'}])
    ev = copy_evidence(real_init, [], NAME, CAND, FR + ['/repos/gl'])
    check('t15 用户级软链的真实路径', ev['registered_copies'] == ['candidate', 'foreign'])

    def mk(**kw):
        base = {'triggered': False, 'via_skill_tool': False, 'fallback_read': False, 'elapsed_s': 10.0, 'status': 'ok', 'timed_out': False,
                'skill_call_seen': False, 'skill_call_error': False, 'num_turns': 4, 'total_cost_usd': 0.01, 'kind': 'case', 'config': 'A',
                'model': 'm', 't_start': 0.0, 't_end': 1.0, 'tools': [], 'run_id': 'x', 'run_index': 0, 'case_id': 'c', 'skill_tool_ok': False}
        base.update(kw)
        return base

    def ctrl(cfg, ok):
        return mk(kind='control', config=cfg, skill_tool_ok=ok, skill_call_seen=True, skill_call_error=not ok, via_skill_tool=True, triggered=ok)

    st = control_stats([ctrl('A', True)] * 3 + [ctrl('B', False)] * 3)
    check('t16 对照门槛', st['A']['passed'] and not st['B']['passed'] and st['B']['skill_call_error'] == 3
          and pick_adopted(st, {'compare': True, 'skill_override': False, 'samples_only': False}) == 'A'
          and pick_adopted(st, {'compare': False, 'skill_override': True, 'samples_only': False}) is None)
    st2 = control_stats([ctrl('A', True)] * 3 + [ctrl('B', True)] * 3)
    check('t16 都过取 B', pick_adopted(st2, {'compare': True, 'skill_override': False, 'samples_only': False}) == 'B')
    pos_runs = [mk(triggered=True, via_skill_tool=True, skill_call_seen=True, skill_tool_ok=True), mk(triggered=False), mk(timed_out=True, status='timeout', triggered=None)]
    case = {'case_id': 'c', 'query': 'q', 'should_trigger': True, 'tag': None, 'runs': pos_runs, 'outcomes': [True, False, None], 'n_valid': 2, 'n_triggered': 1, 'flipped': True}
    mm = compute_metrics([case])
    check('t17 指标', mm['recall']['k'] == 1 and mm['recall']['n'] == 2 and mm['recall']['invalid'] == 1 and mm['timeouts'] == 1
          and len(mm['flips']) == 1 and mm['latency_ok']['n'] == 2)
    stamped = dict(asst('a', 'Skill', {'skill': NAME}), timestamp='2026-11-26T13:54:25.679Z', thinking_duration_ms=1200)
    t0 = parse_ts('2026-11-26T13:54:20.000Z')
    x = analyse(raw(INIT, stamped, tres('a', 'ok'), res()), NAME, CAND, SK, FR, FRR, 0, False, '', False, t0)
    check('t20 触发时延', abs(x['skill_call_at_s'] - 5.68) < 0.01 and abs(x['first_tool_at_s'] - 5.68) < 0.01
          and x['thinking_ms_total'] == 1200 and x['tools_in_init'] is None)
    check('t23 记忆与 MCP 字段', x['memory_paths'] is None and x['mcp_servers'] == [] and x['permission_mode'] is None)
    d3 = stderr_diagnostics('[DEBUG] Loading skills from: user=/x' + NL + "Skipping duplicate skill 'guided-learn' from /p/.claude/skills" + NL, True)
    check('t21 debug 行抽取', len(d3['lines']) == 2 and d3['lines'][0].startswith('[skill] Skipping duplicate'))
    with tempfile.TemporaryDirectory() as td:
        src = Path(td, 'src')
        (src / 'references').mkdir(parents=True)
        (src / 'evals').mkdir()
        (src / '.git').mkdir()
        (src / 'SKILL.md').write_text('---' + NL + 'name: demo-skill' + NL + '---' + NL + 'body', encoding='utf-8')
        (src / 'LICENSE').write_text('MIT', encoding='utf-8')
        (src / 'references' / 'a.md').write_text('a', encoding='utf-8')
        (src / 'evals' / 'e.json').write_text('[]', encoding='utf-8')
        (src / '.git' / 'HEAD').write_text('x', encoding='utf-8')
        name2, _ = read_frontmatter(src / 'SKILL.md')
        entries = copy_skill_payload(str(src), str(Path(td, 'p-x', '.claude', 'skills', name2)))
        check('t18 拷贝范围', name2 == 'demo-skill' and entries == ['LICENSE', 'SKILL.md', 'references/']
              and not Path(td, 'p-x', '.claude', 'skills', name2, 'evals').exists())
        root2 = Path(td, 'home', '.claude', 'skills')
        (root2 / name2).mkdir(parents=True)
        shutil.copy2(src / 'SKILL.md', root2 / name2 / 'SKILL.md')
        info = foreign_copy_info(name2, str(src), sha256_of(src / 'SKILL.md'), root=root2)
        (root2 / name2 / 'SKILL.md').write_text('different', encoding='utf-8')
        info2 = foreign_copy_info(name2, str(src), sha256_of(src / 'SKILL.md'), root=root2)
        check('t22 同名副本比对', info[0]['identical_to_candidate'] and not info2[0]['identical_to_candidate']
              and len(shadow_caveats(info)) == 1 and 'sha256 相同' in shadow_caveats(info)[0] and '不能代表候选' in shadow_caveats(info2)[0])
        ef = Path(td, 'cases.json')
        ef.write_text(json.dumps([{'query': 'a', 'should_trigger': True}, {'query': 'b', 'should_trigger': False},
                                  {'query': 'c', 'should_trigger': True}, {'query': 'd', 'should_trigger': False}], ensure_ascii=False), encoding='utf-8')
        ns = argparse.Namespace(eval_file=[str(ef)], limit_pos=1, limit_neg=5)
        cs2 = load_cases(ns)
        check('t19 取前 N 条', [c['query'] for c in cs2] == ['a', 'b', 'd'] and cs2[0]['case_id'] == 'cases#00')
        # 改名安装：只动拷贝里的 name，候选源与正文不动
        (src / 'SKILL.md').write_text('---' + NL + 'name: demo-skill' + NL + 'description: d' + NL + '---' + NL + 'body', encoding='utf-8')
        cand = Path(td, 'p-x', '.claude', 'skills', 'demo-cand')
        copy_skill_payload(str(src), str(cand), 'demo-cand')
        copy_skill_payload(str(src), str(Path(td, 'p-y', '.claude', 'skills', 'demo-skill')))
        ctext = (cand / 'SKILL.md').read_text(encoding='utf-8')
        check('t24 改名只动拷贝', read_frontmatter(cand / 'SKILL.md')[0] == 'demo-cand'
              and ctext.endswith(NL + 'description: d' + NL + '---' + NL + 'body')
              and (src / 'SKILL.md').read_text(encoding='utf-8').split(NL)[1] == 'name: demo-skill'
              and read_frontmatter(Path(td, 'p-y', '.claude', 'skills', 'demo-skill', 'SKILL.md'))[0] == 'demo-skill')
        rt = {'claude_bin': '/nonexistent/claude', 'env': {}, 'debug_controls': False, 'debug_all': False}
        ctx = prepare_context(parse_args(['--skill-dir', str(src), '--skill-name', 'demo-cand', '--eval-file', str(ef), '--label', ' new desc ']), rt)
        check('t25 改名的上下文', ctx['skill']['name'] == 'demo-cand' and ctx['skill']['source_name'] == 'demo-skill' and ctx['skill']['renamed']
              and ctx['masked_skills'] == ['demo-skill'] and ctx['controls']['queries'][0].startswith('用 demo-cand 技能')
              and ctx['settings']['A'] == {'skillListingBudgetFraction': 0.05, 'disableAllHooks': True, 'skillOverrides': {'demo-skill': 'off'}}
              and ctx['settings']['B'] == {'skillListingBudgetFraction': 0.05, 'disableAllHooks': True,
                                           'skillOverrides': {'demo-skill': 'off', 'demo-cand': 'off'}}
              and ctx['label'] == 'new desc' and len(ctx['selection']['cases']) == 4)
        ctx0 = prepare_context(parse_args(['--skill-dir', str(src), '--skill-name', 'demo-skill']), rt)
        check('t25 不改名保持原行为', ctx0['skill']['renamed'] is False and ctx0['masked_skills'] == [] and ctx0['label'] is None
              and ctx0['settings']['A'] == {'skillListingBudgetFraction': 0.05, 'disableAllHooks': True}
              and ctx0['settings']['B'] == {'skillListingBudgetFraction': 0.05, 'disableAllHooks': True, 'skillOverrides': {'demo-skill': 'off'}}
              and ctx0['controls']['queries'][1].startswith('请调用 demo-skill skill'))
        try:
            prepare_context(parse_args(['--skill-dir', str(src)]), rt)
            check('t25 默认安装名与原名不同须显式指定', False)
        except SystemExit:
            check('t25 默认安装名与原名不同须显式指定', True)
        res1, res0 = assemble(ctx, []), assemble(ctx0, [])
        text, text0 = render_summary(res1), render_summary(res0)
        check('t26 汇总里的标签与安装名', '| 标签 | new desc |' in text and '标签：new desc' in text and res1['label'] == 'new desc'
              and '<project>/.claude/skills/demo-cand/' in text and 'frontmatter 原名 demo-skill' in text
              and len(res1['caveats']) == 2 and any('已由 skillOverrides 关掉' in c for c in res1['caveats']))
        check('t26 未改名不出现改名告警', '| 标签 | 无 |' in text0 and '未改名，安装名即 frontmatter 原名' in text0
              and res0['label'] is None and not any('独立安装名' in c for c in res0['caveats']))
    check('t27 settings 带屏蔽', build_settings('gl-new', False, False, 0.05, ['gl'])
          == {'skillListingBudgetFraction': 0.05, 'disableAllHooks': True, 'skillOverrides': {'gl': 'off'}}
          and build_settings('gl-new', True, True, 0.05, ['gl']) == {'skillListingBudgetFraction': 0.05, 'skillOverrides': {'gl': 'off', 'gl-new': 'off'}})
    for bad in ('Bad_Name', '', 'a/b', 'x' * 65, 'gl.cand'):
        try:
            check_skill_name(bad, 'x')
            check('t27 安装名校验 ' + repr(bad), False)
        except SystemExit:
            check('t27 安装名校验 ' + repr(bad), True)
    check('t27 合法安装名', check_skill_name('gl-old', 'x') == 'gl-old')
    check('t28 配置标签', config_labels([]) == {'A': '列表预算', 'B': '列表预算 + 关掉候选本身'}
          and config_labels(['gl'])['A'] == '列表预算 + skillOverrides 关掉同名技能 gl')
    d1, d2 = default_out_dir('new description/旧'), default_out_dir('新描述')
    check('t28 默认产物目录', label_slug('new description/旧') == 'new-description' and label_slug('新描述') == ''
          and os.path.basename(d1).startswith('new-description-') and os.path.basename(d2).startswith('label-')
          and os.path.dirname(d1) == os.path.join(infer_repo_root(), '.temp', 'trigger-eval') and infer_repo_root() is not None)
    a = parse_args([])
    check('t28 默认参数', a.skill_name is None and a.timeout == 900 and a.label is None and a.out is None and a.runs == 3 and a.workers == 4)
    if errors:
        print('自检失败 ' + str(len(errors)) + ' 项：')
        for e in errors:
            print('- ' + e)
        return 1
    print('自检通过：解析、判定、证据、对照门槛、统计、拷贝范围、取样、改名安装、标签共 ' + str(n_checks) + ' 项检查。')
    return 0


def parse_args(argv):
    ap = argparse.ArgumentParser(description='guided-learn 触发评测 runner', formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--skill-dir', help='候选 skill 目录（只读源）')
    ap.add_argument('--eval-file', action='append', help='评测集 JSON，可重复')
    ap.add_argument('--runs', type=int, default=DEFAULT_RUNS)
    ap.add_argument('--workers', type=int, default=DEFAULT_WORKERS)
    ap.add_argument('--skill-name', help='候选的安装名（默认 ' + DEFAULT_SKILL_NAME + '）：候选拷到 <project>/.claude/skills/<安装名>/，frontmatter 的 name 同步改成它，判定也认它；与原名不同时 settings 自动带上 skillOverrides 关掉原名的同名技能')
    ap.add_argument('--label', help='本次运行的标签：进默认产物目录名、label.txt、context.json、results.json 与 summary.md 的配置表')
    ap.add_argument('--out', help='产物目录，默认 <仓库根>/.temp/trigger-eval/<标签>-<时间戳>')
    ap.add_argument('--budget-fraction', type=float, default=DEFAULT_BUDGET_FRACTION, help='skillListingBudgetFraction')
    ap.add_argument('--compare-settings', action='store_true', help='正向对照在配置 A、B 下各跑一遍并择一')
    ap.add_argument('--skill-override', action='store_true', help='直接用配置 B')
    ap.add_argument('--controls-only', action='store_true', help='只跑正向对照')
    ap.add_argument('--samples-only', action='store_true', help='跳过对照，沿用同一 --out 下已有对照记录')
    ap.add_argument('--resume', action='store_true', help='与 --samples-only 合用：跳过同一 --out 下已有有效记录（ok 或 timeout）的样本，只补跑缺的与失败的')
    ap.add_argument('--limit-pos', type=int, help='只取前 N 条正例')
    ap.add_argument('--limit-neg', type=int, help='只取前 N 条负例')
    ap.add_argument('--model')
    ap.add_argument('--effort', default='high', help='嵌套会话的推理档位（默认 high，显式传入，不随宿主设置漂移）')
    ap.add_argument('--timeout', type=int, default=DEFAULT_TIMEOUT_S, help='单次调用超时秒数（默认 ' + str(DEFAULT_TIMEOUT_S) + '）')
    ap.add_argument('--keep-hooks', action='store_true', help='保留宿主 hooks')
    ap.add_argument('--keep-projects', action='store_true', help='保留 project 目录以便排查')
    ap.add_argument('--debug-controls', dest='debug_controls', action='store_true', default=True, help='对照阶段带 --debug（默认开）')
    ap.add_argument('--no-debug-controls', dest='debug_controls', action='store_false')
    ap.add_argument('--debug-all', action='store_true', help='每次调用都带 --debug 与 --debug-file（只落抽取后的行）')
    ap.add_argument('--no-auto-memory', action='store_true', help='给嵌套会话设 CLAUDE_CODE_DISABLE_AUTO_MEMORY=1，避免带入宿主的自动记忆（冒烟未验证）')
    ap.add_argument('--fresh', action='store_true', help='清空 --out 下旧记录后重跑')
    ap.add_argument('--reparse', action='store_true', help='不调模型，用 runs/ 下原始输出重算')
    ap.add_argument('--dry-run', action='store_true', help='只演练准备步骤，不调模型')
    ap.add_argument('--self-test', action='store_true', help='解析与统计自检，不调模型')
    return ap.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.self_test:
        return self_test()
    if args.controls_only and args.samples_only:
        print('--controls-only 与 --samples-only 不能同时使用')
        return 1
    if args.runs < 1 or args.workers < 1 or args.timeout < 1 or not 0 < args.budget_fraction <= 1:
        print('--runs、--workers、--timeout 须不小于 1，--budget-fraction 须在 (0, 1] 内')
        return 1
    if args.label is not None and norm_label(args.label) is None:
        print('--label 不能为空')
        return 1
    args.label = norm_label(args.label)
    if args.reparse and not args.out:
        print('--reparse 需要 --out 指向已有的产物目录（默认目录名带时间戳，每次都是新目录）')
        return 1
    out = os.path.abspath(os.path.expanduser(args.out)) if args.out else default_out_dir(args.label)
    os.makedirs(out, exist_ok=True)
    rt = {'out': out, 'runs_dir': os.path.join(out, 'runs'), 'projects_dir': os.path.join(out, 'projects'),
          'workers': args.workers, 'timeout': args.timeout, 'keep_projects': args.keep_projects,
          'debug_controls': args.debug_controls, 'debug_all': args.debug_all, 'env': child_env(), 'claude_bin': resolve_claude_bin()}
    if args.no_auto_memory:
        rt['env']['CLAUDE_CODE_DISABLE_AUTO_MEMORY'] = '1'
    if args.reparse:
        ctx = load_context(out)
        records = load_existing(rt['runs_dir'], ctx)
        if not records:
            print('runs/ 下没有可重算的记录：' + out)
            return 1
        write_outputs(out, assemble(ctx, records))
        print('已按现有原始输出重算：' + str(len(records)) + ' 条记录')
        return 0
    existing = [fn for fn in (os.listdir(rt['runs_dir']) if os.path.isdir(rt['runs_dir']) else []) if fn.endswith('.meta.json')]
    if args.samples_only:
        if not existing:
            print('--samples-only 需要先在同一 --out 下跑过对照，当前 runs/ 为空：' + out)
            return 1
        ctx = load_context(out)
        update_context_for_samples(ctx, args)
        save_context(out, ctx)
    else:
        if existing and not args.fresh:
            print('--out 下已有 ' + str(len(existing)) + ' 条运行记录；换一个 --out，或加 --fresh 清空后重跑：' + out)
            return 1
        if args.fresh:
            reset_outputs(out)
        ctx = prepare_context(args, rt)
        save_context(out, ctx)
    clean_stale_projects(rt['projects_dir'])
    log('Claude Code ' + ctx['host']['claude_version'] + '；候选 ' + ctx['skill']['name'] + '（' + ctx['skill']['source_dir'] + '）；产物 ' + out
        + ('；标签 ' + ctx['label'] if ctx.get('label') else ''))
    if args.dry_run:
        return dry_run(ctx, rt)
    records = load_existing(rt['runs_dir'], ctx)
    new = [] if args.samples_only else run_jobs(rt, ctx, control_jobs(ctx), '正向对照')
    merged = merge_records(records, new)
    stats = control_stats(merged)
    adopted = pick_adopted(stats, ctx['modes'])
    if adopted is None:
        res = assemble(ctx, merged)
        write_outputs(out, res)
        log(explain_control_failure(res))
        if not args.samples_only:
            clean_stale_projects(rt['projects_dir'])
        return 2
    log('对照通过，样本采用配置 ' + adopted + '（' + json.dumps(ctx['settings'][adopted], ensure_ascii=False) + '）')
    if not args.controls_only:
        jobs = case_jobs(ctx, adopted)
        if args.resume:  # 续跑：同一 (case_id, run_index) 已有状态为 ok 或 timeout 的记录就跳过，其余（含报错与无效）重跑
            done = {(r['case_id'], r['run_index']) for r in records if r['kind'] == 'case' and r.get('status') in ('ok', 'timeout')}
            jobs = [j for j in jobs if (j.case_id, j.run_index) not in done]
            log('续跑：已有有效样本 ' + str(len(done)) + ' 条，本次补跑 ' + str(len(jobs)) + ' 条')
        new += run_jobs(rt, ctx, jobs, '样本')
        merged = merge_records(records, new)
    res = assemble(ctx, merged)
    write_outputs(out, res)
    m = res['metrics']
    log('应触发召回率 ' + fmt_rate(m['recall']) + '；不应触发误触率 ' + fmt_rate(m['false_trigger'])
        + '；耗时中位数 ' + fmt_lat(m['latency_ok'], 'p50_s') + ' s；超时 ' + str(m['timeouts']) + '；无效 ' + str(m['invalid_runs']))
    log('结果已写入 ' + os.path.join(out, 'results.json') + ' 与 ' + os.path.join(out, 'summary.md'))
    if not args.keep_projects:
        clean_stale_projects(rt['projects_dir'])
    if not args.controls_only and not any(r['kind'] == 'case' and r['triggered'] is not None for r in merged):
        print('没有任何有效的样本运行，结果不可用')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
