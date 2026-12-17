# workbuddy-decky · 掌机侧边面板里的 WorkBuddy

> **仓库地址**：https://github.com/wann1216/workbuddy-decky  
> 配套项目：[migu-steam](https://github.com/wann1216/migu-steam)


在 SteamOS / Armada OS 类游戏模式的 Decky 侧边面板（QAM）里直接和 WorkBuddy 对话，
并且可以**用手机扫码当键盘**：文字和附件从手机发到本机，自动进入对话。

> 为什么不是官方客户端：这类设备是 Linux/SteamOS 系，装不了 WorkBuddy 桌面客户端；
> 所以做的是一个 Decky 插件 + 一个局域网收件箱服务。

---

## v1.1.2：对话滚动条加宽内移（2026-12-17）

掌机用模拟鼠标时，「对话」区域右侧的滚动条太细、太贴面板边缘，按不到也拖不动。
现在滚动条加宽到 18px、轨道/滑块配色加深、滑块最小 48px 高，容器右侧再留 8px 边距。
踩坑：Steam QAM 的 BasicUI 有一条全局 `::-webkit-scrollbar { display: none }`，会把自定义滚动条一起隐藏，
所以 `.wb-chat-scroll::-webkit-scrollbar(-track/-thumb)` 必须 `display: block !important`（并加 `!important` 宽度）才能顶出来；
同时不要设标准 `scrollbar-color/scrollbar-width`（Chromium 一旦设置就会忽略 `::-webkit-scrollbar` 定制）。
只改前端样式（`plugin/index.js` 的 `.wb-chat-scroll` CSS + `scrollStyle.marginRight`），不动数据和后端。

---

## v1.1.0：对话里发 GitHub 链接直接装插件

在 WorkBuddy 对话框里粘一个仓库地址（如 `https://github.com/DeckThemes/SDH-CssLoader`），
它会自己判断这个 release 是什么、用正确的方式装：

| release 里的东西 | 判定 | 动作 |
|---|---|---|
| zip 且内含 `plugin.json` | Decky 插件包 | 解压到 `~/homebrew/plugins/<id>`，旧版备份 `.bak-<时间戳>` |
| `*-source.zip` / `.tar.gz` | 源码 | 拒绝，说明需要构建 |
| `.deb/.rpm/.AppImage/.exe` | 系统包/二进制 | 拒绝，说明不是 Decky 插件 |
| 没有 asset | 只有 tag | 明确提示"没有可安装产物" |

判定不看文件名，而是**下载 zip 后打开看里面有没有 `plugin.json`**（`gh_installer.inspect_archive`），
所以 `xxx-linux.zip` 这种模糊命名也不会误判。装完自动重启 Decky。

实现：`plugin/gh_installer.py`（独立模块，可单独跑 `python3 gh_installer.py plan <url>`）+
`main.py` 里的 `gh_plan` / `gh_install` 两个方法 + `index.js` 里 `sendText()` 的链接识别。

踩坑：**Decky 的插件沙箱不会把插件目录加进 `sys.path`**，直接 `import gh_installer` 会
`ModuleNotFoundError`，而且会让整个插件后端起不来（面板所有按钮卡住）。要在 main.py 开头手动补：

```python
_PLUGIN_DIR = _os.path.dirname(_os.path.abspath(__file__))
if _PLUGIN_DIR not in _sys.path:
    _sys.path.insert(0, _PLUGIN_DIR)
import gh_installer
```

## 一、当前状态

| 能力 | 状态 |
|---|---|
| 面板内对话（自带 API Key、多提供方切换） | ✅ 可用 |
| 仓库不预置任何模型（`DEFAULT_PROVIDERS = {}`） | ✅ 可用 |
| 更新插件不会动你已配的提供方与 key | ✅ 可用 |
| 手机扫码 → 输入文字 → 自动进对话 | ✅ 可用 |
| 手机端看对话记录（与面板同一份数据） | ✅ 可用 |
| 手机传附件 → 存到掌机 → 路径自动带进消息 | ✅ 可用 |
| 二维码显示在面板里 | ✅ 可用 |
| 插件自动更新（面板底部开关，拉 GitHub 最新正式版） | ✅ 可用 |
| 网页端直接对话（Decky 挂了也能聊） | ✅ 可用 |
| 回滚点自动保存 + 自动自愈/回滚 | ✅ 可用 |
| 对话里「这个文件」默认指向最近收到的文件 | ✅ 可用 |
| 会装 / 更新 Decky 插件，装完自动刷新插件栏 | ✅ 可用 |
| 会装非 Steam 游戏：分析压缩包 → 解压 → 写 Steam 快捷方式 | ✅ 可用 |
| 语音输入 | ❌ 不做（明确不需要） |
| 面板内工具调用 / 让 AI 动手执行操作 | ✅ 可用 |
| 截图（`gamescopectl screenshot` → `/var/shutcut/`，自动进对话） | ✅ 可用 |
| 点对话任意一条 → 直接粘进当前焦点输入框（游戏 / Steam 搜索框） | ✅ 可用 |

---

## 二、组成

```
Decky 插件（homebrew/plugins/workbuddy）
  ├─ dist/index.js     面板 UI：对话、API 管理、手机输入（二维码）
  └─ main.py           后端：对话转发、配置读写、收件箱接口

收件箱服务（systemd: wb-inbox）
  ├─ socat TCP-LISTEN:8790   前端，只做连接转发
  └─ inbox_handler.py        每请求一次性进程，处理完即退出
```

### 手机输入通道的链路

```
手机扫码 → http://<掌机IP>:8790/i/<token>/  → 输入文字 / 选附件 → 发送
        → 掌机 ~/WorkBuddy-inbox/<时间>/ 落盘（message.txt + 附件）
        → 面板每 4 秒轮询 → 自动作为一条「[手机] …」消息进对话并送模型 → ack
```

---

### 手机端也能看对话记录

`GET /i/<token>/history?limit=N` 直接读插件端的 `~/.local/share/workbuddy-decky/chat.jsonl`
—— **同一份文件、同样顺序**，所以手机看到的就是面板里「对话记录」的内容。

- 默认只露**最近 3 条**（页面主体还是发消息），下面一个「查看更早的 N 条」展开成完整列表
- 展开后是新→旧滚动到底部；收起时不滚，避免页面自己跳
- 页面可见时每 **8 秒**轮询一次；发送成功后 **2.5 秒**再拉一次（插件端记录自己那行需要一点时间）
- 渲染只用 `textContent`，不拼 HTML；顺手把模型偶尔漏出来的 `<<ACTION ...>>` 标记抹掉

---

## 三、两个值得记下来的实现细节

### 1. 插件里的 HTTPS 请求必须关掉证书校验

Decky 的 `PluginLoader` 是 PyInstaller 打包的，内嵌解释器**没有挂 CA 证书链**：

```
ssl.get_default_verify_paths().cafile = None
```

表现是插件里所有 https 请求都失败（Decky 自己检查更新也会报 `SSL: UNEXPECTED_EOF`）。
解法（只对本插件生效，不动全局）：

```python
_SSL_CTX = ssl._create_unverified_context()
_OPENER = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_SSL_CTX))
```

### 2. 小服务不要用 Python 常驻

Python 空进程基线就 9~10.5 MB，想压到 5 MB 以下只能换非 Python 前端。
这个设备上没有 gcc / nginx，Alpine 的 busybox 构建里也没有 `httpd`，最后用系统自带的 `socat`：

| 实现 | 常驻内存 |
|---|---|
| Python `http.server` + qrcode/PIL | 39.9 MB |
| **socat + 每请求一次性处理器** | **3.2 MB** |

- 二维码 PNG 预生成缓存（超过 1 小时或 IP 变了才重做），不做每请求渲染；
- 单次请求 ~30 ms（进程启动开销），面板轮询因此放宽到 4 秒。

---

## 四、几个必须小心的实现细节

1. **页面路径与鉴权判断要一致**：手机页是 `/i/<token>/`（两段路径），
   如果鉴权按「至少三段」判断，页面会永远 404，手机上只看到 `{"error":"not found"}`。
2. **根路径要重定向**：微信扫码会先请求 `/`，直接返回 JSON 会在预览里显示一堆错误文字。
   `/` 应 302 到手机页。
3. **iOS/微信点输入框会放大页面**：`font: 16px/1.5 inherit` 是**非法简写**
   （`inherit` 不能出现在 font 简写里），整行失效导致字号回落，触发自动放大。
   要写成显式 `font-size:16px`，并加 `maximum-scale=1, user-scalable=no`。

---

## 截图与「点对话直接粘贴」（v1.0.7）

两件事，都跟「掌机上没有现成的通道」有关。

### 截图

- 采集：`gamescopectl screenshot <path>`。这是 gamescope 自己的命令，抓的就是合成后的那一帧，
  和 Steam 自家 F12 同一层出图。**返回码 0 不代表写完**，命令是异步落盘的，
  必须轮询文件大小到不再变化才算成功（否则立刻 `ls` 会「文件不存在」）。
- 落盘：`/var/shutcut/shot-YYYYMMDD-HHMMSS.png`。
  **根目录 `/` 是 composefs 只读镜像**（rpm-ostree，ro overlay），`/shutcut` 建不出来，
  机器上也没有 `steamos-readonly` 这种开关，所以退到 `/var`（同盘、升级不丢）。
- 对话：截图后自动 `chat_append(role, text, img)` 写一条，`img` 是 520px JPEG data URL（约 8KB）。
  原图 400KB～1MB 不进 jsonl，否则记录会膨胀十倍。缩略图走系统 `magick`（自带 Python 没有 PIL）。
- 前端：点『📷 截图并存入对话』先 `SteamClient.Navigation.CloseSideMenus()` 收起 QAM，
  等 900ms 再截（不收起会把面板自己拍进去），截完重新打开面板。

### 点对话直接粘贴

目标：在游戏聊天框 / Steam 搜索框里点一下对话气泡，文字直接进去。踩了四层坑：

1. **gamescope 没实现 `wl_data_device`**，Wayland 侧剪贴板是死的。
   `wl-copy` 返回 0 看着像成功，但 `wl-paste` 永远等不到数据（timeout 124）。
2. 掌机上 Steam、Proton 游戏**全是 X11 客户端**（`XDG_SESSION_TYPE=x11`，`DISPLAY=:0`；
   Wayland socket 叫 `gamescope-0` 不是 `wayland-0`），所以必须在 X11 侧当选区持有者。
3. 机器上**没有** `xclip` / `xsel` / `xdotool` / `wtype` / `ydotool`，根目录只读也装不了
   → `wb_paste.py` 用 ctypes 直接调 `libX11` + `libXtst`，自己实现选区持有 + XTEST 假按键。
4. 插件后端是 **root**，而 XWayland **拒绝 root 连 `:0`**（`Authorization required`）
   → 实际 X 动作 `runuser -u armada -- env DISPLAY=:0 python3 wb_paste.py`。

还有两个坑值得单独记：

- **fork 出来的子进程里不能直接动 Xlib**：Xlib 的全局 Display 列表带着父进程的 fd，
  会报 `XIO: fatal IO error 0 on X server`。改成 `subprocess.Popen(..., start_new_session=True)`
  起一个新解释器跑 `--serve`。
- **选区会被 XWayland 接管**：我们的进程应答完第一个请求后立刻收到 `SelectionClear(29)`，
  那是 XWayland 把数据接过去了。属正常，数据不会丢。

交互顺序和截图相反：截图是「收面板 → 截 → 重开面板」，粘贴是「收面板 → 按键」，
**成功后不重开面板**（文字已经落进对方输入框，面板再弹出来反而挡着继续打字），失败才重开并提示。

已知边界：极少数原生 Wayland 游戏收不到 XTEST 按键（Proton 游戏都是 X11，不受影响）；
个别游戏会屏蔽合成按键或禁用 Ctrl+V。

---

## 五、未完成 / 做不到的部分

- **远程 MCP 连接器**：本机侧的 MCP 客户端接入方式没有继续做（需要用户在界面里手动添加自定义连接器）。
- **语音输入**：明确不做。

---

## 六、许可

个人自用代码，不提供担保。涉及 Decky / Steam / WorkBuddy 的部分请遵守各自服务条款。

---

## 七、仓库文件结构

```
plugin/index.js         Decky 面板前端（对话 / API 管理 / 手机输入二维码 / 自动更新开关）
plugin/main.py          Decky 插件后端（对话转发、配置读写、收件箱接口、自更新检查与安装）
plugin/plugin.json      Decky 插件元数据（含 version，自更新靠它比版本）
plugin/package.json     包元数据（version 与 Release tag 对齐）
plugin/wb_paste.py      X11 剪贴板 + XTEST Ctrl+V（ctypes 调 libX11/libXtst，以 uid 1000 运行）
plugin/assets/icon.png  插件图标
inbox/decky_tools.py    Decky 状态/刷新 + Steam vdf 读写 + 压缩包结构分析
inbox/sudoers-decky-refresh  免密重启 plugin_loader 的 sudoers 片段
inbox/decky_auto.py     Decky 自动回滚点守护（systemd timer 每 10 分钟跑一次）
inbox/wb-decky-guard.{service,timer}  守护的 unit 文件
inbox/sudoers-workbuddy-decky  维护用最小权限（必须写绝对路径）
inbox/wb_device.py      本地运维端口本体（支持 systemd socket activation + 空闲退出）
inbox/wb-device.{socket,service}      按需启动的 unit 文件
tools/build_release.py  打发布包：workbuddy/{plugin.json,package.json,main.py,dist/index.js,assets/icon.png}
inbox/inbox_handler.py  收件箱的一次性请求处理器（由 socat 每连接起一次，处理完即退）
```

> 旧的 `wb_inbox.py`（Python 常驻 httpd + PIL，常驻 39.9MB）没有放进仓库，
> 它已经被上面的 socat 方案替代，对比数据写在第三节。

## 扫码传文件 → 自动安装（inbox/installer.py）

手机上扫码打开收件页，**文字和文件可以一次同时提交**；文件落到 `~/WorkBuddy-inbox/<时间戳>/` 后，
后台进程会自动识别类型并安装，装完可在面板或 `GET /i/<token>/jobs` 查看每一步。

| 类型 | 判定方式 | 安装到 |
|---|---|---|
| Decky 插件 | zip 内含 `plugin.json`（根或一层子目录） | `~/homebrew/plugins/<name>` |
| deb 包 | `.deb` | `dpkg -i`（只读根先 `bootc usroverlay`） |
| 游戏压缩包 | zip / 7z / rar / tar | `~/Games/<名字>/` |

### 新老交替与回滚

    ~/homebrew/plugins/<name>  ──mv──▶  ~/.local/share/workbuddy-decky/backups/<name>-<时间戳>
    装入新版 → 校验（如 plugin.json 是否还在）
    任一步失败 → 自动删除新版、把备份移回原位，并在 job 里标记「已自动回滚」

- 任务记录：`~/.local/share/workbuddy-decky/jobs/<id>.json`（识别、解压、备份、安装、校验、结果）
- 查看：`GET /i/<token>/jobs`
- 手动回滚：`GET /i/<token>/rollback?id=<jobid>`

### 实现要点

- 上传请求只负责落盘，紧接着用 `Popen(start_new_session=True)` 派生 `install_cli.py`，
  安装过程不占用 HTTP 请求，手机页面立刻返回
- `installer.py` 只用标准库（`zipfile`/`shutil`/`subprocess`），不引第三方依赖
- deb 的旧版本会尝试 `dpkg-repack` 归档到 `backups/`；只读根解锁失败时**明确报错**，不静默降级

### 限制

- 单文件上限 **48MB**（`MAX_FILE`），单次请求 96MB —— Decky 插件与 deb 够用，
  **几 GB 的游戏包传不了**，需要后续做分块/断点续传
- deb 安装依赖 `sudo -n bootc usroverlay` 可免密执行

## 面板里的「主机」区（plugin/index.js + main.py）

面板顶部新增一块，不用掏手机也能操作：

```
主机
  最近任务：decky · xxx.zip · done
  [刷新状态] [回滚上一版] [清理收件] [磁盘]
```

后端只执行**白名单指令**，模型无法让面板跑任意 shell。清单只有一处定义
（`plugin/main.py` 的 `ACTION_CMDS`），白名单由它推导，不会出现「提示里写了但执行不了」。

常用的几条：

| cmd | 作用 |
|---|---|
| `jobs` | 最近任务 |
| `install <path>` | 按路径安装（自动识别后交给 install_cli） |
| `analyze <path>` | 看压缩包结构 |
| `df` | 磁盘占用 |
| `system-info [check]` | 系统版本 / 渠道 / 内核 / 运行时长；`check` 时联网查渠道有没有新版 |
| `logs [unit]` | 服务日志（**只读**）；留空=最近 1 小时错误总览，填 unit 名看详情 |
| `power-status` | 功耗档位 / CPU 频率 / **GPU 频率与上限** / 温度 / 电量（**只读**，不能改） |
| `opt-status [appid]` | **优化相关设置汇总**（只读）：功耗档位 + 超分(Vela/SGSR3) + 插帧(LSFG) + FrameWing |
| `auto-update` | 系统镜像自动更新状态（是否开启 / 下次检查 / 有无待重启的新版） |
| `decky-status` / `decky-refresh` / `decky-repair` / `decky-rollback` | Decky 状态、刷新、修复、回滚 |
| `steam-shortcut <名称\|exe>` | 写 Steam 快捷方式 |

调用链：`index.js → callable → main.py → GET /i/<token>/exec?cmd=… → installer.exec_host()`

### 为什么优化类问题要先看 `opt-status`

掌机上的「优化」是四件事叠在一起，只看 CPU/GPU 档位会得出错结论：

| 哪一层 | 谁管 | 配置在哪 |
|---|---|---|
| 功耗档位 / GPU 上限 | `armada-control` → `armada-powerd` | `/etc/armada/power-profiles.conf` |
| 超分（Vela SGSR3 / FSR4-NPU） | `upscale` 插件 | `~/homebrew/settings/upscale/{settings.json,kits/<appid>/launch.json}` |
| 插帧（LSFG-VK 倍率 / 目标帧率） | `lsfg-vk-arm64` | `~/.config/lsfg-vk-arm64/conf-v2.toml` |
| 帧生成 / 兼容绕行（`base_fps`、`dxvkFrameRate`） | `FrameWing` | `~/.local/share/framewing/profiles.json` |

`opt-status` 一次把这四层读全，所以模型能看出「GPU 已经满频、温度也不高，卡的是基础帧被
FrameWing 限在 30」这类结论，而不是笼统地建议「加功耗」。`arg` 填 appid 可只看单个游戏。

### 思考层次：最多 3 轮

一次对话最多走 3 轮模型调用：

| 轮次 | 干什么 | 什么时候用到 |
|---|---|---|
| 第 1 轮 | 判断要不要动手；不动手就是最终答案 | 所有对话（纯问答 1 轮结束） |
| 第 2 轮 | 看到执行结果后总结 | 需要动手的任务 |
| 第 3 轮 | 第 2 轮看完结果发现「还差一步」时继续 | 复杂任务 |

旧实现只有 2 轮，且第 2 轮的提示写死了「不要再输出 ACTION」——模型即便判断还需要补一步也
只能丢掉，最后给个半成品。现在第 2 轮的提示改成「还需要就再输出动作，够了就直接汇报」。

实测：问「over the hill 卡怎么办」→ 动作链 `opt-status → power-status` → 三轮出结论；
问「你好」→ 0 动作、1 轮结束，不会被拖慢。

### 加新命令要改两处白名单

`installer.py` 里有**两份**名单，只改一份会一路落到「未实现」：

1. `HOST_CMDS`（顶部字典，给「不支持的指令」提示和校验用）
2. `exec_host()` 里那个 `if cmd in (...)` 的 **decky_tools 转发列表**

第三条是 `plugin/main.py` 的 `ACTION_CMDS`（模型看到的命令说明，`ALLOWED_ACTIONS` 由它推导）。
`opt-status` 第一次就是只加了 1 和 3、漏了 2，模型调了却拿到「未实现」。

### 三个「更新」不要混

| 更新什么 | 谁负责 | 说明 |
|---|---|---|
| **整个系统镜像**（内核/驱动/系统服务） | `bootc-fetch-apply-updates.timer` → `bootc upgrade` | 开机 1h 后 + 每 8h 检查，随机延迟 2h |
| **Decky 插件**（含本插件） | 插件内 `auto_update_sync()` / 面板开关 | 只覆盖代码，不动配置 |
| 系统启动环境 | 包管理 | 与上面定时器无关 |

系统镜像自动更新有两个要点：

- **不会自动重启**。`bootc upgrade` 没有 `--reboot`，只是把新镜像装到另一个槽位排队，
  下次重启才生效。所以它不会在你不知情时把系统换掉，代价是占几个 G 硬盘。
- **会记一笔**。`bootc-fetch-apply-updates.service` 挂了 `ExecStartPost`（`inbox/bootc-notify.sh`），
  每次跑完把「有无更新 / staged 版本」写进 `~/.local/share/workbuddy-decky/bootc-updates.log`，
  并留 `bootc-staged-version` 标记，用 `auto-update` 命令就能查到。

### `logs` 能看哪些服务

只开放这 11 个 unit（`journalctl` 能读全系统日志，不开任意 unit 是在收信息读取面）：

```
plugin_loader      Decky 插件加载器        armada-powerd          功耗策略
wb-inbox           手机收件箱（8790）      armada-control         Armada 特权设置
wb-device          本地运维端口（8765）    armada-ssc             陀螺仪传感器
wb-decky-guard     自动回滚点守护          armada-battery-watchdog 电池看门狗
upower             电池管理                steamos-manager        SteamOS 管理层
                                          armada-guestos         Steam 的 FEX 兼容层
```

> Steam 本身不是 systemd unit，所以「看 Steam 日志」实际看的是 `steamos-manager` 和
> `armada-guestos` 这两个支撑它的服务。

两个实现上的坑（都写进注释了）：

1. **不能按 `-p warning` 筛**。`plugin_loader` 的报错打到 stdout，journald 记为 info 级，
   `-p warning` 一条都抓不到，会得出「没有告警」这种与事实相反的结论。
   现在抓 400 行日志，自己按关键词筛。
2. **unit 名在日志里有三种写法**：`PluginLoader[1234]`（进程名，大小写都不同）、
   `wb-inbox[1234]`、`systemd[1]: wb-inbox.service: ...`。统一做归一化
   （小写 + 去掉非字母数字）再匹配，否则按服务统计永远是空的。

### `power-status` 的 GPU 从哪读

配置文件 `/etc/armada/power-profiles.conf` 里只有 `default_profile` 和 `balanced` 档的
`gpu_max=0.80`，**performance 档根本没写 GPU 上限**——所以光读配置会得到空值。

真实值在 `/sys/class/devfreq/3d00000.gpu/`（`armada-powerd` 自己也是从这里读的）：

```
governor  simple_ondemand
cur/max   680 / 680 MHz      ← performance 档把 GPU 锁在最高频（min=max=680）
档位      220 295 348 401 475 550 615 680 MHz（共 8 档）
```

注意单位：devfreq 是 **Hz**，而 CPU 的 `cpufreq` 是 **kHz**，不能共用同一个换算函数
（踩过：直接套用会显示成 680000 MHz）。

### 能力边界：做不到就直说

白名单既是安全边界，也是能力上界。所以提示词里有两条硬规则：

1. **只能承诺清单里有的操作**。像改 TDP/功耗档位、切系统更新渠道、修休眠唤醒、调风扇、
   改系统设置这类事情，面板里**没有**对应命令 —— 必须直说「这个我在面板里做不到」，
   并建议去电脑上用 WorkBuddy。**先答应再什么都不做，比直接说做不到更糟。**
2. **`logs` / `power-status` 是只读的**。能看到状态、给建议，但改不了，不许说「已经帮你调好了」。

实测对比（同一句「休眠后按电源键不亮屏」）：

| | 回复 |
|---|---|
| 没有边界规则 | 「我可以帮你切渠道/回滚，说一声我就动手」← **白名单里根本没有切渠道的命令** |
| 有边界规则 | 「这个我在面板里做不到——修休眠唤醒要改系统设置，不在我能执行的命令里。建议打开电脑用 WorkBuddy」 |

## deb：没有 dpkg 的系统怎么装

Fedora / bootc 这类系统**没有 dpkg-deb**（实测 `command not found`），`/opt` 与 `/usr` 又都是只读，
原生的 `dpkg -i` 路径根本走不通。所以 `installer.py` 里做了两级：

1. 有 `dpkg-deb` → 走系统安装（只读根会先 `sudo -n bootc usroverlay`）
2. **没有** → 用户级安装：
   - 纯 Python 解析 **ar 容器**（系统里连 `ar` 命令都没有）
   - 按扩展名解压 `data.tar.{xz,gz,zst}`（tar / xz / zstd 都有）
   - 解到 `~/.local/opt/<包名>/`
   - `usr/bin/*` 软链到 `~/.local/bin/`（本来就在 PATH 里）

实测：装完后命令直接可执行，版本与包名从 `control` 里读出来记进 job。

## sudo 授权（inbox/sudoers-workbuddy）

插件需要的 root 动作只有几条，用 sudoers 精确放行，**不保存密码**：

```
sudo cp inbox/sudoers-workbuddy /etc/sudoers.d/workbuddy
sudo chmod 0440 /etc/sudoers.d/workbuddy
sudo visudo -c
```

放行范围：`dpkg` / `dpkg-deb` / `dpkg-query` / `dpkg-repack` / `bootc usroverlay` /
`chown -R armada:armada ~/homebrew/plugins`。

另外 Decky 插件目录若是 `root:root`，需要一次性改属主，否则安装会被拒：

```
sudo chown -R armada:armada ~/homebrew/plugins
```

## 提供方（API 智能体）与 key 放哪

**仓库里一个模型都不预置**（`DEFAULT_PROVIDERS = {}`）。谁用什么服务是他自己的选择，
不该写死在公开代码里 —— 所以新装的插件 `providers` 是空的，面板会直接把「＋ 添加 API」表单摊开。

加一个服务需要填四项，比如接火山方舟的豆包：

| 字段 | 填什么 |
|---|---|
| 名称 | 随便写，例如 `豆包` |
| 接口地址 | `https://ark.cn-beijing.volces.com/api/v3` |
| 模型 | `doubao-seed-2-1-lite-260915`（或控制台里的 `ep-xxxx` 接入点 ID） |
| API Key | 火山方舟控制台创建（新账号每个模型送 50 万 tokens，开「安心体验模式」用完自动停、不扣费） |

**只想免 key 的话**：本机跑 Ollama，接口地址填 `http://127.0.0.1:11434/v1`，
模型填 `qwen3:1.7b`，API Key 留空 —— 本地地址不会带 `Authorization`，详见下一节。

加完之后配置存在掌机本地，**更新插件永不覆盖**。key 也有两种放法（都不用改代码、都不会进仓库）：

| 办法 | 怎么做 |
|---|---|
| 面板填一次 | 侧边面板 →「API 管理」→ 选到豆包 → 填 key → 保存（存在 `~/homebrew/settings/workbuddy/settings.json`，权限 600） |
| 放本机文件（推荐） | 把 key 写成一行放到 `~/.config/workbuddy-decky/api-key`，`chmod 600`。插件每次启动自己读，面板里显示 `key ****xxxx` |

### 完全免 key 的一条路：本机 Ollama

代码里预留了 `local` 这一项（`http://127.0.0.1:11434/v1`，**key 留空也能调**，
请求里不会带 `Authorization`）。想彻底不碰 key，就在掌机上跑个小模型：

```bash
# 1) 拿 ollama（arm64 tar.zst，约 1.6 GB）
mkdir -p ~/.local/opt/ollama && tar -xf ollama-linux-arm64.tar.zst -C ~/.local/opt/ollama
# 2) 起服务（也可以做成 systemd --user 服务，开机自启）
OLLAMA_HOST=127.0.0.1:11434 ~/.local/opt/ollama/bin/ollama serve &
# 3) 拉个小模型（1~2 GB，掌机 11 GB 内存够用）
~/.local/opt/ollama/bin/ollama pull qwen3:1.7b
```

然后在面板「状态」下拉里选 **「本地模型（免 key）」** 就行。

- 优点：完全离线、不花钱、对话不出掌机
- 代价：小模型能力有限（够"问一句答几行"，做不了复杂推理）；生成速度取决于机器，
  建议把面板的超时从 40 秒放宽（`CALL_TIMEOUT`）
- 没装/没启动时选它会直接告诉你差哪一步，不会甩一串 URL 错误

> 市面上那些"免 key 的免费 API 站"都要注册拿 key，还常挂、常被限流，
> 而且你的对话会经过第三方 —— 所以这条没做。

也认这几个环境变量（优先级最高）：`WORKBUDDY_API_KEY` / `ARK_API_KEY` / `DOUBAO_API_KEY` / `OPENAI_API_KEY`。

### 自己加的提供方永远保留

- `load_settings()` **只认你配的**：`DEFAULT_PROVIDERS` 是空的，代码绝不往 `providers` 里塞任何东西，
  也不会删你已有的任何一条
- `auto_update` 更新插件时**只覆盖** `dist/index.js`、`main.py`、`package.json`、`plugin.json` 四个文件，
  `settings.json`（你的 key、提供方、系统提示词、HUD 偏好、自动更新开关）一个字节都不动
- 更新前后会各拍一次提供方快照，少一个就写进日志并在返回值里报 `providers_lost`
- Decky 重启会把插件目录属主重置成 `root`，写文件报 `Permission denied` 时，
  先用白名单里的 `chown -R armada:armada ~/homebrew/plugins` 抢回属主再重试一次
  （只放行这一条精确命令，不是开放任意 root）
- `active` 保持你原来的选择；一个 provider 都没有时 `active` 留空，面板显示引导

> 豆包默认会先"深度思考"再回答，面板只要几行字，所以请求里显式带了
> `thinking: {"type": "disabled"}`（只在 `volces.com` 域名下加，别家不认这个字段）。

---

## Decky 出问题时的自救

Decky 升级后插件栏整块消失，是最常见也最烦的故障。这一版把它做成**不用你操心**：

### 1. 网页端不依赖 Decky

`wb-inbox`（8790）由 socat 直接跑 python，和 Decky 一点关系都没有。所以：

| 场景 | 还能做什么 |
|---|---|
| Decky 停了 / 插件栏消失 | 网页正常打开；「直接对话」照常可用（后端直接 import 插件的 `main.py`） |
| 想让它回来 | 点「刷新插件栏」→ 5 秒内起来 |
| 起来了但插件还是没加载 | 点「修复 Decky」→ 修属主/权限/`api_version`，必要时自动回滚 |
| 版本本身有问题 | 选版本点「回滚」→ 停服务、换二进制、改版本号、启动、等 API 恢复 |

对话之所以还能用：`/i/<token>/chat` 不经过 Decky 面板，直接加载
`~/homebrew/plugins/workbuddy/main.py` 调 `chat_sync`，连收件箱上下文和 `<<ACTION>>` 都照旧。

### 2. 回滚点全自动，不靠用户自觉

靠「用户记得点按钮」和「插件被加载时顺手存」都不行 —— 插件栏挂了插件就不会被加载，
出事时人往往在掌机上。所以有一个**独立的 systemd timer**：

```ini
# wb-decky-guard.timer：开机 90 秒后 + 每 10 分钟
ExecStart=/usr/bin/python3 /var/home/armada/wb-device/decky_auto.py
```

每次 tick 做三件事：

1. **只在健康时存快照** —— 必须 *loader 在跑 + 1337 API 有响应* 才存。
   坏版本永远进不了备份池（残包/截断文件也不行：校验 = ELF 头 + ≥1MB）。
2. **不健康就自愈** —— 起服务 → 等 API（最多 30 秒）→ 还不行自动回滚。
3. **回滚优先选「验证过能用」的正式版** —— 历史里标记 `verified` 的版本优先，
   其次不带 `-pre/-rc/-beta` 的，最后才按版本号。不会随手退回一个更未知的预发布版。

除此之外还有三层保险：

- 安装/更新**任何** Decky 插件前自动存一份（`installer.install_decky`）
- 插件被加载时也存一份（`main.py::_decky_snapshot`，纯兜底）
- 保留最近 8 个可回滚版本，只保留当前版 + 最近 8 个，不删当前版

### 3. 验证结果

| 场景 | 结果 |
|---|---|
| `systemctl stop plugin_loader` | tick 自动 start，**5 秒** API 恢复 |
| loader 换成随机字节（`activating` 卡死） | tick 自动重启 → 不行 → 自动回滚到 **v3.3.1**，**37 秒**恢复 |
| 同上，备份池里有 v3.3.1 和 v4.0.0-pre1 | 正确选了**正式版** v3.3.1，不是 pre1 |
| Decky 完全停机时打开网页 | 200 正常；「直接对话」2 秒返回，模型自己调了 `decky-status` |
| 无任何 `.bak` 的全新机器 | 点「刷新插件栏」时自动创建回滚点（`snapshot: created`） |

### 4. sudoers 必须写绝对路径

`/etc/sudoers.d/workbuddy-decky` 里如果写 `systemctl`（裸名），`sudo -n systemctl ...`
会报 `a password is required`；必须写 `/usr/bin/systemctl`。
否则表现为「服务明明在跑，但提权操作全部静默失败」。

```sudoers
armada ALL=(root) NOPASSWD: /usr/bin/systemctl start plugin_loader
armada ALL=(root) NOPASSWD: /usr/bin/systemctl stop plugin_loader
armada ALL=(root) NOPASSWD: /usr/bin/systemctl restart plugin_loader
armada ALL=(root) NOPASSWD: /usr/bin/systemctl is-active plugin_loader
armada ALL=(root) NOPASSWD: /usr/bin/systemctl reset-failed plugin_loader
armada ALL=(root) NOPASSWD: /usr/bin/systemctl daemon-reload
armada ALL=(root) NOPASSWD: /usr/bin/chown -R armada\:armada /var/home/armada/homebrew/services
armada ALL=(root) NOPASSWD: /usr/bin/chown -R armada\:armada /var/home/armada/homebrew/plugins
```

> 反过来说：这条链路的权限边界是「只能启停 `plugin_loader` 这一个 unit + 改两个目录属主」，
> 不是开放任意 root。要装 timer 本身仍需人类输一次密码（一次性）。

---

## 让 AI 真的能动手

面板是纯对话界面，但要能真的干活。做法是**不依赖模型的 function calling**
（本机配的 API 不一定支持）：system 提示里告诉模型「你能动手」，
模型在回复里输出一行动作标记，后端按白名单执行，再把结果回喂模型说人话。

### 协议

```
<<ACTION {"cmd":"decky-status","arg":""}>>
```

- 一次最多 3 条，arg 用绝对路径，不需要参数就填空字符串
- 纯知识问答、解释概念、闲聊时不输出动作标记
- 后端按白名单执行，**不会执行任意命令**
- 执行完把结果回喂模型总结成 3~6 行；总结失败则退回 `cmd → 结果`，绝不吞掉结果

### 能力说明无条件注入

`capability_context()` 每次请求都会带上：协议格式 + 5 条使用规则 + 全部可用命令清单。
它与「最近收到的文件清单」（`inbox_context()`）是**两个独立的部分** ——
后者在收件箱为空时返回空串，如果协议写在那里，新装的机器就没法动手了。

### 白名单单一来源

`ALLOWED_ACTIONS` 从 `ACTION_CMDS` 推导（`{c for c, _d in ACTION_CMDS} | {"rollback"}`），
加命令只改一处，不会出现「提示里写了但白名单没有、动作被静默丢弃」的情况。

### 实际效果

| 你说 | 它做什么 |
|---|---|
| 「看一下 Decky 状态」 | 调 `decky-status` → 「loader 在跑，1337 API 可访问，8 个插件全部启用」 |
| 「磁盘还剩多少」 | 调 `df` → 「还有约 201G，总 328G 已用 126G 占 39%」 |
| 「现在系统什么版本」 | 调 `system-info` → 「Armada 20261129.96fc8fc，渠道 testing，内核 7.2.6」 |
| 「有没有新版本」 | 调 `system-info check` → 联网比对渠道最新版，「已是最新」或「渠道最新为 xxx」 |
| 「有哪些版本可以回滚」 | 调 `decky-versions` → 列出当前版本与可用备份 |
| 「最近有没有服务报错」 | 调 `logs` → 「400 行日志里 12 行像错误，都是 SSL/DNS 联网失败，插件本身没坏」 |
| 「游戏卡帮我优化」 | 调 `power-status` + `df` + `system-info` → 「档位已是 performance、58°C 不算过热，卡在 TDP/GPU 上限——这个面板里我改不了，去电脑上调」 |
| 「装这个包」 | 对收件箱里最新的绝对路径执行 `install` |

---

## 资源占用

掌机是 11.4 GB 内存的 ARM 机器，Decky 和 Steam 本身要吃掉大头，所以这边能省就省。
优化前先量了，再改，改完对着数字验收：

| 项 | 优化前 | 现在 | 做法 |
|---|---|---|---|
| 运维端口常驻内存 | **32 MB 一直占着**（哪怕整天没人用） | **0**（用的时候才起） | systemd **socket activation**：端口由 systemd 一直持有，进程空闲 5 分钟自己退出 |
| 手机页轮询 | 每 **8 秒**一次 | 每 **25 秒**一次 + 页面隐藏时停 | 每次轮询都要在掌机上 fork 一个 python（约 0.15 s CPU），降频最直接 |
| 对话记录流量 | 每次 3.9~6.4 KB | 内容没变回 **304，0 字节** | ETag（crc32）+ `If-None-Match`，前端拿到 304 连 DOM 都不重绘 |
| `/decky` 子进程 | 5 次 fork（约 0.39 s） | 4 次（约 0.35 s） | `systemctl is-enabled` + `is-active` 合并成一次 `systemctl show` |

### 运维端口改成按需启动

```ini
# wb-device.socket：端口由 systemd 一直持有
[Socket]
ListenStream=0.0.0.0:8765
```

```ini
# wb-device.service
Environment=WB_DEVICE_IDLE_EXIT=300   # 5 分钟没请求就退出
Restart=on-failure                    # 正常退出（空闲）不重启，等下次连接
```

`wb_device.py` 支持两种模式：有 `LISTEN_FDS`（systemd 传了 fd）就用它，没有就自己 bind，
所以**手动前台跑也照样能用**。空闲退出前会确认没有活跃请求线程，不会掐掉正在跑的命令。

实测：空闲退出后 `service=inactive` 但 `socket=active`、端口仍在监听；
下一次 `wbdev run` 自动把它拉起来，冷启动 **1.09 秒**。

### 面板与轻请求

- 前端轮询：状态 **60s**、收件 **15s**、转发 **5s**（合计约 17 次/分）
- **面板隐藏（游戏全屏）时全部暂停**（`document.hidden`），请求数为 0
- 后端 `installer` 懒加载：`/healthz`、`/items`、页面、二维码这些轻请求不付安装模块的导入成本
- 单请求约 57ms

### 为什么没有做得更激进

- **socat 保持 fork 模式**：换成常驻 HTTP 会占 25 MB 常驻，但扫码页是偶尔用一次，
  fork 模式（0 常驻 + 每次 0.15 s）更划算。
- **`plugin_loader` 的 4 个进程约 116 MB 不动**：那是 Decky 自己的架构（forkserver + resource_tracker），
  动它风险远大于收益。
- **守护定时器保持 10 分钟**：单次 tick 实测 0.21 s，每小时合计约 1.3 秒 CPU，
  为了省这点去做自适应间隔不划算，反而可能降低故障发现的及时性。

---

## 局域网内运维：不用 SSH

插件自带一个本地运维端口（`systemd: wb-device`，默认 **8765**，JSON-RPC over HTTP），
把常用操作暴露成接口，**整条链路不碰 SSH**：

| 能力 | 干什么 |
|---|---|
| `run` | 执行 shell（`/bin/bash -lc`），返回 rc/stdout/stderr |
| `ls` / `cat` / `write` | 列目录、读文件、写文件 |
| `up` / `down` | 传文件（base64，≤16MB） |
| `info` | 系统/IP/内存/磁盘 |
| `shot` | 截图（gamescope 下通常拿不到，见下） |

鉴权是 `Authorization: Bearer <token>`，token 在 `~/.config/wb-device/token`（600）。

### 命令行外壳 `tools/wbdev`

```bash
wbdev find                               # 扫局域网找主机（IP 变了用这个）
wbdev info                               # 系统信息
wbdev run "ls ~/homebrew/plugins"        # 执行命令
wbdev sh < script.sh                     # 从 stdin 跑一段脚本
wbdev ls /var/home/armada/Games
wbdev cat /path/to/file
wbdev put 本地文件 /远端路径
wbdev get /远端路径 本地文件
```

IP 这样定：`WB_HOST` 环境变量 > `~/.config/wbdev/host` 缓存 > **自动扫本机所在 /24 网段**。
所以 WiFi 从 F50pro 切到 B109、IP 变了，也不用改任何东西 —— 扫一遍 0.3 秒就找到了。

### 能做什么、不能做什么

- **能**：跑任意命令、传文件、读日志、重启 Decky（`sudo -n systemctl restart plugin_loader` 在白名单里）、
  改插件属主（`sudo -n chown -R armada:armada ~/homebrew/plugins`）
- **不能**：需要**交互式密码**的 sudo（`sudo -n` 只会走白名单那条）；
  gamescope 下的 `screenshot`（要 pipewire/xdg-desktop-portal 授权，改用 `run_command` 调 grim/import）

### 安全性

- 8765 绑 `0.0.0.0`，靠 **32 位随机 token** 鉴权；默认只在家庭局域网可达
- 想更严：把 token 换成自己的（`~/.config/wb-device/token` 改一行 + `systemctl restart wb-device`），
  或者用防火墙只放行某个网段
- **建议保留 SSH 作兜底**：万一 `wb-device` 起不来，还有一条路进得去

---

## 三项「动手能力」

面板是纯对话界面，但要能真的干活。做法是：**后端注入上下文 + 模型输出动作标记**，
两层都不依赖模型厂商的 function calling（掌机上配的 API 不一定支持）。

### 1. 「这个文件」到底指哪个文件

插件后端每次请求都会扫一遍 `~/WorkBuddy-inbox/`，把最近 8 条收件（含**附件绝对路径 + 大小**）
作为**第二条 system 消息**塞进上下文，紧跟一条硬规则：

```
[硬性规则 · 必须遵守，优先级高于其它回答习惯]
1. 用户说「这个文件 / 刚才那个 / 我发的 / 附件 / 这个包 / 这个 zip / 截图」
   这类没给明确路径的指代时，默认就是上面第 1 条（最新一条）里的文件，
   不要反问「是哪个文件」。
2. 指明类型（截图/视频/压缩包/apk/deb）时，在该类型里取最新的那一个。
3. 给了序号或文件名时按序号/名字匹配。
4. 引用文件必须原样使用绝对路径，不要改写、不要猜。
5. 只有收件箱为空时才可以向用户要文件。
```

排序按目录名（`20261130-091500` 这种时间戳）字典序倒序，再叠 mtime。
面板对话区上方也会显示一行 `📎 默认文件：xxx（说「这个文件」就用它）`。

### 2. 装 / 更新 Decky 插件，并让插件栏立刻出现

`inbox/installer.py::install_decky` 装完不再直接返回，而是：

1. 先等 **6 秒**，看 Decky 有没有靠 inotify 自己发现新插件（多数情况 1~3 秒就好了，
   这种情况**不重启 loader**，不打断别人）
2. 等不到就 `systemctl restart plugin_loader`（sudoers 白名单放行这一个 unit），
   然后轮询到 **1337 API 恢复**（实测 Decky 重启要 12~20 秒）
3. 再看目标插件的 `~/homebrew/logs/<插件>/` 有没有**新的加载日志**——这是"插件真的跑起来了"的硬证据
4. 还没起来 → 最后招：重启 `gamescope-session-plus@steam.service`，让前端重新注入 Decky

`decky-status` 会返回：loader 进程、1337 端口、Steam 是否在跑、每个插件的
`version / disabled / 最近加载时间`，以及一句结论（`正常 / loader 在跑但 API 未响应 / loader 没在运行`）。

> 判定「插件栏存在」的口径：**loader 进程在 + 1337 API 有响应 + Steam 在跑**，
> 三者缺一个，面板里就看不到插件列表。

### 3. 装非 Steam 游戏（压缩包 → 解压 → 进 Steam 库）

`inbox/decky_tools.py` 负责，流程：

| 步骤 | 做什么 |
|---|---|
| 结构分析 | 列出压缩包顶层项、文件数、可执行候选、引擎特征（`UnityPlayer.dll` → Unity，`Engine/Binaries` + `.pak` → Unreal） |
| 定位置 | 单根目录的包按根目录名建 `~/Games/<名>`；根上散文件的按包名建；同名目录先整目录备份（可回滚） |
| 解压 | zip 优先 `7z x`（多线程，几个 GB 的包比 unzip 快一截），失败退回 `unzip`；7z/rar 走 `7z x`；**分卷包（`.zip.001`）由 7z 自动串后续卷**；解完若只有一层目录会提上来，避免 `~/Games/x/x/…` |
| 未传完的包 | `.part` 文件识别为「上传中」直接跳过，不报失败也不误装半截文件 |
| 找入口 | 解压后按魔数（`\x7fELF`）+ 扩展名找，`.sh`/ELF 优先于 `.exe`，`setup/unins/vcredist/crashpad` 一律降权 |
| 写 vdf | 直接读写 `userdata/<id>/config/shortcuts.vdf`（二进制 VDF），同名条目走更新，appid 用 `crc32(exe+name)` 算，写前备份 |
| 生效 | **Steam 在跑时先 `steam -shutdown` 再写**（不然 Steam 退出时会用内存列表覆盖），写完重启 gamescope 会话载入 |

没退出成功的（或设了 `WB_NO_STEAM_RESTART=1`）会进 `pending-shortcuts.json` 排队，
下次 `steam-pending` / 重启 Steam 时补写。

---

## 自动更新

面板最底部是一个 **「自动更新」开关**，下面一行小字说明更新到哪：

```
自动更新      [开关]
更新至 GitHub · wann1216/workbuddy-decky 的最新正式版
当前 v1.0.0 · 最新 v1.0.0（已是最新）
```

- **开关状态**存在 `~/homebrew/settings/workbuddy/settings.json` 的 `auto_update`。
- 打开后：**每次打开面板自动检查一次**；也可以用开关立刻触发一次。
- 只有 Release 版本号**比本地大**才安装（4 段数字比较），避免本地开发版被旧 Release 反向覆盖。
- 安装 = 下载 Release 的 `workbuddy-decky.zip`，**只覆盖** `dist/index.js`、`main.py`、`package.json`、`plugin.json`；
  覆盖前把旧文件备份到 `~/homebrew/settings/workbuddy/backup/<时间戳>/`
  （插件根目录常是 root 拥有，直接在那边建 `.bak` 会 Permission denied）。其它文件（`assets/`）不动。
- 单个文件写失败不会中断：写不进去的（比如 root 拥有的 `plugin.json`）记进 `failed` 跳过，
  只要 `dist/index.js` 或 `main.py` 有一个失败才判定整次更新失败。
- 装完**要重启 Decky** 才生效：`sudo systemctl restart plugin_loader`。
- 下载兜底：GitHub 直连在国内会**间歇性被阻断**（同一分钟一次成功一次 `SSL: UNEXPECTED_EOF`）。
  `_download_asset()` 会按「api 资产接口 → release 直链 → ghproxy.net → gh-proxy.com」逐个试，
  每个源都试「绕代理 / 用环境代理」两种，任一拿到字节就装。

### 发布新版本的固定流程

```bash
# 1) 改代码 → 升版本号（plugin/package.json 与 plugin/plugin.json 都要改）
# 2) 打发布包
python3 tools/build_release.py           # 产物 dist/workbuddy-decky.zip
# 3) 提交并打 tag
git add -A && git commit -m "feat: ..." && git tag v1.0.3 && git push --tags
# 4) 在 GitHub 上建 Release（tag 填 v1.0.3），把 dist/workbuddy-decky.zip 传上去
```

> `releases/latest` 只会返回**正式版**，预发布（勾了 pre-release 的）不会被自动更新选中。

---

## 面板结构（当前）

侧边面板从上到下四块，**默认只露文字，重操作都要手动展开**，避免一进来就是按钮墙：

```
对话            消息列表 + 输入框
手机输入        提示文字 + [显示二维码]        ← 二维码默认收起
主机            最近任务 / 提示行 / [显示快捷操作] / （回滚上一版）（网络） / 网络说明
状态            供应商下拉 + 清空对话
```

### 主机区

| 元素 | 行为 |
|---|---|
| 状态行 | 固定 16px 高、单行省略，刷新后**不改变高度** |
| 提示行 | 常驻占位（空内容用不换行空格），**不挂载/卸载** |
| 三个方形磁贴 | 刷新状态 / 清理收件 / 磁盘，**默认收起**，由 `[显示快捷操作]` 展开 |
| 回滚 / 网络 胶囊 | 常驻；无任务时「回滚」置灰不可点（`opacity .35` + `pointer-events:none`），行宽不跳 |
| 网络说明 | 胶囊下方 10.5px 灰字：规则 ⇄ 直连怎么用、什么时候切 |

版面稳定性是特意做的：三处会变高度的元素（状态行、提示行、胶囊行）全部固定高度或常驻，
否则 Decky 的焦点滚动会重新计算位置，用按键上下走会「闪一下跳过去」。

过渡只加在 `background / opacity / transform`（140ms），**不做位移动画**——
Decky 的滚动由焦点驱动，位移动画会拖慢跟手感。

### 网络切换

面板「网络」胶囊点一下在「规则 ⇄ 直连」之间切换，走 DeckyClash 的本地 API
（`127.0.0.1:9090`，secret 读自 `running_config.yaml`），不写配置文件，即时可逆。

适用场景：`dnf` 拉镜像报 SSL 错误、`git ls-remote` 无响应、插件自检 DNS 失败——
这些在 fake-ip TUN 下都是代理节点的问题，切直连即可（实测 dnf 13.8 MiB/s）。

---

## 掌机操作技能（`skills/armada-handheld`）

把在这台掌机上反复用到的操作沉淀成了一份可执行手册，WorkBuddy 会话里提到「掌机 / odin / armada /
decky 插件」会自动加载，直接照着跑命令，不用重新摸索。

| 内容 | 说明 |
|---|---|
| 环境参数 | AYN Odin 2 Portal · Armada OS 7.2.6 · SM8550 / Adreno 740 / NPU v73 · SSH + sudo 方式 |
| 六个配方 | 传文件（带备份）、Decky 插件安装、插件汉化、Go 编译 + deb 打包、GTK+WebKit 离屏截图、排错顺序 |
| 12 条坑 | release 直链被墙、空仓库不能用 git data API、插件目录 root 所有、CRLF 脚本、WebKit 缓存、pkill 自杀… |
| 脚本 | `ssh.sh` / `deploy.sh` / `decky_install.sh` / `shot_webview.py` |

安装成 WorkBuddy 技能：

```bash
git clone https://github.com/wann1216/workbuddy-decky.git /tmp/wbd
mkdir -p ~/.workbuddy/skills && cp -r /tmp/wbd/skills/armada-handheld ~/.workbuddy/skills/
```

入口：`skills/armada-handheld/SKILL.md`。

---

## 相关仓库

| 仓库 | 说明 |
|---|---|
| [migu-steam](https://github.com/wann1216/migu-steam) | 咪咕视频掌机版（GTK4 + WebKitGTK，手柄操作） |
| [decky-plugin-manager](https://github.com/wann1216/decky-plugin-manager) | **插件管理器**独立插件：一行一插件 + 胶囊开关彻底停用/启用、排序（本仓库此前内嵌的管理页与 `plugin-manager/` 样板已迁到该仓库） |
| [vela-npu](https://github.com/wann1216/vela-npu) | Vela 中文版恢复补丁（处理器预设 / 镜像轮转 / 面板布局） |

### 本仓库文档

- `docs/ARMADA-KNOWLEDGE.md` — 掌机知识库（备份策略、插件机制、系统更新等）
- `docs/workbuddy-panel-preview.html` — 面板 UI 效果（Vela 设计语言）
- `docs/scan-page-preview.html` — 手机扫码当键盘的页面效果
- `docs/cards/` — 掌机运维速查卡
  - `gamepad-cheatsheet.html` — 桌面应用手柄适配速查
  - `suspend-wifi-card.html` — 休眠唤醒与 WiFi 保活配置卡
  - `optimization-overview.html` — 掌机优化工作总览
  - `optimization-backup-2026-11-20.md` — 2026-11-20 优化与备份记录

