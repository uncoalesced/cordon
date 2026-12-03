#!/usr/bin/env bash
# Engineered by uncoalesced
# Privacy gate for tests/golden: prints a hit count per check; every count must be 0.
# Names come from this machine's environment, so none are written down here.
set -u
cd "${1:-$(dirname "$0")/../tests/golden}" || exit 2
user="${USERNAME:-${USER:-}}"
host="${COMPUTERNAME:-$(hostname)}"
count() { grep -rIiEo -- "$1" . | wc -l | tr -d ' '; }

total=0
report() { echo "$1: $2"; total=$((total + $2)); }
for word in $user $host; do
  [ ${#word} -ge 3 ] && report "name '${word:0:1}***'" "$(count "$word")"
done
short=$(echo "$user" | tr -d ' ' | cut -c1-6)
[ ${#short} -ge 3 ] && report "8.3 short name '${short:0:1}***~'" "$(count "$short~")"
report "email" "$(grep -rIEo '[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}' . | grep -vc ':git@')"
# Files are JSON, so a Windows separator is `\\` (a lone backslash is an escape such as `f:\n`).
# Pseudonyms are spelled from j, q and digits only, so a first path component holding any other
# letter is real text.
report "drive path with a real first component" "$(grep -rIoE '(^|[^A-Za-z])[A-Za-z]:([\\][\\]|/)[^\\/" ]*[a-ik-pr-zA-IK-PR-Z]' . | wc -l | tr -d ' ')"
report "unix home path" "$(count '/(home|Users)/[A-Za-z]')"
report "Users\\<name>" "$(grep -rIiEo 'Users(\\\\|/)[A-Za-z]+' . | grep -viE 'Users(\\\\|/)(Public|Default)' | wc -l | tr -d ' ')"
report "token-like" "$(count 'sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_|AKIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}|Bearer [A-Za-z0-9._~+/=-]{8,}')"
# What the source project contains: vault/drive folders, temp session dirs, its own code.
for needle in 'Phile' 'Heafod' 'google drive' 'AppData' 'Temp(\\\\|/)claude' 'parentheses' 'from model import' 'checkpoint'; do
  report "content '$needle'" "$(count "$needle")"
done
echo "total hits: $total"
echo "fixture bytes: $(cat ./*/* | wc -c | tr -d ' ')"
[ "$total" -eq 0 ]
