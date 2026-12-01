---
name: armada-handheld
description: AYN Odin 2 Portal（Armada OS 7.2.6）掌机的通用操作经验——SSH 连接与提权、Decky 插件安装/汉化/重载、Go 原生编译与 deb/绿色包打包、GTK+WebKit 页面离屏截图验证、systemd 与日志排错，以及踩过的坑。凡涉及"掌机""odin""armada""decky 插件""steamos 类设备"的请求都应加载本技能。
---

# Armada 掌机操作手册

> 目标：不需要重新摸索，照着配方直接执行。

## 1. 设备与环境

| 项 | 值 |
|---|---|
| 设备 | AYN Odin 2 Portal · `cat /proc/device-tree/model` = `AYN Odin 2 Portal Armada 20261109.dfed5d6` |
| 系统 | Armada OS **7.2.6**（Fedora 系，`rpm-ostree`，不是 pacman） |
| SoC / GPU / NPU | SM8550（骁龙 8 Gen 2）· Adreno 740 · NPU **v73** |
| SSH | `ssh -i C:/Users/wann1/.ssh/armada_ed25519 armada@192.168.31.239`（DHCP，IP 会变，先 ping） |
| 密码 | `armada`（也是 sudo 密码）；**root 不允许直接登录** |
| 家目录 | `/var/home/armada`（`~` 即此，不是 `/home/armada`） |
| Go | `/var/home/armada/go/bin`（`export PATH=$PATH:~/go/bin`，go1.26.x） |
| Python | 3.14（`/usr/bin/python3`）；GTK4 + WebKit6（`gi.repository`）可用 |
| Decky | 插件在 `~/homebrew/plugins/<目录名>`，服务 `plugin_loader.service` |

**密钥纪律**：不要新生成密钥对——掌机只授权了 `armada_ed25519`。私钥只在本地 `~/.ssh/`，**不入任何仓库**。

## 2. 连接与提权

```bash
ping -n 2 192.168.31.239                     # IP 变了先扫

ssh -o BatchMode=yes -o StrictHostKeyChecking=no \
    -i C:/Users/wann1/.ssh/armada_ed25519 armada@192.168.31.239 '<命令>'

ssh ... 'echo armada | sudo -S <命令>'         # 插件目录 / systemd 需要 sudo
```

**坑**：在 Windows 的 bash 里给 ssh 传带 `$HOME`、引号、括号的复杂命令会炸语法错误。
**做法**：`ssh ... 'bash -s' <<'EOF' ... EOF`（heredoc 用单引号，避免本地展开）。

## 3. 常用配方

### 3.1 传文件 / 替换文件（带备份）

```bash
scp -i C:/Users/wann1/.ssh/armada_ed25519 local_file armada@192.168.31.239:/tmp/
ssh ... 'cp -a TARGET TARGET.bak-$(date +%H%M%S); cp /tmp/local_file TARGET; ls -l TARGET'
```
改完必须重启对应进程/服务才生效（热替换文件不生效）。

### 3.2 安装 / 更新 Decky 插件

```bash
# 1) 打包（外层套一层插件目录）
tar czf plugin.tar.gz -C <父目录> <插件目录>

# 2) sudo 安装 + 备份旧版
ssh ... 'echo armada | sudo -S bash -c "
  P=/var/home/armada/homebrew/plugins
  cd \$P && [ -d <名> ] && mv <名> .<名>-bak-\$(date +%m%d%H%M)
  rm -rf /tmp/vx && mkdir -p /tmp/vx && tar xzf /tmp/plugin.tar.gz -C /tmp/vx
  cp -a /tmp/vx/<目录> \$P/<名> && chown -R armada:armada \$P/<名>
"'

# 3) 重载并看日志
ssh ... 'echo armada | sudo -S systemctl restart plugin_loader'
sleep 8
ssh ... 'journalctl -u plugin_loader -n 25 --no-pager | grep -iE "ready|error|traceback"'
```
判断成功：日志出现 `<插件> ready` 或设备识别行，而不是只有 "loaded"。

### 3.3 插件汉化（前端打包产物）

Decky 插件通常把文案内嵌在 `dist/index.js`：

- 有的用 i18n 表：`"key.name": "English text"` —— 用正则按 key 精确替换值，**不要整段替换**；
- 有的写死在 JSX 里：`children: "Some text"` —— 这类最容易漏，搜大写开头的英文句子逐条改；
- `plugin.json` 的 `publish.description` 会显示在 Decky 插件列表，也要改；
- Python 侧（`main.py`）多半只有 docstring，先 grep 确认有没有真正返回给 UI 的字符串。

改完重启 `plugin_loader`，并确认界面文案生效（见 3.5 截图验证）。

### 3.4 在掌机上编译 Go + 打包 deb

```bash
ssh ... 'cd ~/<项目> && export PATH=$PATH:~/go/bin && go build -o /tmp/out ./cmd/<入口>'
ssh ... 'cd ~/.local/bin && cp -a <bin> <bin>-bak-$(date +%H%M%S) && install -m755 /tmp/out <bin> && <bin> version'
```
打包脚本（deb + 绿色 zip）用 bash 写好 scp 上去跑；**CRLF 必须先转**：
`sed -i "s/\r$//" /tmp/build.sh`。

### 3.5 离屏截图验证 GTK/WebKit 页面

没有屏幕也能看界面：GTK4 + WebKit6 渲染后 `get_snapshot`。

```python
import threading, time, gi
gi.require_version("Gtk","4.0"); gi.require_version("WebKit","6.0")
from gi.repository import GLib, Gtk, WebKit
# import 目标应用的 app.py → 起内置 HTTP 服务
# 全屏窗口 load_uri("http://127.0.0.1:<port>/")
# GLib.timeout_add 里 evaluate_javascript(...) 触发交互
# wv.get_snapshot(...).save_to_png("shot.png")
```
必须 `DISPLAY=:0`（`DISPLAY=:0 timeout 40 python3 -`）；图存掌机后再 scp 回来。
模板：`scripts/shot_webview.py`。

### 3.6 排错顺序

```
ping → ssh 能登 → 进程在不在（pgrep -af）→ 端口通不通（curl -s -o /dev/null -w "%{http_code}" <url>）
→ 应用日志（~/.local/state/*.log）→ systemd（journalctl -u plugin_loader / -u <svc>）
```

## 4. 踩过的坑（都实际验证过）

1. **GitHub release 直链被墙**：`github.com/.../releases/download/...` 用 curl 返回空（exit 52）。
   改用 API：`GET /repos/{o}/{r}/releases/assets/{id}` + `Accept: application/octet-stream` + token。
2. **`git push` 不可用**（代理 502 / schannel 断连）：一律走 REST API（建仓、contents、release）。
3. **空仓库不能直接用 git data API**：`git/blobs` 会 409 `Git Repository is empty` —— 先用 Contents API 建首个文件。
4. **Decky 插件目录 root 所有**：不带 sudo 的 `mv/cp` 报 `Permission denied`。
5. **插件目录名 ≠ 插件名**：系统同步/重装后目录可能改名（实际遇到过换名的情况）。**改动前先 `ls ~/homebrew/plugins` 确认真实目录名**。
6. **Windows 编辑的 .sh 是 CRLF**：`set -euo pipefail\r` 报 `invalid option name`，先 `sed -i "s/\r$//"`。
7. **WebKit 缓存**：静态文件会被缓存，改了前端还是旧版。响应加 `Cache-Control: no-store`。
8. **大文件下载走系统代理会 502**：必要时 `env -u http_proxy -u https_proxy`。
9. **Android 交叉编译**：`GOOS=android` 同时满足 `linux` 构建标签 → 所有 `*_linux.go` 要加 `&& !android`，并补 `*_android.go`（渲染/音频/输入/解码/平台各一份）。
10. **pkill 别自杀**：用 `pkill -f "[o]penlist-app/app.py"`（方括号防匹配到自身 shell）。
11. **NPU 相关日志判读**：出现设备识别行（`npu: True` 之类）+ `ready` 才算真的起来了。
12. **Go 报 `GOPATH and GOROOT are the same directory`**：warning 可忽略，不影响构建。

## 5. 相关脚本

- `scripts/ssh.sh` —— 带默认密钥与 IP 的 ssh 包装（`./ssh.sh '<cmd>'`）
- `scripts/deploy.sh` —— scp 到掌机 + 自动备份 + 可选重启命令
- `scripts/decky_install.sh` —— 插件 sudo 安装 + 重载 + 日志检查
- `scripts/shot_webview.py` —— GTK WebKit 页面截图模板

## 6. 注意

- 掌机是日常在用的设备：**重启服务、替换二进制前先说明**，不要随手 `pkill` 掉正在跑的游戏会话。
- 涉及 sudo 的路径（插件、systemd）必须显式 `echo armada | sudo -S`，不要假设免密。
- 覆盖/删除类操作一律先备份成 `.<名>-bak-<时间戳>`。
