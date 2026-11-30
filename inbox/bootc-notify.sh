#!/bin/bash
# bootc 自动更新后记一笔，便于事后确认「它到底有没有悄悄换系统」。
# 挂在 bootc-fetch-apply-updates.service 的 ExecStartPost。
LOG=/var/home/armada/.local/share/workbuddy-decky/bootc-updates.log
mkdir -p "$(dirname "$LOG")"
STAGED=$(/usr/bin/bootc status 2>/dev/null | awk '/staged:/{print $2}' | head -1)
VER=$(/usr/bin/bootc status 2>/dev/null | awk '/version:/{print $2; exit}')
if [ -n "$STAGED" ] && [ "$STAGED" != "null" ]; then
    printf '%s staged=%s current=%s  ← 下次重启会生效\n' "$(date '+%F %T')" "$STAGED" "$VER" >> "$LOG"
    # 写个标记，网页端能一眼看到
    printf '%s' "$STAGED" > /var/home/armada/.local/share/workbuddy-decky/bootc-staged-version
else
    printf '%s 无更新 current=%s\n' "$(date '+%F %T')" "$VER" >> "$LOG"
fi
# 日志只留最近 200 行
tail -n 200 "$LOG" > "$LOG.tmp" 2>/dev/null && mv "$LOG.tmp" "$LOG"
chown -R armada:armada "$(dirname "$LOG")" 2>/dev/null
