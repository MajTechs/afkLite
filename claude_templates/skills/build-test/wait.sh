#!/usr/bin/env bash
# wait.sh <name> [timeout_s] — block until <name>'s status is OK/FAILED, then print the tail.
set -u
name="${1:?usage: wait.sh <name> [timeout_s]}"; timeout="${2:-3600}"
dir="${AGENTICKIT_STATUS_DIR:-.agentickit/status}"
st="$dir/$name.status"; log="$dir/$name.log"
end=$(( $(date +%s) + timeout ))
while :; do
  s=$(cat "$st" 2>/dev/null || echo MISSING)
  [ "$s" = OK ] && { echo "[$name] OK"; tail -n 20 "$log" 2>/dev/null; exit 0; }
  [ "$s" = FAILED ] && { echo "[$name] FAILED"; tail -n 60 "$log" 2>/dev/null; exit 1; }
  [ "$(date +%s)" -ge "$end" ] && { echo "[$name] TIMEOUT after ${timeout}s"; exit 2; }
  sleep 3
done
