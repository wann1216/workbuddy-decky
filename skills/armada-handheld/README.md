# Armada 掌机操作手册（WorkBuddy 技能）

AYN Odin 2 Portal（骁龙 8 Gen 2 / Armada OS 7.2.6）的通用操作经验：SSH 与提权、Decky 插件安装与汉化、Go 原生编译与 deb/绿色包打包、GTK+WebKit 页面离屏截图验证、systemd 与日志排错，以及 12 条踩过的坑。

## 作为 WorkBuddy 技能安装

```bash
git clone https://github.com/wann1216/armada-handheld.git \
  ~/.workbuddy/skills/armada-handheld
```

之后对话里提到「掌机 / armada / odin / decky 插件 / steam deck 类设备」时技能会自动加载，可直接执行命令。

## 内容

| 文件 | 说明 |
|---|---|
| `SKILL.md` | 主手册：环境参数、6 个常用配方（含插件汉化）、12 条坑、排错顺序 |
| `scripts/ssh.sh` | ssh 包装（默认密钥/IP，可用 `ARMADA_HOST`/`ARMADA_KEY` 覆盖） |
| `scripts/deploy.sh` | 传文件到掌机 + 自动备份 + 可选重启 |
| `scripts/decky_install.sh` | Decky 插件 sudo 安装 + `plugin_loader` 重载 + 日志检查 |
| `scripts/shot_webview.py` | GTK4+WebKit6 离屏截图模板（没屏幕也能验证界面） |

## 设备速查

```
ssh -i ~/.ssh/armada_ed25519 armada@192.168.31.239    # 密码 armada（也是 sudo）
```

## 注意

- 仓库里**不含任何私钥**；密钥请从你自己的设备复制。
- 掌机是日常在用的设备，替换二进制/重启服务前请先确认。
