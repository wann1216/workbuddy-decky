# 插件管理器（Plugin Manager）— Decky 插件后端
# 列出 ~/homebrew/plugins 下所有插件，支持彻底停用/启用（改名 plugin.json + 重启 plugin_loader）。
import asyncio
import json
import os
import re
import subprocess
import time
from pathlib import Path


def _plugins_dir():
    # plugin_loader 以 root 运行，~ 可能指向 /root；按 UNPRIVILEGED_PATH → 绝对路径 → ~ 的顺序找
    cands = [os.environ.get("UNPRIVILEGED_PATH", "") + "/plugins",
             "/var/home/armada/homebrew/plugins",
             os.path.expanduser("~/homebrew/plugins")]
    for p in cands:
        if p.strip("/") and Path(p).is_dir():
            return Path(p)
    return Path(cands[1])


PLUGINS_DIR = _plugins_dir()

# 特别重要的插件：黄色显示，停用需二次确认
PM_IMPORTANT = {
    "plugin-manager": "本插件：插件管理器。停用后将无法从界面管理插件，而且不能从界面恢复（需手动把 plugin.json.disabled 改回 plugin.json），所以停用前会再确认一次。",
    "workbuddy": "WorkBuddy 设备助手：对话运维、备份、手机文件收发、经验库。停用后此面板与全部自动化消失。",
    "armada-control": "ArmadaOS 系统控制：电源/休眠策略、按键与手柄映射、设备级设置。停用影响掌机系统功能。",
    "DeckyClash": "网络代理：分流规则与站点加速（GitHub 等走代理的规则在此维护）。停用后部分网络访问变慢或不通。",
}

PM_DESC = {
    "plugin-manager": "插件管理器：一行行列出已安装的全部 Decky 插件，开关一键彻底停用/启用（摘掉插件清单并重启插件加载器，后台任务与面板功能全部停掉/恢复），特别重要的插件黄色标注、停用需二次确认，底部显示选中插件的功能介绍。",
    "DeckyClash": "Clash/mihomo 代理面板：订阅、分流规则、TUN 模式。掌机访问 GitHub 等站点的加速/分流规则在这里维护。",
    "FrameWing": "画面超分与补帧：LSFG-VK 插帧与 FSR 超分，按游戏配置分辨率与帧率增强。",
    "Vela": "Vela 中文版：骁龙 NPU 按游戏超分（FSR4-NPU / SGSR3）与插帧，含系统文件包一键安装、游戏排除列表与面板汉化。",
    "armada-control": "ArmadaOS 系统控制：电源与休眠策略、按键/手柄映射、设备级设置。",
    "armada-emulation": "ArmadaOS 模拟器：游戏模拟器的安装与统一启动入口。",
    "armada-installer": "ArmadaOS 安装器：系统组件与应用的安装部署工具。",
    "armada-store": "ArmadaOS 应用商店：浏览与安装掌机应用。",
    "uu-accelerator": "UU 加速器：联机游戏网络加速（含 cgroup 与 DNS 转发兼容组件）。",
    "workbuddy": "WorkBuddy 设备助手：对话式运维、备份、手机文件收发、本地经验库与自动化任务。",
}


def plugins_state_sync():
    """已装插件清单：名称/版本/作者/启用态/是否特别重要/介绍。"""
    items = []
    try:
        dirs = sorted(PLUGINS_DIR.iterdir(), key=lambda p: p.name.lower())
    except OSError as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc), "items": []}
    for d in dirs:
        if not d.is_dir():
            continue
        pj, dis = d / "plugin.json", d / "plugin.json.disabled"
        enabled = pj.exists()
        if not enabled and not dis.exists():
            continue  # 不是插件目录
        meta = {}
        for cand in (pj, dis):
            try:
                meta = json.loads(cand.read_text(encoding="utf-8"))
                break
            except Exception:  # noqa: BLE001
                pass
        pkg = {}
        try:
            pkg = json.loads((d / "package.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
        pub = meta.get("publish") or {}
        items.append({
            "id": d.name,
            "name": meta.get("name") or d.name,
            "version": meta.get("version") or pkg.get("version") or "",
            "author": meta.get("author") or "",
            "enabled": bool(enabled),
            "important": d.name in PM_IMPORTANT,
            "desc": PM_DESC.get(d.name) or pub.get("description") or "",
        })
    items.sort(key=lambda it: (not it["important"], it["name"].lower()))
    return {"ok": True, "items": items}


def plugin_toggle_sync(folder, enable):
    """彻底停用/启用插件：改名 plugin.json（加载器只在启动时扫描），再调度重启加载器生效。"""
    name = str(folder or "")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name) or name in (".", ".."):
        return {"ok": False, "error": "bad plugin id"}
    d = PLUGINS_DIR / name
    pj, dis = d / "plugin.json", d / "plugin.json.disabled"
    if not d.is_dir() or (not pj.exists() and not dis.exists()):
        return {"ok": False, "error": "插件不存在: " + name}
    try:
        if enable and dis.exists() and not pj.exists():
            dis.rename(pj)
        elif not enable and pj.exists():
            pj.rename(dis)
    except OSError as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    # 加载器无热卸载，必须重启才「完全关闭」；systemd-run 脱离本进程树延迟触发，
    # 避免重启把未返回的调用一起杀掉
    restarted = False
    for unit in ("wb-pmtoggle", "wb-pmtoggle-%d" % int(time.time())):
        try:
            r = subprocess.run(
                ["systemd-run", "--collect", "--unit=" + unit,
                 "--on-active=2", "/usr/bin/systemctl", "restart", "plugin_loader"],
                check=False, capture_output=True, timeout=8)
            restarted = r.returncode == 0
        except Exception:  # noqa: BLE001
            restarted = False
        if restarted:
            break
    return {"ok": True, "id": name, "enabled": bool(enable), "restarting": restarted}


class Plugin:
    async def plugins_list(self):
        return await asyncio.to_thread(plugins_state_sync)

    async def plugin_toggle(self, folder, enable):
        return await asyncio.to_thread(plugin_toggle_sync, folder, bool(enable))

    async def _unload(self):
        return True
