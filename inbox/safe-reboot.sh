#!/bin/bash
# 远程重启：先唤醒假休眠再重启。
#
# 为什么要这个：fake 假休眠期间 systemd-suspend.service 一直处于 activating
# （它在跑 `fake-suspend sleep` 等电源键），此时下发 reboot 会被 logind 拒绝：
#   Call to Reboot failed: Action suspend already in progress, refusing requested reboot operation
# 这不是故障，是 systemd 在防止「休眠中途重启」。先唤醒再重启即可。
set -u
if [ -f /run/armada/fake-suspend.active ]; then
    echo "[safe-reboot] 检测到假休眠，先唤醒"
    sudo -n /usr/libexec/armada/fake-suspend wake 2>&1 | tail -2
    for _ in $(seq 1 20); do
        [ -f /run/armada/fake-suspend.active ] || break
        sleep 0.3
    done
    sleep 1
fi
DRY=0
for a in "$@"; do case "$a" in --dry|-n) DRY=1;; esac; done
if [ "$DRY" = "1" ]; then
    echo "[safe-reboot] --dry：不动手重启，当前状态=$(sudo -n /usr/libexec/armada/fake-suspend status 2>&1)"
    exit 0
fi
echo "[safe-reboot] 下发重启"
sudo -n /usr/bin/systemctl reboot
