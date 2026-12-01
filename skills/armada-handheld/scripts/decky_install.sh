#!/bin/bash
# 安装/更新 Decky 插件：./decky_install.sh <本地插件目录> [远端目录名]
# 例：./decky_install.sh ./upscale Vela
set -eu
SRC="$1"; NAME="${2:-$(basename "$SRC")}"
DIR="$(cd "$(dirname "$0")" && pwd)"
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
tar czf "$TMP/plugin.tar.gz" -C "$(dirname "$SRC")" "$(basename "$SRC")"
scp -q -o StrictHostKeyChecking=no -i "${ARMADA_KEY:-/c/Users/wann1/.ssh/armada_ed25519}" \
    "$TMP/plugin.tar.gz" "armada@${ARMADA_HOST:-192.168.31.239}:/tmp/plugin.tar.gz"
"$DIR/ssh.sh" "echo armada | sudo -S bash -c '
  P=/var/home/armada/homebrew/plugins
  cd \$P
  [ -d \"$NAME\" ] && mv \"$NAME\" \".$NAME-bak-\$(date +%m%d%H%M)\"
  rm -rf /tmp/vx && mkdir -p /tmp/vx && tar xzf /tmp/plugin.tar.gz -C /tmp/vx
  cp -a /tmp/vx/\"$(basename "$SRC")\" \$P/\"$NAME\"
  chown -R armada:armada \$P/\"$NAME\"
  systemctl restart plugin_loader
'"
sleep 8
"$DIR/ssh.sh" "journalctl -u plugin_loader -n 25 --no-pager | grep -iE 'ready|error|traceback' | tail -8"
