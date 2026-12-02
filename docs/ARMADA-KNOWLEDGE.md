# 掌机经验库（Armada OS / AYN Odin 2 Portal）

> 来源：AYN Odin 2 Portal / Armada OS 7.2.6 / aarch64 ｜ 更新：2026-12-01 ｜ 共 13 条
>
> 插件内以 `kb/armada.json` 加载；对话里命中关键词会直接给出成因与处置命令，低风险步骤可自动执行。

| id | 现象 |
|---|---|
| `decky-plugin-perm` | Decky 插件安装/卸载失败：Permission denied |
| `decky-plugin-list-stale` | 插件已删但 Decky 列表仍显示（带感叹号） |
| `decky-method-missing` | 前端报 'Plugin' object has no attribute 'xxx' |
| `steam-grid-art` | Steam 封面/图标写了不生效 |
| `steam-shortcut-wrong-exe` | Steam 快捷方式点开变成另一个程序 |
| `steam-cache-clear` | Steam 封面缓存顽固，改图无效 |
| `charge-led` | 充电指示灯：延迟点亮或过亮 |
| `large-upload` | 手机上传大文件失败（超过 20MB） |
| `readonly-usr` | 无法写入 /usr/local（只读根） |
| `sudo-whitelist` | 免密 sudo 可用命令清单 |
| `wiliwili-launch` | wiliwili 启动脚本为什么要建 /tmp 软链 |
| `service-user-env` | SSH 里 systemctl --user 无效 |
| `false-service-down` | 面板说「服务未运行」，但服务其实是 active |

## Decky 插件安装/卸载失败：Permission denied

**现象**：安装或卸载插件时报 [Errno 13] Permission denied: /var/home/armada/homebrew/plugins/<name>

**成因**：Decky 每次重启 plugin_loader 都会把 ~/homebrew/plugins 属主改回 root:root，用户态无法 move/删除

**处置**：
```bash
# [可自动] 该命令在 sudoers 白名单里免密
sudo -n chown -R armada:armada /var/home/armada/homebrew/plugins
# [需人工]
ls -ld /var/home/armada/homebrew/plugins/*
```

**验证**：属主变为 armada:armada 后重试安装/卸载即可成功

## 插件已删但 Decky 列表仍显示（带感叹号）

**现象**：插件目录已不存在，Decky 面板里仍显示该插件，图标带 ! 标记

**成因**：Decky 还残留 settings/data/logs 同名目录；且 Steam 的 CEF 页面缓存了插件列表

**处置**：
```bash
# [需人工]
rm -rf ~/homebrew/'settings/<name>' ~/homebrew/'data/<name>' ~/homebrew/'logs/<name>'
# [需人工]
sudo systemctl restart plugin_loader.service
# [需人工] CEF 缓存只能靠重启 Steam 清
steam -shutdown && (systemd-run --user --setenv=DISPLAY=:0 steam &)
```

**验证**：重启后列表不再出现该插件

## 前端报 'Plugin' object has no attribute 'xxx'

**现象**：面板点按钮后提示 Python Exception；日志里是 'Plugin' object has no attribute '<method>'

**成因**：改了 main.py 但没落到插件目录，或没重启 plugin_loader；前端调的是新方法，后端仍是旧模块

**处置**：
```bash
# [需人工] 确认方法真的在设备上的文件里
grep -c 'async def <method>' /var/home/armada/homebrew/plugins/workbuddy/main.py
# [需人工]
sudo systemctl restart plugin_loader.service
# [需人工]
journalctl -u plugin_loader.service --since '-3 min' | grep -A6 Traceback
```

**验证**：重启后按钮不再报错

## Steam 封面/图标写了不生效

**现象**：改了 config/grid 里的图，Steam 里毫无变化或显示纯色渐变

**成因**：文件名必须用 shortcuts.vdf 的 grid 字段（64 位整数），不是 appid；且要同时写 config/grid 与 appcache/librarycache

**处置**：
```bash
# [需人工] 读出该条目的 grid 值
python3 /tmp/vdf_dump.py | grep -A3 '<AppName>'
# [需人工]
cp 图 ~/.local/share/Steam/userdata/<uid>/config/grid/<grid>_header.png
# [需人工]
cp 图 ~/.local/share/Steam/appcache/librarycache/<grid>_header.png
# [需人工]
steam -shutdown && (systemd-run --user --setenv=DISPLAY=:0 steam &)
```

**验证**：重启 Steam 后首页卡片显示新图；详情页横幅用 _hero，首页卡片用 _header

## Steam 快捷方式点开变成另一个程序

**现象**：点 A 游戏却启动了 B 程序

**成因**：shortcuts.vdf 里该条目的 Exe 被改错（批量字符串替换容易误伤）

**处置**：
```bash
# [需人工] 看该条目的 Exe 是否指向正确脚本
python3 /tmp/vdf_dump.py | grep -B1 -A2 '<AppName>'
# [可自动]
改前先备份：cp shortcuts.vdf shortcuts.vdf.bak-$(date +%H%M)
```

**验证**：改回正确 Exe 并重启 Steam

## Steam 封面缓存顽固，改图无效

**现象**：反复改图、重启 Steam 后仍显示旧图或空白

**成因**：appcache/librarycache 里有旧的渲染缓存

**处置**：
```bash
# [需人工] 先备份再清；清空后所有游戏封面会重新下载几分钟
mv ~/.local/share/Steam/appcache/librarycache /tmp/librarycache.bak-$(date +%H%M)
# [可自动]
mkdir -p ~/.local/share/Steam/appcache/librarycache
```

**验证**：重启 Steam 后缓存重建

## 充电指示灯：延迟点亮或过亮

**现象**：插上电要等几秒才亮；或亮度过高刺眼

**成因**：power-led 的 trigger 被重置为 none，靠用户态轮询；内核 trigger 会把亮度拉到 255

**处置**：
```bash
# [需人工]
cat /sys/class/leds/power-led/trigger /sys/class/leds/power-led/brightness
# [可自动] 暗橙 45/511
sudo tee /sys/class/leds/power-led/trigger <<< none; echo '140 46 0' | sudo tee /sys/class/leds/power-led/multi_intensity; echo 45 | sudo tee /sys/class/leds/power-led/brightness
# [需人工] 事件驱动守护，闲置零 CPU
systemctl is-active charge-led.service
```

**验证**：插拔充电线，0.5 秒内点亮

## 手机上传大文件失败（超过 20MB）

**现象**：手机页面选大文件上传报错或一直失败

**成因**：原接口把文件 base64 塞进 JSON，内存受限；跨端口需 CORS

**处置**：
```bash
# [需人工] 流式上传服务端口
curl -s http://127.0.0.1:8791/health
# [需人工] 按需启动，闲置 10 分钟自退
systemctl --user status wb-upload
# [可自动] 唤醒上传服务
curl -s 'http://192.168.31.239:8790/i/<token>/wake'
```

**验证**：页面显示百分比进度，传完在 ~/WorkBuddy-inbox/<时间戳>/ 下

## 无法写入 /usr/local（只读根）

**现象**：安装脚本到 /usr/local/bin 失败；systemd 报 Failed at step EXEC

**成因**：Armada OS 使用 bootc 不可变根，/usr 只读

**处置**：
```bash
# [可自动]
mkdir -p ~/.local/bin && cp 脚本 ~/.local/bin/ && chmod 755 ~/.local/bin/脚本
# [需人工]
sudo sed -i 's#/usr/local/bin/#/var/home/armada/.local/bin/#' /etc/systemd/system/<unit>.service
```

**验证**：服务 ExecStart 指向用户目录后正常启动

## 免密 sudo 可用命令清单

**现象**：想用 sudo 但不确定是否需要密码

**成因**：系统预置了 sudoers 白名单

**处置**：
```bash
# [需人工] 无密码列出可用命令
sudo -n -l
```

**验证**：常见可用：chown -R armada:armada /var/home/armada/homebrew/plugins、systemctl restart/start/stop sddm

## wiliwili 启动脚本为什么要建 /tmp 软链

**现象**：直接运行 bin/wiliwili 报资源找不到

**成因**：程序内把资源路径编译成了 /tmp/wiliwili

**处置**：
```bash
# [可自动]
ln -sfn ~/.local/opt/wiliwili /tmp/wiliwili && LD_LIBRARY_PATH=~/.local/opt/wiliwili/lib:/ exec ~/.local/opt/wiliwili/bin/wiliwili
```

**验证**：启动后能加载界面与字体

## SSH 里 systemctl --user 无效

**现象**：ssh 会话里 systemctl --user start 报找不到总线，服务实际没起来

**成因**：缺少 XDG_RUNTIME_DIR

**处置**：
```bash
# [可自动]
export XDG_RUNTIME_DIR=/run/user/$(id -u) && systemctl --user restart <unit>
```

**验证**：服务状态变为 active

## 面板说「服务未运行」，但服务其实是 active

**现象**：插件面板显示「收件箱服务未运行」，但 systemctl 显示 active、端口也在监听

**成因**：报错的是调用方自己的代码，不是服务。典型：opener 懒加载把包装器当真实实现返回，open() 自调用形成 RecursionError，所有网络请求抛异常，被面板误判成服务挂了

**处置**：
```bash
# [需人工] 先确认服务与端口是否真的在
systemctl is-active wb-inbox.service; ss -ltnp | grep 8790
# [可自动] 直接打服务，通就说明不是服务的问题
curl -s --max-time 6 http://127.0.0.1:8790/healthz
# [需人工] 直接调插件函数，看栈：RecursionError/AttributeError 都在这一层暴露
cd /var/home/armada/homebrew/plugins/workbuddy && python3 -c "import importlib.util;spec=importlib.util.spec_from_file_location('m','main.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);print(m.inbox_info_sync())"
# [需人工]
journalctl -u plugin_loader.service --since '-3 min' | grep -B2 -A8 'RecursionError\|Traceback' | tail -30
```

**验证**：inbox_info_sync() 返回 ok=True 即修复；否则按栈里的具体异常改代码

## Vela 插件更新后定制全丢（面板/按钮/镜像退回原版）

**现象**：Vela 插件升过级之后：面板底部的「自动检查更新」开关没了、系统文件按钮手柄一聚焦就变回白色、排除游戏开关不亮、抓不到安装脚本（gh-proxy.com 全断）

**成因**：插件每次升级都用原版文件覆盖，本机定制随之丢失；0.15.7-cn2 起系统文件/排除列表逻辑挪进 main.py 的 CN_* 段和 dist/index.js。定制改动统一由幂等补丁脚本承载（vela-npu 仓库 patches/vela_restore_patch.py）

**处置**：
```bash
# [可自动] 拉最新补丁脚本；raw 拉不动就走 ghfast.top 镜像
curl -fsSL https://raw.githubusercontent.com/wann1216/vela-npu/main/patches/vela_restore_patch.py -o /tmp/vela_restore_patch.py
# [可自动] 幂等：已应用的项自动跳过，重复跑无副作用
python3 /tmp/vela_restore_patch.py /var/home/armada/homebrew/plugins/Vela
# [可自动] 重启加载器让前端生效（sudoers 白名单免密）
sudo -n /usr/bin/systemctl restart plugin_loader
# [需人工] 出问题时比对备份 /var/tmp/vela-*.bak-cn2-*
sha256sum /var/home/armada/homebrew/plugins/Vela/main.py /var/home/armada/homebrew/plugins/Vela/dist/index.js
```

**验证**：面板：排除开关在最上面、更新开关状态保持、系统文件卡片 n/n、按钮齐了变灰；日志有 Vela ready

## NPU 系统包下载慢/卡住（141.8MB 直连干等）

**现象**：点「安装系统文件包」后长时间不动、或报 download failed / TLS unexpected eof；实测直连 GitHub 均速只有 1.4~2.5MB/s

**成因**：官方 install-vela-npu.sh 对 141.8MB 的 vela-npu-sysext-26.raw 只有一条直连 GitHub 的 curl，无弃源逻辑。新版补丁的 CN_NPU_CMD 已改为 ghfast.top/ghproxy.net/直连三源轮转 + 断点续传 + 12 秒无速度弃源，sha256 校验后 --local 交给官方脚本

**处置**：
```bash
# [需人工] 手动抢包：ghfast 不通就换 ghproxy.net 前缀或直连；-C - 断点续传
curl -fL --connect-timeout 10 --speed-limit 50000 --speed-time 12 -C - -o /tmp/vela-npu.raw https://ghfast.top/https://github.com/zrprod9-cmyk/vela/releases/latest/download/vela-npu-sysext-26.raw
# [需人工] 校验值从安装脚本 IMAGE_SHA256= 行读取（随版本变）
echo '8eea45f428f5ac886ad7f87e7e73c578dfdb0923fefcbcf6e978d8771427e8db  /tmp/vela-npu.raw' | sha256sum -c --status
# [需人工] 用本地包安装；无 dsp_a 分区时前置 VELA_NPU_PART=/tmp/dsp.img（见 vela-npu-dsp 条）
bash /tmp/vela-npu.sh --force --local /tmp/vela-npu.raw
```

**验证**：sha256 一致；面板 5/5 全绿、按钮灰化；守护进程 fsr4npud --backend qnn 在跑（pgrep -af fsr4npud）

## 面板开关存不上/按钮显示「更新剩下的 NaN 项」

**现象**：自动更新开关打开、重进面板又是关；系统文件按钮显示「更新剩下的 NaN 项」且装完不变灰；排除游戏开关永远显示未选中

**成因**：后端 _run() 统一返回 {ok:true,data:...}，而中文版的 cn* 前端调用用裸 callable 直读 r.auto/r.list/r.installed——读在信封层恒 undefined。补丁里的 _cnUnwrap 统一解出 data 即修复

**处置**：
```bash
# [需人工] 先看设置真存下来没有（{"auto": true} 说明写入正常，坏的是读）
cat /var/home/armada/.local/share/vela/cn-update.json
# [可自动] 重跑补丁（含 _cnUnwrap 解包项）；脚本没有就先按 vela-cn-patch 条拉取
python3 /tmp/vela_restore_patch.py /var/home/armada/homebrew/plugins/Vela
# [可自动]
sudo -n /usr/bin/systemctl restart plugin_loader
```

**验证**：开关重进保持原值；卡片显示 n/n；5/5 时按钮变灰；排除开关与实际排除状态一致

## NPU 包装好了但游戏不超分/不插帧

**现象**：系统文件 5/5 全绿、fsr4npud 守护进程在跑，进游戏画面却没超分/没插帧

**成因**：装 NPU 包只是准备好运行环境；每个游戏要在 Vela 面板里选好超分/补帧模式（写进启动项），且不在「从 Vela 排除此游戏」列表里，重启游戏才生效

**处置**：
```bash
# [可自动] 确认守护进程在跑且 --backend qnn
pgrep -af fsr4npud | head -2
# [需人工] 确认该游戏没被排除（排除会 strip 启动项）
cat /var/home/armada/.local/share/vela/exclude.json
# [需人工] 图清单应为 37 个，少一个就 fallback QAT（每帧慢 3~4ms）
systemctl cat vela-npu.service | grep -o 'graphs [^ ]*' | tr ',' '\n' | wc -l
```

**验证**：面板游戏卡片 NPU 状态点亮；游戏配置 status.json 的 npuMs 增长、日志 frames 计数增长；实测画面变清晰/帧数翻倍

## Vela 自动更新把中文版覆盖成上游英文版

**现象**：点了插件里的更新按钮后界面变回英文原版，排除列表/系统文件面板等中文版增补全没了

**成因**：「系统」页里上游自带的 UpdateSection 指向 zrprod9-cmyk/vela（updater.py REPO），它发布的 zip 是原版。中文版认 wann1216/vela-cn 的 release（版本号形如 0.15.7-cn2）

**处置**：
```bash
# [需人工] 确认更新指向：中文版 CN_REPO=wann1216/vela-cn
grep -n 'REPO =\|CN_REPO =' /var/home/armada/homebrew/plugins/Vela/main.py /var/home/armada/homebrew/plugins/Vela/py_modules/updater.py
# [可自动] 补丁会删掉指向上游的 UpdateSection，杜绝误覆盖
python3 /tmp/vela_restore_patch.py /var/home/armada/homebrew/plugins/Vela
```

**验证**：面板版本号为 x.y.z-cnN；更新按钮/开关只指向 wann1216/vela-cn；NPU 系统包仍指向上游 release（这个是对的）

## Decky 面板文字压住卡片/对话框

**现象**：面板里提示文字压在卡片/对话框上边缘，或文字与框重叠

**成因**：典型是历史负 margin（如 margin-top:-6px 的间距补丁）遇上新加的边框/背景：盒子带上 border 后整体上移顶进文字；加边框忘了 box-sizing:border-box 也会把盒子悄悄撑大

**处置**：
```bash
# [可自动] 先找负边距
grep -n 'marginTop: "-\|margin: "-' /var/home/armada/homebrew/plugins/*/dist/index.js /var/home/armada/homebrew/plugins/*/plugin/index.js 2>/dev/null
# [需人工] 带 border/padding 的盒子应有 box-sizing:border-box
grep -n 'boxSizing' /var/home/armada/homebrew/plugins/*/dist/index.js 2>/dev/null | head
```

**验证**：负边距去掉、box-sizing 补齐后，文字与卡片分开不再压字
