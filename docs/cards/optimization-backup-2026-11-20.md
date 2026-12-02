# Odin2 Portal 双系统掌机 · 优化配置备份手册

> 生成日期：2026-11-20 ｜ 用途：系统刷机/重装后按此文档恢复所有优化配置
> 覆盖：① Odin2 Portal 安卓模式（Android 13 + Magisk）② ArmadaOS（SteamOS 系，aarch64）
> ⚠️ 核心教训：**刷机后不要再全量 `dnf upgrade`**（详见第 6 节，本次 887 包更新直接导致 WiFi/USB/桌面全挂）

---

## 0. 通用：SSH 连接方式

### 安卓模式（Android 13 + Magisk 31.1）
```bash
# MagiskSSH，root 直连（比 adb+su 方便，优先用）
ssh -i ~/.workbuddy/odin_key -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null root@<IP>
```
- WiFi 名 `F50pro`（中兴 F50 Pro 5G MiFi）→ IP 通常 `192.168.0.226`
- WiFi 名 `B109` → IP 通常 `192.168.3.58`
- ⚠️ 掌机用随机 MAC，**IP 会变，需重新找**（`ip neigh` 或路由器查）
- `adb root` 无效（shell 恒为 uid=2000）；写 /proc 必须 `/product/bin/su -c '...'`
- `scp` 可用；USB 序列号可能变（bf1ba1a0 / 7d87d564a724）
- odin_key 已授权：`/data/adb/ssh/root/.ssh/authorized_keys`；已删 no-autostart，sshd 开机自启

### ArmadaOS 模式
```bash
# 默认账号 armada，密码 armada（改过则以实际为准）；odin_key 也可用
ssh -i ~/.workbuddy/odin_key -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null armada@wann.local
# IP 通常 192.168.3.47（可能变化）
```
- `/`、`/usr` 只读；可写层：`~/.local/bin`、`~/.local/share`、`/etc`
- 提升权限：`echo armada | sudo -S <cmd>`（sudo 可用）

---

## 1. 安卓模式 · 基本优化

### 1.1 WiFi 熄屏省电关闭
```bash
settings put global wifi_sleep_policy 0
```
（芒米 AirX 等安卓掌机同法）

### 1.2 OpenFG 帧生成模块（已装）
- Magisk 模块 `id=openfg` v1.2（GitHub OpenFGG/openfg-app），`magisk --install-module` 刷入
- 配套 App：`com.openfg.companion`
- 模块 zip/apk 留在掌机 `/sdcard/`

---

## 2. 安卓模式 · 云游戏守护 v5（核心）

### 2.1 架构：netguard.sh（单进程）+ watchdog.sh（自愈）
- 单进程统管「网络锁 + 隔离」，避免旧版双进程互相死锁导致隔离残留
- watchdog 每 45 秒巡检，`kill -9 netguard` 后 45 秒自动拉起

### 2.2 历史踩坑（实现时必须遵守）
1. `wpa_cli` 必须绝对路径 `/vendor/bin/wpa_cli`（相对路径静默失效）
2. **不要** `exec $SU -c "sh $0"` 自重启（会卡 `__do_sys_rt_sigsuspend`，实测停摆 15 小时）
3. 不写死 SSID，首次连上时自适应锁定
4. `gms`/`gsf` 共用 UID 10068，循环加规则会重复 → 需 `SEEN` 去重
5. **Android 13 网关不在 main 路由表**：`ip route` 只有 `192.168.0.0/24 dev wlan0`，default 在 `table wlan0` → 必须 `ip route show table all | awk '/^default via/ && /dev wlan0/'`
6. 分层判定：网关通但公网不通 = MiFi 上行问题，**此时绝不重连 WiFi**

### 2.3 拥塞时段优化（保带宽/降重传，最有效成果）
- 实测抢占者：`com.odin.fota`（4 个 HTTPS 长挂 OTA）+ GMS 全家桶（uid 10068）
- 用 **iptables `owner` 模块按 UID 精确隔离**：专用链 `STREAMISO` 挂 OUTPUT 首位，放行串流 10116/前端 10113 + 私网，DROP 10068/10066
- 效果：重传率 32~35% → 19%（↓45%），GMS 活跃连接 → 0
- ⚠️ **`com.odin.fota` UID=1000(system)，绝不能按 UID DROP**（误伤系统），必须 `pm disable-user`
- ✅ 已做成开机自启 + 串流自动开关（`stream_auto.sh` 轮询 topResumedActivity）
- ❌ 已证伪：`tc fq_codel` / `tc prio` 都比原生 mq 差（WiFi 驱动 mq 是硬件多队列）——**不要在 WiFi 驱动层动 qdisc**

### 2.4 基站切换容错（换基站也要好用）
- 致命机理：①掌机自动切 WiFi（已存 5 个 SSID 全 AutoJoinEnabled=true，F50pro 一断就跳 B109）②死连接 2h 才清（tcp_keepalive_time=7200）
- 已落地 sysctl：`keepalive_time 7200→60`、`intvl 75→10`、`probes 9→3`、`tcp_retries2 8→5`、`rmem_default 256K→1M`、`udp_rmem_min 128K`、`udp_mem 2M/4M/8M`、`captive_portal_mode 1→0`
- 守护 `stream_guard.sh`(v4, setsid PPID=1)：`wpa_cli disconnect` → 1s 检测 → `select_network 0` → 2s 恢复；断流 20s 全程不切网
- ⚠️ 改 `WifiConfigStore.xml` 的 `AutoJoinEnabled`/`SelectionStatus` **无效**（写入成功但 system_server 内存覆盖回 true），只能运行期锁回
- `wpa_cli` 是钥匙：`/vendor/bin/wpa_cli -p /data/vendor/wifi/wpa/sockets -i wlan0`（supplicant 里只有 F50pro id=0）
- 遗留：可手动"忘记" B109/QiaoDengMeiYU/Xiaomi_1434_5G（保留 wann）

### 2.5 链路实测结论（诊断模板）
- 掌机→MiFi 健康（5.3ms/σ1.5）；MiFi→5G 是瓶颈（CGNAT，WAN 10.31.1.144）
- MiFi 免登录接口：`http://192.168.0.1:8080/goform/goform_get_cmd_process?isTest=false&cmd=network_type`
- 掌机天线双链路失衡（id0 -40 / id1 -72）为硬件特性，非故障

---

## 3. ArmadaOS · 性能优化

### 3.1 显卡/分辨率/插帧
- `localconfig.vdf`：RDR2(1174180)、Beyond(960990) 的 `ResolutionOverride2`：960×540 → **720×405**
- `conf-v2.toml`：两游戏 LSFG `multiplier = 3`
- `/etc/armada/game-tweaks.json`：`cores=3-7, nice=-10, wineTopology=false`

### 3.2 NPU 超分要点
- `fsr4npud` 图按高度命名：`nf4_k1h_270/324/360/405/450`
- 960×540 无对应图 → NPU idle；**720×405 命中 `nf4_k1h_405`**
- Beyond 960990 走 SGSR/GPU，与 NPU 无关（结构上不可用）

### 3.3 电源/电池
- **假休眠**：fake-suspend（只黑屏不真睡，WiFi 全程关联，电源键不转发 Steam）
- **电池看门狗** `/etc/armada/battery-watchdog` + `armada-battery-watchdog.service`：
  - AC online → continue
  - 放电 && capacity<=5% 连续两轮 → poweroff（防 BMS ship mode 切断导致充电灯慢亮）
  - fake-suspend.active > 90min 且 off-AC → poweroff

### 3.4 已部署的可执行文件（在 ~/.local/bin/）
- `levelup-proto`（34993B 原生 LevelUp）、`levelup-launch`
- `openlist`（157M aarch64 静态）、`openlist-launch.sh`、`openlist-app.py`（备用）
- `workbuddy-launch`（WorkBuddy 启动器）
- Steam 库条目：OpenList、WorkBuddy（index 5/6）

---

## 4. ArmadaOS · OpenList（网盘聚合）

### 4.1 安装与启动
```bash
# 二进制放 ~/.local/bin/openlist（aarch64 静态，157M）
# 数据目录必须用：
mkdir -p ~/.local/share/openlist/data
nohup ~/.local/bin/openlist server --data ~/.local/share/openlist/data &
# 端口 5244，curl http://127.0.0.1:5244/ 应返 200
```
- 管理账号：`admin / WGAtfnXmPZpnwQD2xA6O`
- 陈旧 pid 会挡启动（`~/.local/bin/daemon/pid` 内容为已死进程号）→ 先删再 start

### 4.2 API 要点
- 登录：`POST /api/auth/login` 拿 token；`Authorization: <token>`（无 Bearer 前缀）
- 存储列表：`/api/admin/storage/list`；创建/更新：`/api/admin/storage/create` / `/api/admin/storage/update`
- ⚠️ `storage/update` 是 **POST 不是 PUT**（PUT 返 405）
- 驱动字段：`/api/admin/driver/info?driver=BaiduNetdisk`
- 所有 API 加 `--noproxy '*'`

### 4.3 百度网盘（BaiduNetdisk 驱动）
- 关键 addition：
  ```
  use_online_api=true
  api_url_address=https://api.oplist.org/baiduyun/renewapi
  refresh_token=<token>
  custom_crack_ua=netdisk
  ```
- ⚠️ **必须用授权平台 `server_use=true` 签发的 token**（打开「使用 OpenList 提供的参数」开关），否则刷新报 `invalid refresh token, sign is not matched`
- 授权平台：`https://api.oplist.org/#driver_txt=baiduyun_go&server_use=true`
- 刷新端点验证：`GET https://api.oplist.org/baiduyun/renewapi?refresh_ui=<RT>&server_use=true&driver_txt=baiduyun_go` → 200 且返回新 token 即成功
- 账号「王辕」uk=3576472126 VIP2，根目录 184 项

### 4.4 夸克网盘（Quark 驱动）
- addition：`cookie=<完整cookie串>` + `root_folder_id=0`
- **Cookie 获取**：授权平台扫码（`quarkyun_fn`）后，JWT 不是登录态；真正 Cookie 在浏览器里
- **解密 Chrome/360 Cookie 数据库**（Linux v10）：
  ```python
  # 库：~/.config/browser360/Default/Cookies（sqlite，cookies 表）
  # 密钥：PBKDF2(sha1, password=b'peanuts', salt=b'saltysalt', iter=1, dklen=16)
  # IV：b' '*16；AES-128-CBC 解 encrypted_value；去 PKCS7 padding
  # 关键字段：__pus（登录态）、__uid、__kps、__kp、isg、tfstk、b-user-id
  # 拼成 "k=v; k=v; ..." 一串
  ```
- 根目录 29 项（备份、文档、视频等）

### 4.5 数据同步（电脑 → 掌机）
- 停掌机 OpenList → 复制 `data.db` + `data.db-wal` + `data.db-shm`（**必须三个一起，WAL 里才有最新数据**）→ 重启
- 电脑端实际库：`~/.local/share/openlist/data/data.db`（注意别拷错成 `data.db` 上层那个）

---

## 5. ArmadaOS · WorkBuddy

- 程序目录：`~/.local/share/workbuddy/`（1.5G，aarch64 原生，含 Electron 运行时）
- 启动器：`~/.local/bin/workbuddy-launch`（内容 `exec ~/.local/share/workbuddy/workbuddy --no-sandbox "$@"`）
- 登录状态同步：`~/.workbuddy/` 下 `app/session/Cookies`、`app-config.json`、`skills/`、`memory/`、`MEMORY.md`、`claw-state/`、`clipboard-images/`（排除 cache/blobs/binaries/logs/traces/projects 等大目录）
- 首启慢属正常（Electron 初始化）

---

## 6. ⚠️ 重大教训：系统更新

### 6.1 本次事故（2026-11-20）
- 执行 `sudo dnf upgrade -y` 更新了 **887 个 Fedora 包**（含 kernel、mesa、atheros-firmware、NetworkManager 等）
- 后果：**WiFi 全无 + USB 无法枚举 + 桌面模式进不去（一进就重启 Steam）+ 三个服务失败**（levelup-dns-fix / systemd-sysext / vela-npu-boot）
- 判定：镜像式系统（bootc）不应做全量 dnf 包升级，底层组件不匹配 Odin2 Portal 硬件

### 6.2 正确更新方式（刷机后）
- 用 **`steamos-update`**（镜像式，A/B 分区，失败自动回滚）：
  ```bash
  sudo steamos-update check    # 查更新
  sudo steamos-update          # 安装（自动重启到新分区）
  ```
- 或在 Steam 界面系统更新里触发
- ⚠️ 当前系统版本 `20261020.danyi.9.oobefix` 已是最新，不需要动

### 6.3 回滚方法（若又出问题）
- **Armada Tools**（桌面应用/CLI，官方）→ 「回滚到上一个版本 / Roll back」，无需 Steam 运行
- 或开机按住 **音量-（Vol-）** + 电源键 → 启动菜单选旧版本/旧内核
- 或 TTY：`Ctrl+Alt+F2~F6` 登录 → `sudo dnf history list` → `sudo dnf history rollback <ID>` → `sudo reboot`
- 掌机无键盘时：Steam 控制台 `addnonsteamgame /usr/bin/konsole` 把终端加进库；或用 USB 键盘
- 数据都在 `/var/home` 分区，回滚/修复不动数据

---

## 7. 刷机后恢复清单（Checklist）

- [ ] SSH：安卓模式授权 odin_key、删 no-autostart；ArmadaOS 确认 wann.local
- [ ] 安卓：`settings put global wifi_sleep_policy 0`
- [ ] 安卓：云游戏守护 v5（netguard.sh + watchdog.sh + stream_auto.sh）+ sysctl 容错参数 + iptables STREAMISO 链 + `pm disable-user com.odin.fota`
- [ ] ArmadaOS：性能配置（720×405、LSFG 3x、game-tweaks.json）
- [ ] ArmadaOS：电池看门狗 + 假休眠
- [ ] ArmadaOS：OpenList（data 目录、admin 密码、百度/夸克重新授权）
- [ ] ArmadaOS：WorkBuddy（程序 + 登录状态同步）
- [ ] Steam 库：OpenList / WorkBuddy 条目
- [ ] ⛔ 不做：`dnf upgrade` 全量更新

---

## 8. 掌机设备信息速查

- 型号：AYANEO Odin2 Portal（SM8550，aarch64）
- 双系统：ArmadaOS（SteamOS 系，ID=armada）/ Android 13 + Magisk 31.1
- 内存 11G（Armada 模式）；内部存储 328G 总（sda20 分区 /var/home）
- 随身 WiFi：中兴 F50 Pro 5G MiFi（MU3356 / F50ProV1.0.0B25）
