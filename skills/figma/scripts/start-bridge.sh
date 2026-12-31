#!/usr/bin/env bash
# Windows 将 WSL 的 UNC 脚本视为远程文件。用本地临时副本执行，退出时清理。
set -euo pipefail
here=$(dirname -- "$(realpath -- "$0")")
temp_win=$(powershell.exe -NoLogo -NonInteractive -NoProfile -Command '[Console]::OutputEncoding=[Text.Encoding]::UTF8; [IO.Path]::GetTempPath()' | tr -d '\r')
temp_dir=$(wslpath -u "$temp_win")
script=$(mktemp --tmpdir="$temp_dir" 'figma-bridge.XXXXXXXX.ps1')
trap 'rm -- "$script"' EXIT
cp -- "$here/start-bridge.ps1" "$script"
powershell.exe -NoProfile -NonInteractive -NoLogo -File "$(wslpath -w "$script")" "$@"
