#!/usr/bin/env bash
set -euo pipefail

fail() {
    printf '错误：%s\n' "$*" >&2
    exit 1
}

mode=install
if (( $# )); then
    [[ $# == 1 && $1 == --check ]] || fail "用法：$0 [--check]"
    mode=check
fi

repo=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
[[ ${HOME:-} == /* && -d $HOME ]] || fail 'HOME 必须指向现有的主目录'
for parent in "$HOME/.codex" "$HOME/.codex/references" "$HOME/.agents" "$HOME/.agents/skills"; do
    [[ ! -L $parent && ( ! -e $parent || -d $parent ) ]] || fail "请先核对父目录：$parent"
done

# 先核对所有路径，避免遇到后面的冲突时已经改动了前面的路径。
sources=()
targets=()
plan_link() {
    local src=$1 dst=$2
    if [[ -L $dst ]]; then
        [[ $dst -ef $src ]] || fail "链接已失效或指向其他位置：$dst"
        printf '已就绪：%s -> %s\n' "$dst" "$src"
    elif [[ -e $dst ]]; then
        fail "已有文件或目录，请先核对并移走：$dst"
    elif [[ $mode == check ]]; then
        fail "缺少链接：$dst"
    else
        sources+=("$src")
        targets+=("$dst")
    fi
}

for file in AGENTS.md references/feishu.md references/flowchart.md; do
    src="$repo/global/$file"
    [[ -f $src && -r $src && ! -L $src ]] || fail "需要可读的源文件：$src"
    plan_link "$src" "$HOME/.codex/$file"
done

shopt -s nullglob
skills=("$repo"/skills/*/)
(( ${#skills[@]} )) || fail "未找到个人技能目录：$repo/skills"
for dir in "${skills[@]}"; do
    src=${dir%/}
    [[ ! -L $src && -f $src/SKILL.md && -r $src/SKILL.md && ! -L $src/SKILL.md ]] ||
        fail "需要真实的技能目录和可读的 SKILL.md：$src"
    plan_link "$src" "$HOME/.agents/skills/${src##*/}"
done

# 不覆盖检查后新出现的内容，也不向同名目录内部写入。
for i in "${!targets[@]}"; do
    dst=${targets[i]}
    mkdir -p -- "${dst%/*}"
    ln -sT -- "${sources[i]}" "$dst"
    printf '已创建：%s -> %s\n' "$dst" "${sources[i]}"
done
