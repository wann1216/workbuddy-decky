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
