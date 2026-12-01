#!/bin/bash
# 传文件到掌机：./deploy.sh <本地文件> <远端路径> [重启命令]
set -eu
LOCAL="$1"; REMOTE="$2"; RESTART="${3:-}"
DIR="$(cd "$(dirname "$0")" && pwd)"
[ -f "$LOCAL" ] || { echo "本地文件不存在: $LOCAL"; exit 1; }
BASE="$(basename "$LOCAL")"
"$DIR/ssh.sh" "mkdir -p \"$(dirname "$REMOTE")\""
scp -q -o StrictHostKeyChecking=no -i "${ARMADA_KEY:-/c/Users/wann1/.ssh/armada_ed25519}" \
    "$LOCAL" "armada@${ARMADA_HOST:-192.168.31.239}:/tmp/$BASE"
"$DIR/ssh.sh" "cp -a \"$REMOTE\" \"$REMOTE.bak-\$(date +%H%M%S)\" 2>/dev/null || true; cp /tmp/$BASE \"$REMOTE\"; ls -l \"$REMOTE\""
if [ -n "$RESTART" ]; then "$DIR/ssh.sh" "$RESTART"; fi
