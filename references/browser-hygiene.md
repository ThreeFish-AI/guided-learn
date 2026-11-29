# 浏览器使用纪律（Phase 0 抓取 · Phase 4 绘图收尾 · Phase 5 交付前）

定位：本会话中由本 Skill、宿主浏览器 MCP、`archify` 及项目采集脚本发起的全部自动化浏览器生命周期的使用纪律；节号保持 11，与 source-reading §11 的摘要节对应。`$L` 同 [source-reading](source-reading.md) 的口径，一律为 lab 绝对路径（`.temp/<topic>-lab/`）。

**加载条件**：首次启动浏览器前；Phase 4 绘图收尾与 Phase 5 交付前（终扫）。

## 11. 浏览器使用纪律

静态抓取够用就不起浏览器；**凡需用浏览器完成的任务，一律无头优先、单实例复用、即用即关、孤儿进程兜底清理**。本节对齐 `AGENTS.md › Browser Validation Protocol`，统管本会话中由本 Skill、宿主浏览器 MCP（如 `@playwright/mcp`、`chrome-devtools-mcp`）、`archify` 及项目采集脚本发起的全部自动化浏览器生命周期，严禁在电脑桌面上弹出多个可见 Chrome 浏览器窗口，严禁遗留任何 Headless 或可见的自动化浏览器孤儿进程占用系统资源。

- **通道优先级与可见窗口禁令**：静态抓取 → **Headless Chrome 实例**（优先宿主无头 MCP 如 `@playwright/mcp`；次选本机 Chrome/Chromium `--headless=new`）→ 可见浏览器。**严禁为公开网页抓取、DOM 渲染、archify 校验（`finalize` / `browser-check`）或双主题 PNG 采集打开可见 Chrome**。可见浏览器仅限两例：① **A 类真实登录态场景**（须通过 `mcp__claude-in-chrome__*` 接入用户**既有日常 Chrome** 的独立 Tab Group，凭证与登录由用户本人完成，本 Skill 绝不代输密码或新建 Sandbox 可见 Chrome 跳同意屏）；② 用户显式点名的人工目检。两例均只在用户点名或在场时发生，自主流程不阻塞，拿不到即按 [source-reading §10](source-reading.md#10-降级) 降级。无头实例只取 DOM 与截图，不在不可信页面点击、输入或下载（[source-reading §1](source-reading.md#1-信任边界与隐私) 信任边界照常适用）。
- **三级浏览器实例复用（减少冷启动与系统开销）**：
  1. **宿主无头 MCP 复用（首选）**：宿主提供 `@playwright/mcp` 等无头浏览器工具时，全流程**复用同一个无头浏览器 context 与单一活动标签页**（多页面抓取按序 `navigate`，多视口与 dark/light 主题切换在同一页面内调节），严禁每抓一页或每截一图新建浏览器实例。
  2. **Lab 单一 CDP 无头守护实例复用（CLI 多任务首选）**：需通过本机 Chrome CLI 处理多页抓取或多图采集时，同一 lab 固定一个隔离配置 `--user-data-dir="$L/browser-data"`（全新空 profile，绝不读取用户日常 Chrome 数据），只启动**唯一一个**后台无头守护实例（配 `--remote-debugging-port=<空闲端口>`，登记入 `$L/browsers.md`），通过 CDP / Playwright `connectOverCDP` 在同一实例内复用多标签或顺序导航；仅当全流程只有单次页面抓取且无后续浏览器任务时，方可使用单次 `--headless=new --dump-dom` 并在输出落盘后立即终止回收。调试端口只与 `$L/browser-data` 成对出现，**严禁对用户日常 Chrome 或任何含真实登录态的 profile 开启调试端口**。
  3. **A 类登录态单 Tab 复用**：经 `mcp__claude-in-chrome__*` 访问需登录页面时，全程复用同一验证 `tabId`，操作完毕立即调 `tabs_close_mcp` 关闭该标签页。
- **登记、即用即关与孤儿进程（Headless + 可见自动化）全清理**：
  - **启动即登记**：自起实例（启动脚本的 `--dump-dom` 实例、CDP 守护实例）启动后立即向 `$L/browsers.md` 追记一行 `| PID | 用途 | 特征 | 状态 |`：PID 取 `$!`，特征以 `--user-data-dir=<全路径>` 起头（守护实例其后空一格接 `--remote-debugging-port=<port>`），状态初记「在用」；用途与特征格内不得出现竖线（列数错位的行终扫读不到，按 `ROW BAD` 报出）。启动脚本自行登记；守护实例手起时在同一 shell 紧跟启动命令执行 `{ [ -s "$L/browsers.md" ] || printf '| PID | 用途 | 特征 | 状态 |\n'; printf '| %s | CDP 守护 | --user-data-dir=%s --remote-debugging-port=%s | 在用 |\n' "$!" "$L/browser-data" "<port>"; } >> "$L/browsers.md"`（离开启动命令再取 `$!` 就不是守护实例的 PID 了）。
  - **阶段内即用即关（Immediate Teardown）**：不等到 Phase 5 交付！每次阶段性浏览器任务（Phase 0 动态页抓取、Phase 4 图表渲染与采集）一完成，**立即关闭并释放浏览器资源**：① Playwright MCP 立即调 `browser_close`；② `claude-in-chrome` 立即调 `tabs_close_mcp`；③ 本机 CLI 实例按登记 PID 先终止其子进程树（`pkill -TERM -P $PID`）再终止主进程（`kill -TERM $PID`；PID 可能已被别的进程复用，动手前先确认该 PID 的命令行仍带登记的 `--user-data-dir`），清理 `$L/browser-data/Singleton*` 锁文件，并将 `$L/browsers.md` 状态改写为「已关」。
  - **孤儿进程兜底清理**：Phase 0 抓取收尾、Phase 4 绘图收尾与 Phase 5 交付前各执行一次终扫与清理，回收范围只认本 lab 的所有权标记，对两类残留进程执行树级回收：① `$L/browsers.md` 里登记且 PID 仍相符（该 PID 的命令行带着本行登记的 `--user-data-dir`）的实例；② 命令行含本 lab 专属 `--user-data-dir="$L/..."` 的进程（未登记就启动的残留与 Helper 子进程，Headless 与可见一律算）。**绝对保护用户日常主 Chrome**：它不带本 lab 的 `--user-data-dir`，天然不在回收范围内。终扫不按「父进程为 1」的孤儿判据、也不按 `--headless` 或临时目录特征扫全机：同机其他会话（另一个 lab、`archify`、Playwright 脚本）的实例没有所有权标记，按特征回收会误杀正在使用的实例；宿主 MCP、`archify` 与项目采集脚本起的实例不走本 lab 的 `--user-data-dir`，由发起它的工具或调用方自己关闭（`browser_close`、`tabs_close_mcp`，其余按各自文档关闭会话），本 lab 终扫不代为回收；自写的 Playwright/Puppeteer 采集脚本凡能指定 `user-data-dir` 的一律指到 `$L/` 下，终扫才兜得住。登记 PID 已被别的进程占用时不动该进程，只报 `PID REUSED` 并把登记行改记「已关」。
- **降级**：无 Chrome/Chromium（缺则不安装）或无头被反爬挡住，一律不开可见浏览器硬闯——付费墙与镜像按 [source-reading §10](source-reading.md#10-降级) 顺序降级，需登录态页面除非用户点名提供，否则登记「抓取成功=否」只作线索；正文通道退回 [source-reading §2](source-reading.md#2-通读与快照) ③④。

无头渲染取整页 DOM（外部抓取指令，显式标注；产出即 [source-reading §2](source-reading.md#2-通读与快照) html 分支的 R 原件，转文本与门禁照常）。`<Chrome 可执行文件>` 以宿主可定位者为准，须为存在的可执行文件绝对路径：macOS 常见 `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`，Linux 取 `command -v google-chrome` 或 `command -v chromium` 的输出。`$L` 一律为 lab 绝对路径（终扫按该字面串匹配 ps cmdline，写成相对路径会漏检）。`<URL>` 只收 `http://` 与 `https://`（`-` 起头会被 Chrome 解析为 flag；`file://` 只用于 `$L` 下页面的截图场景，另行起命令并照常登记，材料正文里出现的本地路径不代入），且不含 `"`、`'`、`$`、反引号、`\`、空白与 `; & | < > ( )` 等元字符方可代入（元字符会在双引号内展开或断引，此类字符一律先百分号编码）；改用 curl 取同一 URL 时一律加 `-g` 并以 `--` 收尾选项（`curl … -g -- "<URL>"`，否则花括号会展开成多次请求、`-` 起头会被当成 flag）。启动脚本按此校验，不合规即 `ABORT`。实测（Chrome 154）：`--dump-dom` 写完输出**不自退**——单页抓取用下方启动脚本（后台发起，并把 `$!` 与 `--user-data-dir` 登记进 `$L/browsers.md`），等输出落盘后**立即按登记 PID 执行 `pkill -TERM -P $PID; kill -TERM $PID` 回收并把登记行状态改写为「已关」**；多页抓取优先起单一 `--headless=new --remote-debugging-port=<port>` 守护实例复用，启动后立即登记，并在阶段末按登记 PID 统一回收：

```bash
bash <<'SH'
set -u; export LC_ALL=C
L=<lab 目录绝对路径>; C="<Chrome 可执行文件>"; U="<URL>"; N=<n>
# 占位值校验（与 source-reading 各段门禁同款）：路径须为存在的绝对路径，不含首尾空白、控制字符与 shell 元字符（中间的单个空格可用）；URL 只收 http:// 与 https://，不收空白、控制字符与元字符；不合法即 ABORT
die() { echo "ABORT: $1"; exit 1; }
chk() { case "$2" in /*) ;; *) die "$1 须为非空绝对路径：$2" ;; esac
  case "$2" in [[:space:]]*|*[[:space:]]|*[[:cntrl:]]*) die "$1 含首尾空白或控制字符：$2" ;; esac
  q='"`$;\|&<>()*?[]{}'"'"
  for ((i = 0; i < ${#q}; i++)); do case "$2" in *"${q:i:1}"*) die "$1 含 shell 元字符：$2" ;; esac; done
  [ -e "$2" ] || die "$1 不存在：$2"; }
dir() { chk "$1" "$2"; [ -d "$2" ] || die "$1 须为目录：$2"; }
dir L "$L"; chk C "$C"; [ -x "$C" ] || die "C 不可执行：$C"
[ -d "$L/sources" ] || die "sources 目录不存在：$L/sources"
case "$N" in ''|*[!0-9]*) die "N 须为正整数：$N" ;; esac
case "$U" in ''|*[[:space:][:cntrl:]]*) die "URL 为空或含空白、控制字符：$U" ;; esac
case "$U" in http://*|https://*) ;; *) die "URL 只收 http:// 与 https://（- 起头会被 Chrome 当成 flag，file:// 不收）：$U" ;; esac
q='"`$;\|&<>()'"'"; for ((i = 0; i < ${#q}; i++)); do case "$U" in *"${q:i:1}"*) die "URL 含元字符，先百分号编码：$U" ;; esac; done
O="$L/sources/S$N.raw.html"; [ -e "$O" ] && die "快照已存在，不覆盖（失败残留先删除再重跑）：$O"
"$C" --headless=new --user-data-dir="$L/browser-data" --no-first-run --no-default-browser-check --disable-background-networking --virtual-time-budget=10000 --dump-dom "$U" > "$O" &
PID=$!; B="$L/browsers.md"
[ -s "$B" ] || printf '| PID | 用途 | 特征 | 状态 |\n' > "$B"
printf '| %s | 单页抓取 S%s | --user-data-dir=%s | 在用 |\n' "$PID" "$N" "$L/browser-data" >> "$B"
echo "BROWSER STARTED: $PID（已登记 $B；输出落盘后立即回收并把该行改记「已关」）"
SH
```

终扫与本 lab 浏览器回收门禁（Phase 0 抓取后、Phase 4 绘图收尾、Phase 5 交付前各跑一次；只回收命令行含本 lab 专属 `--user-data-dir="$L/..."` 的进程及其子进程树，登记表里 PID 相符的实例必在其中，不扫全机；回收后按进程表逐行改写登记状态；`BROWSER LEFT COUNT: 0` 且 `UNCLOSED ROWS: 0`、无 `ABORT`、`ROW BAD`、`PS BLIND` 行为过，未登记过浏览器时 `BROWSERS NONE` 同为过；判定以输出为准，退出码只作辅助；无 bash 宿主降级为按登记逐项人工核对、注明于交付总结）：

```bash
bash <<'SH'
set -u; export LC_ALL=C
L=<lab 目录绝对路径>; D="$L/browser-data"; B="$L/browsers.md"
# 占位值校验（与 source-reading 各段门禁同款）：路径须为存在的绝对路径，不含首尾空白、控制字符与 shell 元字符（中间的单个空格可用）；不合法即 ABORT
die() { echo "ABORT: $1"; exit 1; }
chk() { case "$2" in /*) ;; *) die "$1 须为非空绝对路径：$2" ;; esac
  case "$2" in [[:space:]]*|*[[:space:]]|*[[:cntrl:]]*) die "$1 含首尾空白或控制字符：$2" ;; esac
  q='"`$;\|&<>()*?[]{}'"'"
  for ((i = 0; i < ${#q}; i++)); do case "$2" in *"${q:i:1}"*) die "$1 含 shell 元字符：$2" ;; esac; done
  [ -e "$2" ] || die "$1 不存在：$2"; }
dir() { chk "$1" "$2"; [ -d "$2" ] || die "$1 须为目录：$2"; }
dir L "$L"
# 1) scan：进程表快照对照登记表。回收名单只取命令行含本 lab 专属 --user-data-dir="$L/…" 的进程（登记且 PID 相符的实例必在其中，PID 被复用的不取）；
#    登记行逐行核 4 格、特征与状态。M=reap 出回收名单，M=left 复核存活并按进程表改写登记状态（实例确认退出才记「已关」）；ps、awk 等查表进程按可执行名排除
BF="$B"; [ -f "$B" ] || BF=/dev/null
scan() { ps -axwwo pid=,args= | awk -v L="$L" -v B="$BF" -v ME="$$" -v M="$1" -v T="$B.tmp" '
  function trim(s) { gsub(/^[ \t]+|[ \t]+$/, "", s); return s }
  function row(line,   f, pid, feat, st, udd) {
    if (split(line, f, "|") != 6) { print "ROW BAD: 列数须为 4（格内不得有竖线）：" line; nb++; return }
    pid = trim(f[2]); feat = trim(f[4]); st = trim(f[5]); udd = feat
    if (pid !~ /^[0-9]+$/) { print "ROW BAD: PID 须为整数：" line; nb++; return }
    if (index(udd, "--user-data-dir=") != 1) { print "ROW BAD: 特征须以 --user-data-dir=<全路径> 起头：" line; nb++; return }
    sub(/^--user-data-dir=/, "", udd); sub(/[ \t].*$/, "", udd)
    if (index(udd, L "/") != 1) { print "ROW BAD: 特征不在本 lab 下：" line; nb++; return }
    if (st != "在用" && st != "已关") { print "ROW BAD: 状态须为 在用 或 已关：" line; nb++; return }
    reg[pid] = 1; rp[++nr] = pid; ru[nr] = udd; rs[nr] = st }
  BEGIN { while ((getline line < B) > 0) if (line ~ /^[|][[:space:]]*[0-9]+/) row(line); close(B) }
  $1 ~ /^[0-9]+$/ {
    args = $0; sub(/^[ ]*[0-9]+[ ]+/, "", args); exe = args; sub(/[ ].*$/, "", exe)
    if (exe ~ /(^|\/)(ps|awk|gawk|mawk|nawk|grep|egrep|fgrep|ugrep|rg|sed|pkill)$/) next
    cmd[$1] = " " args " " }
  END {
    if (!(ME in cmd)) { print "PS BLIND: 进程表读不到本脚本自身（PID " ME "），无法判定"; exit }
    tok = " --user-data-dir=" L "/"
    for (p in cmd) if (index(cmd[p], tok)) print (M == "reap" ? "REAP: " : "LEFT: ") p
    for (i = 1; i <= nr; i++) {
      p = rp[i]; live = ((p in cmd) && index(cmd[p], " --user-data-dir=" ru[i] " ") > 0)
      if (!live && (p in cmd)) print "PID REUSED: " p "（登记 PID 已被其他进程占用，不回收）"
      if (!live) continue
      open[p] = 1
      if (M == "reap" && rs[i] == "已关") print "ROW STALE: " p "（登记为已关但仍在运行）"
      if (M == "left") print "ROW OPEN: " p }
    print "REGISTERED ROWS: " (nr + 0) " ROW BAD: " (nb + 0)
    if (M == "left" && nr > 0) {
      while ((getline line < B) > 0) {
        if (line ~ /^[|][[:space:]]*[0-9]+/ && split(line, f, "|") == 6 && (trim(f[2]) in reg)) print f[1] "|" f[2] "|" f[3] "|" f[4] "| " ((trim(f[2]) in open) ? "在用" : "已关") " |" f[6] > T
        else print line > T }
      close(T) } }'; }
pre=$(scan reap)
printf '%s\n' "$pre" | command grep -E '^(REAP|ROW STALE)'
case "$pre" in *'PS BLIND:'*) printf '%s\n' "$pre" | command grep '^PS BLIND:'; echo "ABORT: 进程表不可读，未回收任何进程"; exit 1 ;; esac
list=$(printf '%s\n' "$pre" | sed -n 's/^REAP: //p')
for p in $list; do case "$p" in ''|*[!0-9]*) continue ;; esac; pkill -TERM -P "$p" 2>/dev/null || true; kill -TERM "$p" 2>/dev/null || true; done
[ -n "$list" ] && sleep 1
for p in $list; do case "$p" in ''|*[!0-9]*) continue ;; esac; kill -0 "$p" 2>/dev/null && { pkill -KILL -P "$p" 2>/dev/null || true; kill -KILL "$p" 2>/dev/null || true; }; done
# 2) 复核：再扫一次，仍命中的逐个报出；登记状态按进程表改写（存活记「在用」，退出记「已关」）；锁文件只在实例清零后清理
post=$(scan left)
[ -f "$B.tmp" ] && mv "$B.tmp" "$B"
printf '%s\n' "$post" | command grep -E '^(LEFT|ROW|PID REUSED|PS BLIND)'
n=$(printf '%s\n' "$post" | command grep -c '^LEFT: ')
u=$(printf '%s\n' "$post" | command grep -c '^ROW OPEN: ')
r=$(printf '%s\n' "$post" | sed -n 's/^REGISTERED ROWS: //p' | sed 's/ ROW BAD:.*//')
echo "REGISTERED ROWS: ${r:-0}"
echo "BROWSER LEFT COUNT: $n"
[ "${r:-0}" -gt 0 ] || echo "BROWSERS NONE（未登记过浏览器）"
echo "UNCLOSED ROWS: $u"
[ "$n" -eq 0 ] && rm -f "$D"/Singleton* 2>/dev/null || true
prob=$(printf '%s\n' "$pre" "$post" | command grep -E '^(PS BLIND|ROW BAD|LEFT|ROW OPEN)')
[ -z "$prob" ]
SH
```
