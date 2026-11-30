# WorkBuddy 掌机插件 · 使用说明

面向日常使用。装什么、怎么装、坏了怎么退，都在这里。

---

## 一、面板长什么样

侧边 Decky 面板里打开 **WorkBuddy**，从上到下四块：

```
对话            消息列表 + 输入框
手机输入        提示文字 + [显示二维码]
主机            最近任务 / 提示行 / [显示快捷操作] /（回滚上一版）（网络）/ 网络说明
状态            模型供应商下拉 + 清空对话
```

**默认只露文字**：二维码、三个快捷磁贴都是收起的，点对应按钮才展开。这样一进来不会满屏按钮。

---

## 二、手机传文件（最常用）

### 1. 展开二维码

面板里点 **`[显示二维码]`**，用手机扫码（手机和掌机要在同一个 WiFi 下）。

### 2. 手机上能做什么

扫开的网页里可以：

- **打字** —— 发出去的文字会出现在掌机的对话里
- **选文件** —— 传附件，文件存到掌机 `~/WorkBuddy-inbox/<时间戳>/`
- **文字 + 文件一起发** —— 一次提交，进同一个任务

### 3. 文件发过去之后

不需要你操作，后台会自动：

```
识别类型 → 解压 → 备份旧版 → 安装 → 校验
```

结果在面板 **主机** 区的状态行显示，例如：

```
decky · my-plugin.zip · done
```

---

## 三、支持哪三种文件

| 类型 | 怎么判定 | 装到哪 |
|---|---|---|
| **Decky 插件** | zip 里含 `plugin.json`（根目录或一层子目录） | `~/homebrew/plugins/<插件名>` |
| **deb 安装包** | 扩展名 `.deb` | `~/.local/opt/<包名>`，`usr/bin/*` 软链到 `~/.local/bin` |
| **游戏压缩包** | zip / 7z / rar / tar | `~/Games/<压缩包名>/` |

### 关于 deb 的特殊说明

这台机器是 Fedora + bootc 只读根，**没有 dpkg**，`/opt` 和 `/usr` 都写不进去。所以走的是**用户级安装**：

- 用 Python 直接解析 deb 的 ar 容器
- 按 `data.tar.{xz,gz,zst}` 解压
- 装进 `~/.local/opt/<包名>`，可执行文件软链到 `~/.local/bin`（本来就在 PATH 里）

装完直接敲命令就能用。卸载就是删掉 `~/.local/opt/<包名>` 和对应软链。

### 关于游戏压缩包的限制

单文件上限 **48MB**，所以**几十 GB 的游戏包目前传不了**。这条通道适合插件和 deb；
游戏包建议用内存卡或数据线拷。

---

## 四、升级与回滚

### 自动做的事

发包时如果**同名**插件已存在：

```
旧目录 → 移到 ~/.local/share/workbuddy-decky/backups/<名字>-<时间戳>
新版本 → 装进去 → 校验（例如 plugin.json 是否存在）
```

**任何一步失败**，自动删除新版、把备份移回原位，状态记为 `rolled-back`。

### 手动回滚

面板 **主机** 区点 **`（回滚上一版）`**，或调接口：

```
GET /i/<token>/rollback?id=<任务id>
```

没有可回滚的任务时，这个按钮是置灰的。

### 看任务记录

每次安装的完整步骤（识别/解压/备份/安装/校验/结果）都存在：

```
~/.local/share/workbuddy-decky/jobs/<任务id>.json
```

---

## 五、三个快捷磁贴

点 **`[显示快捷操作]`** 展开，三个方形按钮：

| 磁贴 | 作用 |
|---|---|
| **刷新状态** | 拉最近 10 个任务 |
| **清理收件** | 删除已收取的收件目录（未收取的不动） |
| **磁盘** | `df -h $HOME`，看还剩多少空间 |

---

## 六、网络切换（重要）

面板 **网络** 胶囊点一下，在 **规则 ⇄ 直连** 之间切换。

### 什么时候要切直连

掌机装了 DeckyClash（TUN + fake-ip），所有域名都被解析成 `198.18.x.x` 走代理节点。
当某个节点对目标域名不工作时，会出现：

- `dnf` 拉 Fedora 镜像报 **SSL 错误**
- `git ls-remote` 对官方仓库**无响应**
- 插件自检报 **DNS 失败**
- 装包、拉源码总是卡住

### 实测效果

| 操作 | 规则模式 | 直连模式 |
|---|---|---|
| `curl https://www.baidu.com` | 失败 | 200 |
| `git ls-remote git.magicbean.dev` | 无输出 | 返回 commit 列表 |
| `dnf download clang` | SSL 报错 | **13.8 MiB/s** |

### 用法

```
要装东西 / 拉代码 → 切直连
装完           → 切回规则（平时走代理）
```

切换是通过 DeckyClash 的本地 API 改运行时模式，**不写配置文件，即时可逆**。

---

## 七、常见问题

### 二维码显示「收件箱服务未运行」

先看是不是 `HTTP Error 500`。曾经出现过这个问题：脚本用 `python3 -S` 启动（不加载
site-packages），`import qrcode` 失败。已在代码里改成按需启用 site，正常应该能出图。

如果仍然不显示，检查收件箱服务：

```bash
curl http://127.0.0.1:8790/healthz
```

### 安装报 `Permission denied`

`~/homebrew/plugins` 如果被改回 `root:root`（Decky 升级后可能发生），装不进去：

```bash
sudo chown -R armada:armada ~/homebrew/plugins
```

### deb 安装失败

需要 `sudo -n` 免密放行。检查是否已安装授权文件：

```bash
sudo visudo -c
ls -l /etc/sudoers.d/workbuddy
```

没有的话：

```bash
sudo cp inbox/sudoers-workbuddy /etc/sudoers.d/workbuddy
sudo chmod 0440 /etc/sudoers.d/workbuddy
```

### 面板改了代码但没反应

`plugin_loader` 是**独立服务**，重启 Steam 不会重载它：

```bash
sudo systemctl restart plugin_loader.service
```

### 按键走到主机区会「闪一下跳下去」

已修复。原因是三处元素高度会变（状态行文字变长、提示行条件渲染、胶囊按钮消失），
导致 Decky 的焦点滚动重算位置。现在全部固定高度或常驻占位。

如果换了新版本又出现，说明又有元素在改高度。

---

## 八、维护备忘

### 关键路径

```
~/homebrew/plugins/workbuddy/          插件本体（main.py + dist/index.js）
~/wb-device/                          收件箱服务（inbox_handler.py / installer.py / install_cli.py）
~/WorkBuddy-inbox/                    手机发来的内容
~/.local/share/workbuddy-decky/       任务记录 + 备份 + 临时
~/.config/wb-inbox/token              收件箱访问码
```

### 资源占用

- 轮询：状态 60s、收件 15s、转发 5s（合计约 17 次/分）
- **面板隐藏时全部暂停**，请求数为 0
- 后端懒加载：`/healthz`、`/items` 这类轻请求不加载安装模块
- 单请求约 57ms

### 更新代码后

```bash
sudo systemctl restart plugin_loader.service
```

只改收件箱那三个 py 文件的话不用重启任何服务（socat 每个连接重新起进程）。
