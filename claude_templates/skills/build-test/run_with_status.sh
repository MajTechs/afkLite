#!/usr/bin/env bash
# run_with_status.sh <name> <command...> — run a command, log it, and write a one-word status.
# Agents poll the status file with wait.sh instead of sleeping blindly (UPGRADES §55).
set -u
name="${1:?usage: run_with_status.sh <name> <command...>}"; shift
dir="${AGENTICKIT_STATUS_DIR:-.agentickit/status}"
mkdir -p "$dir"
log="$dir/$name.log"; st="$dir/$name.status"
echo RUNNING > "$st"
( "$@" > "$log" 2>&1; rc=$?; [ $rc -eq 0 ] && echo OK > "$st" || echo FAILED > "$st"; exit $rc ) &
echo "started $name (pid $!) → log $log status $st"
