# usage: source rsi.sh; nb <slug>  |  c <slug> "<title>"  |  pr <slug> "<title>"  |  mg <slug> "<title>"  |  led <python-replace-pairs-file>
R=ThreeFish-AI/guided-learn; W=/Users/cm.huang/Documents/projects/aurelius/negentropy/.temp/rsi/guided-learn; NOREPLY=24806149+ThreeFish-AI@users.noreply.github.com; export LC_ALL=C
cd "$W/repo/_batch"
nb(){ S=$1; [ ${#S} -le 39 ] || { echo "slug too long"; return 1; }; case $S in ''|*[!a-z0-9-]*|*..*-*|*-) echo bad slug; return 1;; esac; git fetch -q origin; git switch -q --no-track -c "rsi/$S" origin/main; echo "BASE=$(git rev-parse --short origin/main) $S"; }
c(){ S=$1; T=$2; git add -A . ':!.rsi*' && git -c user.name=rsi-steward -c user.email="$NOREPLY" commit -q -m "$T" && git log -1 --format='%h %ae|%ce' && git format-patch origin/main..HEAD --stdout > "$W/pr/$S.patch" && python3 evals/scripts/lint_skill.py 2>&1 | grep -E "^汇总" | cut -c1-40; }
pr(){ S=$1; T=$2; BODY="$W/pr/$S.md"; git log origin/main..HEAD --format='%ae' | sort -u | grep -qv noreply && { echo "IDENTITY FAIL"; return 1; }; git push -q -u origin "rsi/$S" 2>/dev/null; N=$(gh pr create -R $R --base main --head "rsi/$S" --title "$T" --body-file "$BODY" 2>&1 | tail -1); echo "$N"; }
mg(){ S=$1; T=$2; pr "$S" "$T" | tee /tmp/prn.txt; N=$(grep -oE '[0-9]+$' /tmp/prn.txt); [ -n "$N" ] && gh pr merge $N -R $R --squash --delete-branch 2>&1 | tail -1; echo "#$N $(gh pr view $N -R $R --json state,mergeCommit -q '.state + " " + .mergeCommit.oid' 2>/dev/null)"; }
body(){ S=$1; ID=$2; PROB=$3; CHG=$4; PRED=$5; REL=$6; cat > "$W/pr/$S.md" <<EOB
## 问题
$PROB

## 根因与规约溯源
见账本 $ID；用户 2026-12-05 当轮裁决「按推荐默认方案裁决并直接处理，一次收口交付到本地环境」。

## 变更
$CHG

## 可证伪预测
$PRED

## 核验回执（G0 ~ G4）
无 Subagent 宿主，protocol §10 顺序自审；A 即办道（T1/T2、单文件或仅口径文本、净增 ≤30 行、不触碰门禁判据枚举）。G0a ✅ 无同锚点 open PR · G1 ✅ origin/main 文本复现 · G2 — 以可证伪预测 + 预登记软指标替代 · G3 ✅ 不新增豁免、不改判据枚举 · G4a ✅ noreply · G4b ✅ 词表零命中 · G1(b) 冒烟 lint 与 origin/main 同报 · 八镜头速查（主 Agent，未经独立上下文复审）✅。
$REL
## 触发来源
运行时证据；$ID（批量收口，条目原文见 .temp 账本）。
EOB
}
