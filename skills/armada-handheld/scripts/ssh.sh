#!/bin/bash
# 掌机 ssh 包装：./ssh.sh '<命令>'  或  ./ssh.sh -t '<交互命令>'
set -u
HOST="${ARMADA_HOST:-192.168.31.239}"
KEY="${ARMADA_KEY:-$HOME/.ssh/armada_ed25519}"
# Windows 下密钥通常在 C:/Users/<you>/.ssh/
[ -f "$KEY" ] || KEY="/c/Users/wann1/.ssh/armada_ed25519"
exec ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=8 \
     -i "$KEY" "armada@$HOST" "$@"
