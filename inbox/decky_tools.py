#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""workbuddy 设备端工具层：Decky 刷新 / Steam 快捷方式 / 压缩包结构分析。

被 installer.py 引用，也被面板的 host_exec 直接调用。
所有重操作（重启 loader、重启 Steam 会话）都走「延迟后台执行」，
避免把调用者（Decky 插件进程）一起杀掉导致结果回不去。
"""
import binascii
import io
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import tarfile
import time
import zipfile
from pathlib import Path

HOME = Path.home()
PLUGINS = HOME / "homebrew" / "plugins"
LOGS = HOME / "homebrew" / "logs"
STATE = HOME / ".config" / "wb-inbox"
STEAM = HOME / ".local/share/Steam"
LOADER_UNIT = "plugin_loader"
DECKY_PORT = 1337

# Decky 的安装位置：services/ 下就是 loader 本体 + 版本号，
# 社区版（armada 这种 ARM 机器）每次换版本都会在旁边留 .bak。
SERVICES = HOME / "homebrew" / "services"
# sudoers 里写的是绝对路径，裸名 "systemctl" 会被拒（实测 a password is required），
# 所以所有提权调用都必须用绝对路径。
SYSTEMCTL = "/usr/bin/systemctl"
CHOWN = "/usr/bin/chown"
LOADER_BIN = SERVICES / "PluginLoader"
LOADER_VER = SERVICES / ".loader.version"
DECKY_STATE = HOME / ".local" / "share" / "workbuddy-decky"

ARCHIVE_EXT = {".zip", ".7z", ".rar", ".tar", ".gz", ".xz", ".zst", ".tgz", ".tar.gz"}
EXE_EXT = {".exe", ".sh", ".AppImage", ".appimage", ".x86_64", ".x64", ".bin"}


# ------------------------------------------------------------------ 通用
def _run(cmd, timeout=60):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        return p.returncode, p.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return 124, "超时（%ss）" % timeout
    except Exception as exc:  # noqa: BLE001
        return 127, "%s: %s" % (type(exc).__name__, exc)


def _spawn(lines, tag):
    """把若干条 shell 命令丢到后台执行（调用者可以立刻返回）。"""
    STATE.mkdir(parents=True, exist_ok=True)
    sh = STATE / ("bg-%s-%s.sh" % (tag, time.strftime("%Y%m%d-%H%M%S")))
    sh.write_text("#!/bin/sh\n" + "\n".join(lines) + "\n", encoding="utf-8")
    try:
        sh.chmod(0o755)
    except OSError:
        pass
    try:
        subprocess.Popen(["/bin/sh", str(sh)], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return str(sh)
    except Exception:  # noqa: BLE001
        return ""


def _port_open(port, timeout=0.4):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def _sudo(cmd, timeout=60):
    """只用免密 sudo（白名单在 /etc/sudoers.d/workbuddy），失败就如实报错。"""
    rc, out = _run(["sudo", "-n"] + list(cmd), timeout=timeout)
    if rc != 0:
        return False, (out or "需要 root 权限（sudoers 未放行：%s）" % " ".join(cmd))[-400:]
    return True, out.strip()


# ------------------------------------------------------------------ Decky
def loader_pids():
    rc, out = _run(["pgrep", "-f", "homebrew/services/PluginLoader"], timeout=10)
    if rc != 0:
        return []
    return [int(x) for x in out.split() if x.isdigit()]


def plugin_meta(d):
    """读一个插件目录的元信息 + 最近一次被加载的日志时间。"""
    d = Path(d)
    meta = {}
    pj = d / "plugin.json"
    try:
        if pj.is_file():
            meta = json.loads(pj.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        meta = {}
    newest, newest_name = 0.0, ""
    log_dir = LOGS / d.name
    if log_dir.is_dir():
        for f in log_dir.glob("*"):
            try:
                ts = f.stat().st_mtime
            except OSError:
                continue
            if ts > newest:
                newest, newest_name = ts, f.name
    return {
        "dir": d.name,
        "name": meta.get("name") or d.name,
        "version": str(meta.get("version") or ""),
        "author": meta.get("author") or "",
        "disabled": (d / ".disabled").exists(),
        "has_main": (d / "main.py").is_file(),
        "has_dist": (d / "dist" / "index.js").is_file(),
        "last_load_log": newest_name,
        "last_load_ts": newest,
        "last_load": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(newest)) if newest else "",
    }


def plugins_list():
    if not PLUGINS.is_dir():
        return []
    return [plugin_meta(d) for d in sorted(PLUGINS.iterdir()) if d.is_dir()]


def find_plugin(key):
    """按目录名/显示名找插件，支持大小写与包含匹配（和面板卸载逻辑一致）。"""
    key = (key or "").strip()
    if not key:
        return None
    items = plugins_list()
    low = key.lower()
    for it in items:
        if it["dir"].lower() == low or str(it["name"]).lower() == low:
            return it
    for it in items:
        if it["dir"].lower().startswith(low) or str(it["name"]).lower().startswith(low):
            return it
    for it in items:
        if low in it["dir"].lower() or low in str(it["name"]).lower():
            return it
    return None


def decky_status():
    """Decky 总体状态：loader 进程 / 1337 API / Steam / 插件清单。

    「插件栏是否存在」的判定：
      - api_alive=False 或 loader_running=False → 前端拿不到插件列表，插件栏等于不存在
      - steam_running=False → 游戏模式界面没起，插件栏自然看不到
    """
    pids = loader_pids()
    return {
        "ok": True,
        "loader_running": bool(pids),
        "loader_pids": pids,
        "api_port": DECKY_PORT,
        "api_alive": _port_open(DECKY_PORT),
        "steam_running": _run(["pgrep", "-x", "steam"], timeout=10)[0] == 0,
        "plugins_dir": str(PLUGINS),
        "plugins": plugins_list(),
        "verdict": ("正常" if (pids and _port_open(DECKY_PORT))
                    else ("loader 在跑但 API 未响应" if pids else "loader 没在运行")),
    }


def _read_text(path):
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def loader_version():
    """当前 loader 版本号（形如 v3.3.1），读不到就返回空串。"""
    return _read_text(LOADER_VER)


def _ver_key(v):
    """v4.0.0-pre1 / 3.3.1 → 可比较的数字元组。"""
    nums = [int(x) for x in re.findall(r"\d+", str(v or ""))][:4]
    while len(nums) < 4:
        nums.append(0)
    return tuple(nums)


def _backup_of(ver):
    return SERVICES / ("PluginLoader.%s.bak" % ver)


def _valid_loader(p):
    """备份是否像个能跑的 loader：ELF 头 + 至少 1MB。

    这条很重要 —— 更新失败时可能留下一个 0.1MB 的残包或被截断的文件，
    回滚到那种东西等于把机器彻底弄死。宁可报「没有可用备份」也不能选它。
    """
    try:
        if not p.is_file() or p.stat().st_size < 1024 * 1024:
            return False
        with open(p, "rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


GUARD_TIMER = "wb-decky-guard.timer"
GUARD_LOG = DECKY_STATE / "decky-guard.log"


OS_RELEASE = Path("/etc/os-release")
ORIGIN_GLOB = "/sysroot/ostree/deploy/*/deploy/*.origin"
GHCR_REPO = "armada-os/armada"


def _osinfo():
    """读 /etc/os-release —— 非 root 可读，不碰 bootc。"""
    d = {}
    try:
        for line in OS_RELEASE.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                k, _, v = line.partition("=")
                d[k.strip()] = v.strip().strip('"')
    except OSError:
        pass
    return d


def _channel():
    """从 ostree origin 里解析镜像引用，得到仓库/渠道。

    origin 里的 container-image-reference 形如
    `ostree-unverified-registry:ghcr.io/armada-os/armada:testing`，
    取最后一段就是渠道（testing / beta / stable）。
    """
    import glob
    cands = sorted(glob.glob(ORIGIN_GLOB), key=lambda x: os.path.getmtime(x), reverse=True)
    for f in cands:
        try:
            txt = Path(f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in txt.splitlines():
            if line.startswith("container-image-reference"):
                ref = line.partition("=")[2].strip()
                ref = ref.split(":", 1)[-1] if ref.startswith("ostree-") else ref
                # ghcr.io/armada-os/armada:testing
                tag = ref.rsplit(":", 1)[-1] if ":" in ref.rsplit("/", 1)[-1] else ""
                return {"ref": ref, "channel": tag}
    return {"ref": "", "channel": ""}


def _human_uptime():
    try:
        secs = int(float(Path("/proc/uptime").read_text().split()[0]))
    except (OSError, ValueError, IndexError):
        return ""
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return "%d 天 %d 小时" % (d, h)
    if h:
        return "%d 小时 %d 分" % (h, m)
    return "%d 分钟" % max(m, 1)


def _curl_json(url, headers=(), timeout=12, follow=False, tries=10):
    """用 curl 取 JSON，失败自动重试。

    两个实测结论：
    1) 这条路被干扰得很厉害：实测同一时刻 百度 6/6、deepseek 6/6，
       但 ghcr.io 只有 4/6、github.com 只有 2/6 —— 不是本机网络问题，
       是到 GitHub 的国际线路被干扰（TLS 层 `unexpected eof while reading`，
       curl rc=35）。掌机侧治不了根因，只能重试。
       失败是秒级快速失败，所以把重试拉到 10 次，代价很小。
    2) 用 curl 而不是 urllib 也不够 —— 两边都会撞这个错误，但 curl 能
       明确拿到 rc=35 便于判断，且行为稳定（urllib 会抛各种 INTERNAL_ERROR）。
    """
    cmd = ["/usr/bin/curl", "-sS", "-m", str(timeout)]
    if follow:
        cmd.append("-L")          # blob 会 302，不加 -L 拿到 0 字节
    for h in headers:
        cmd += ["-H", h]
    cmd.append(url)

    last = ""
    for i in range(max(1, tries)):
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=timeout + 6)
        except (OSError, subprocess.TimeoutExpired) as exc:
            last = "%s: %s" % (type(exc).__name__, exc)
        else:
            if r.returncode == 0:
                body = (r.stdout or b"").decode("utf-8", "replace")
                if body.strip():
                    try:
                        return json.loads(body), ""
                    except ValueError:
                        return None, "响应不是 JSON：%s" % body[:80]
                last = "空响应"
            else:
                last = (r.stderr or b"").decode("utf-8", "replace").strip() or "rc=%d" % r.returncode
        if i + 1 < tries:
            time.sleep(0.25)
    return None, last[:140]


def _ghcr_version(channel):
    """联网查渠道最新版本号。失败返回 (None, 原因)。重试交给 curl 自己（--retry）。"""
    tok, err = _curl_json(
        "https://ghcr.io/token?scope=repository:%s:pull&service=ghcr.io" % GHCR_REPO,
        timeout=15)
    if not tok:
        return None, err
    token = tok.get("token") or ""
    if not token:
        return None, "拿不到 ghcr token"

    auth = "Authorization: Bearer " + token
    accept = ("Accept: application/vnd.oci.image.index.v1+json,"
              "application/vnd.oci.image.manifest.v1+json")
    man, err = _curl_json("https://ghcr.io/v2/%s/manifests/%s" % (GHCR_REPO, channel),
                          [auth, accept], timeout=15)
    if not man:
        return None, err

    cfg = (man.get("config") or {}).get("digest")
    if not cfg:
        # 多架构 index：找 arm64 子清单
        for m in man.get("manifests") or []:
            if (m.get("platform") or {}).get("architecture") == "arm64":
                sub, err = _curl_json(
                    "https://ghcr.io/v2/%s/manifests/%s" % (GHCR_REPO, m["digest"]),
                    [auth, "Accept: application/vnd.oci.image.manifest.v1+json"], timeout=15)
                if sub:
                    cfg = (sub.get("config") or {}).get("digest")
                break
    if not cfg:
        return None, "清单里没有 arm64 配置"

    blob, err = _curl_json("https://ghcr.io/v2/%s/blobs/%s" % (GHCR_REPO, cfg),
                           [auth], timeout=25, follow=True)
    if not blob:
        return None, err
    labels = (blob.get("config") or {}).get("Labels") or {}
    return labels.get("org.opencontainers.image.version"), ""


# 允许看日志的 unit —— 白名单，不接受任意 unit 名。
# 理由：journalctl 能读到系统里几乎所有日志，这等于一个信息读取面，
# 限定在「排障真正会用到的那几个」就够，别开成任意读取。
LOG_UNITS = {
    "plugin_loader": "Decky 插件加载器",
    "wb-inbox": "手机收件箱服务（8790）",
    "wb-device": "本地运维端口（8765）",
    "wb-decky-guard": "自动回滚点守护",
    "armada-powerd": "功耗策略",
    "armada-control": "Armada 特权设置服务",
    "upower": "电池管理",
    # Steam 不是 systemd unit，所以这里放的是 Steam 会话实际相关的几个服务：
    # steamos-manager 是 SteamOS 管理层，armada-guestos 给 Steam 的 x86 兼容层铺根文件系统。
    "steamos-manager": "SteamOS 管理层",
    "armada-guestos": "Steam 的 FEX x86 兼容层",
    "armada-ssc": "陀螺仪传感器",
    "armada-battery-watchdog": "电池看门狗（防 BMS 断电）",
}
POWER_CONF = Path("/etc/armada/power-profiles.conf")
GAME_TWEAKS = Path("/etc/armada/game-tweaks.json")


def _norm_key(x):
    """把名字归一化成纯小写字母数字，用于跨写法匹配。

    `PluginLoader` / `plugin_loader` / `plugin_loader.service` 归一后都是
    `pluginloader`，这样日志行里的进程名和 unit 名才能对上。
    """
    return re.sub(r"[^a-z0-9]", "", str(x).lower())


def _journal(args, timeout=25):
    return _run(["/usr/bin/journalctl"] + args + ["--no-pager", "-o", "short-iso"], timeout=timeout)


def logs(arg=""):
    """看白名单 unit 的日志。arg 留空=总览（最近告警），arg=unit 名=看该 unit 尾部。"""
    key = (arg or "").strip()
    if not key:
        # 总览：最近 1 小时所有白名单 unit 的日志，自己按关键词筛错误。
        #
        # 注意**不能**用 journalctl -p warning：实测 plugin_loader 的报错是
        # 打到 stdout 的（`get_latest_version: failed with <urlopen error ...>`），
        # journald 记为 info 级，-p warning 一条都抓不到 —— 会给出「没有告警」
        # 这种与事实相反的结论，比不查更坏。
        args = ["--since", "-1h", "-n", "400"]
        for u in LOG_UNITS:
            args += ["-u", u]
        rc, out = _journal(args)
        lines = [x for x in out.splitlines() if x.strip() and not x.startswith("-- ")]
        bad = [x for x in lines if re.search(
            r"\b(error|failed|failure|fatal|denied|crash|refused|unable|exception)\b",
            x, re.I)]
        counts = {}
        for ln in bad:
            n = _norm_key(ln)
            for u in LOG_UNITS:
                # 日志行里 unit 名的写法有三种，必须都能认：
                #   进程自己打：`PluginLoader[12610]: ...`   ← 大小写和 unit 名不同！
                #   自己的全名：`wb-inbox[1234]: ...`
                #   systemd 代打：`systemd[1]: plugin_loader.service: Failed ...`
                # 之前只匹配 `unit[`，一个都认不出，counts 永远是空。
                if _norm_key(u) in n:
                    counts[u] = counts.get(u, 0) + 1
                    break
        if not bad:
            msg = "最近 1 小时查了 %d 行日志，没发现错误" % len(lines)
        else:
            msg = "最近 1 小时 %d 行日志里有 %d 行像错误" % (len(lines), len(bad))
        return {
            "ok": True,
            "scope": "最近 1 小时（全部级别，按关键词筛）",
            "units": sorted(LOG_UNITS),
            "scanned": len(lines),
            "counts": counts,
            "recent": bad[-12:],
            "message": msg,
        }

    if key not in LOG_UNITS:
        return {"ok": False,
                "error": "只能看这几个的日志：%s" % "、".join(sorted(LOG_UNITS)),
                "available": sorted(LOG_UNITS)}

    rc, out = _journal(["-u", key, "-n", "40"])
    lines = [x for x in out.splitlines() if x.strip() and not x.startswith("-- ")]
    # 顺手标出错误行，模型更容易抓到重点
    errs = [x for x in lines if re.search(r"\b(error|failed|fatal|denied|crash)\b", x, re.I)]
    return {
        "ok": True,
        "unit": key,
        "desc": LOG_UNITS[key],
        "lines": lines,
        "error_lines": errs[-8:],
        "message": "%s：%d 行日志，其中 %d 行像错误" % (LOG_UNITS[key], len(lines), len(errs)),
    }


def _conf_profile():
    """解析 /etc/armada/power-profiles.conf，返回 (默认档, {档名: {k: v}})。"""
    default, profiles, cur = "", {}, ""
    try:
        txt = POWER_CONF.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", {}
    for raw in txt.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            cur = line[1:-1].strip()
            if cur.startswith("profile."):
                cur = cur.split(".", 1)[1]
                profiles.setdefault(cur, {})
            else:
                cur = ""
            continue
        if "=" in line:
            k, _, v = line.partition("=")
            k, v = k.strip(), v.strip()
            if cur:
                profiles.setdefault(cur, {})[k] = v
            elif k == "default_profile":
                default = v
    return default, profiles


def power_status():
    """功耗档位与热/电状态 —— **只读**，不改任何东西。"""
    default, profiles = _conf_profile()
    cur = profiles.get(default) or {}
    gov = _read_text(Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"))
    fmin = _read_text(Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_min_freq"))
    fmax = _read_text(Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq"))

    def mhz(v):
        try:
            return "%d MHz" % (int(v) // 1000)
        except (TypeError, ValueError):
            return "?"

    # 温度：这台机器有 41 个 zone，只报最高的几个
    temps = []
    import glob as _glob
    for f in _glob.glob("/sys/class/thermal/thermal_zone*/temp"):
        v = _read_text(Path(f))
        try:
            temps.append(int(v) / 1000.0)
        except (TypeError, ValueError):
            continue
    temps.sort(reverse=True)

    # GPU：真实上限不在配置文件里（performance 档没配 gpu_max），
    # 得看 devfreq。armada-powerd 自己也是从 /sys/class/devfreq/*.gpu 读的，
    # 节点名是 3d00000.gpu（Adreno），档位 220~680MHz。
    def gmhz(v):
        """devfreq 的频率单位是 **Hz**（680000000），不是 CPU 那种 kHz。
        之前直接套用 CPU 的换算，显示成 680000 MHz，离谱。"""
        try:
            return "%d MHz" % (int(v) // 1000000)
        except (TypeError, ValueError):
            return "?"

    gpu = {}
    import glob as _g2
    for d in _g2.glob("/sys/class/devfreq/*.gpu"):
        cur_g = _read_text(Path(d) / "cur_freq")
        max_g = _read_text(Path(d) / "max_freq")
        min_g = _read_text(Path(d) / "min_freq")
        gov_g = _read_text(Path(d) / "governor")
        avail = _read_text(Path(d) / "available_frequencies").split()
        try:
            freqs = [int(x) for x in avail]
        except ValueError:
            freqs = []
        stock = max(freqs) if freqs else (int(max_g) if max_g.isdigit() else 0)
        try:
            pct = round(int(max_g) * 100.0 / stock) if stock else None
        except (TypeError, ValueError):
            pct = None
        gpu = {
            "dev": Path(d).name,
            "governor": gov_g,
            "cur": gmhz(cur_g),
            "min": gmhz(min_g),
            "max": gmhz(max_g),
            "stock_max": gmhz(str(stock)) if stock else "",
            "max_percent": pct,
            "levels": len(freqs),
        }
        break

    batt = _read_text(Path("/sys/class/power_supply/battery/capacity"))
    tweaks = {}
    try:
        tweaks = json.loads(GAME_TWEAKS.read_text(encoding="utf-8")).get("global") or {}
    except (OSError, ValueError):
        pass

    bits = []
    if default:
        bits.append("档位 %s" % default)
    if gov:
        bits.append("CPU %s %s~%s" % (gov, mhz(fmin), mhz(fmax)))
    if gpu.get("max"):
        bits.append("GPU %s（上限 %s%s）" % (
            gpu["cur"], gpu["max"],
            "" if gpu.get("max_percent") is None else " / %d%%" % gpu["max_percent"]))
    if temps:
        bits.append("最高 %.1f°C" % temps[0])
    if batt:
        bits.append("电量 %s%%" % batt)

    return {
        "ok": True,
        "profile": default,
        "profiles": profiles,
        "cpu": {"governor": gov, "min": mhz(fmin), "max": mhz(fmax)},
        "gpu": gpu,
        "gpu_max": cur.get("gpu_max", ""),
        "temps_top": ["%.1f°C" % t for t in temps[:4]],
        "temp_max": ("%.1f°C" % temps[0]) if temps else "",
        "battery": batt + "%" if batt else "",
        "game_cores": tweaks,
        "note": "只读：这里只报告当前状态，不修改任何功耗设置",
        "message": " · ".join(bits) or "读不到功耗信息",
    }


# ---------------------------------------------------------------- 优化相关设置
# 掌机上的「优化」不止功耗档位一件事。四类插件各管一段，光看 CPU/GPU 会漏：
#   upscale    → Vela 超分（SGSR3 / FSR4-NPU），per-game 存 kits/<appid>/launch.json
#   lsfg-vk    → 插帧倍率与目标帧率，全局 + per-game profile 在 conf-v2.toml
#   FrameWing  → 帧生成/兼容层绕行（base_fps、dxvkFrameRate 之类），profiles.json
#   armada-control（底层 armada-powerd） → 功耗档位 / GPU 上限
UPSCALE_DIR = HOME / "homebrew" / "settings" / "upscale"
UPSCALE_KITS = UPSCALE_DIR / "kits"
LSFG_CONF = HOME / ".config" / "lsfg-vk-arm64" / "conf-v2.toml"
FRAMEWING_PROFILES = HOME / ".local" / "share" / "framewing" / "profiles.json"


def _load_json_soft(path):
    """读 JSON；文件不在或坏了都返回 None（不抛，免得一条读不到整条命令失败）。"""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _parse_toml_soft(path):
    """读 TOML。优先 tomllib（3.11+），没有就退回手写的极简解析。

    掌机是 Python 3.14，正常走 tomllib；fallback 只是防止换环境后整个命令哑掉。
    """
    try:
        import tomllib  # noqa: PLC0415
        return tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        pass
    out, sect = {}, None
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[[") and line.endswith("]]"):
                sect = []
                out.setdefault(line[2:-2], []).append({})
                continue
            if line.startswith("[") and line.endswith("]"):
                sect = out.setdefault(line[1:-1], {})
                continue
            if "=" in line and isinstance(sect, dict):
                k, _, v = line.partition("=")
                sect[k.strip()] = v.strip().strip('"')
    except OSError:
        return {}
    return out


def _upscale_summary(want_app=None):
    """超分（Vela / SGSR3）现状：全局开关了哪些游戏 + per-game 启动参数。"""
    conf = _load_json_soft(UPSCALE_DIR / "settings.json") or {}
    sgsr3 = [str(x) for x in (conf.get("sgsr3") or [])]
    games = []
    if UPSCALE_KITS.is_dir():
        for d in sorted(UPSCALE_KITS.iterdir()):
            if not d.is_dir():
                continue
            launch = _load_json_soft(d / "launch.json") or {}
            if not launch:
                continue
            appid = str(launch.get("appid") or d.name)
            if want_app and appid != want_app:
                continue
            games.append({
                "appid": appid,
                "on": bool(launch.get("on")),
                "mode": launch.get("mode") or "",
                "sgsr3": appid in sgsr3,
            })
    return {
        "plugin": "upscale（Vela 超分 / SGSR3 / FSR4-NPU）",
        "sgsr3_appids": sgsr3,
        "gamescope_reset": conf.get("gamescope_reset"),
        "games": games,
        "config": str(UPSCALE_DIR / "settings.json"),
    }


def _lsfg_summary(want_app=None):
    """插帧（LSFG-VK）现状：倍率、目标帧率、per-game profile。"""
    conf = _parse_toml_soft(LSFG_CONF)
    glob_ = conf.get("global") or {}
    profs = []
    for pr in (conf.get("profile") or []):
        if not isinstance(pr, dict):
            continue
        active = [str(x) for x in (pr.get("active_in") or [])]
        if want_app and want_app not in active:
            continue
        profs.append({
            "name": pr.get("name") or "",
            "apps": active,
            "multiplier": pr.get("multiplier"),
            "target_fps": pr.get("target_fps"),
            "pacing": pr.get("pacing_mode") or "",
            "adaptive": pr.get("adaptive_recovery"),
        })
    return {
        "plugin": "lsfg-vk-arm64（插帧）",
        "dll_ok": bool(glob_.get("dll")),
        "allow_fp16": glob_.get("allow_fp16"),
        "profiles": profs,
        "config": str(LSFG_CONF),
    }


def _framewing_summary(want_app=None):
    """FrameWing 现状：base_fps 与关键绕行开关（per-appid）。"""
    data = _load_json_soft(FRAMEWING_PROFILES) or {}
    out = []
    for appid, pr in (data.items() if isinstance(data, dict) else []):
        if not isinstance(pr, dict):
            continue
        if want_app and str(appid) != want_app:
            continue
        wa = pr.get("workarounds") or {}
        out.append({
            "appid": str(appid),
            "base_fps": pr.get("base_fps"),
            "dxvk_fps": wa.get("dxvkFrameRate"),
            "hdr_off": wa.get("disableHdr"),
            "zink": wa.get("enableZink"),
            "wow64": wa.get("enableWow64"),
        })
    return {
        "plugin": "FrameWing（帧生成 / 兼容绕行）",
        "profiles": out,
        "config": str(FRAMEWING_PROFILES),
    }


def opt_status(appid=""):
    """一次性汇总「优化」相关设置 —— **只读**。

    为什么要合成一条命令：用户问「为什么卡」时，正确的排查面是
    功耗档位 + 超分 + 插帧 + 帧生成 四件事，只看 CPU/GPU 会得出错结论
    （比如 GPU 上限被压到 80%、插帧倍率 3x 却只有 30 帧，那瓶颈根本不在功耗）。
    """
    appid = str(appid or "").strip()
    ps = power_status()
    power = {
        "profile": ps.get("profile") or "",
        "cpu": ps.get("cpu"),
        "gpu": ps.get("gpu"),
        "gpu_max": ps.get("gpu_max") or "",
        "temp_max": ps.get("temp_max") or "",
        "battery": ps.get("battery") or "",
    }
    try:
        up = _upscale_summary(appid or None)
    except Exception as exc:  # noqa: BLE001
        up = {"error": str(exc)}
    try:
        lsfg = _lsfg_summary(appid or None)
    except Exception as exc:  # noqa: BLE001
        lsfg = {"error": str(exc)}
    try:
        fw = _framewing_summary(appid or None)
    except Exception as exc:  # noqa: BLE001
        fw = {"error": str(exc)}

    bits = []
    if power.get("profile"):
        bits.append("功耗 %s" % power["profile"])
    gmax = ((power.get("gpu") or {}).get("max") or "")
    if gmax:
        bits.append("GPU 上限 %s" % gmax)
    if up.get("sgsr3_appids"):
        bits.append("超分 SGSR3 %d 款" % len(up["sgsr3_appids"]))
    if up.get("games"):
        on = [g for g in up["games"] if g.get("on")]
        bits.append("超分启用 %d/%d 款" % (len(on), len(up["games"])))
    if lsfg.get("profiles"):
        m = [str(p.get("multiplier")) for p in lsfg["profiles"] if p.get("multiplier")]
        bits.append("插帧 %d 档%s" % (len(lsfg["profiles"]),
                                     ("（倍率 " + "/".join(m[:3]) + "）") if m else ""))
    if fw.get("profiles"):
        bits.append("FrameWing %d 款" % len(fw["profiles"]))

    return {
        "ok": True,
        "appid": appid,
        "power": power,
        "upscale": up,
        "lsfg": lsfg,
        "framewing": fw,
        "note": ("只读：只报告超分/插帧/帧生成/功耗的当前设置。"
                 "要改这些必须回到对应插件面板，或用电脑上的 WorkBuddy 处理"),
        "message": " · ".join(bits) or "读不到优化相关设置",
    }


BOOTC_TIMER = "bootc-fetch-apply-updates.timer"
BOOTC_LOG = DECKY_STATE / "bootc-updates.log"
BOOTC_STAGED = DECKY_STATE / "bootc-staged-version"


def auto_update_status():
    """系统镜像自动更新的状态。

    注意区分三个「更新」：
    - 这个只管**整个系统镜像**（bootc upgrade），不管 Decky 插件
    - 定时器 enabled/active = 会每 8 小时检查并通过 bootc 拉新镜像**排队**
    - `bootc upgrade` 没有 --reboot，所以**不会自己重启**，只是占硬盘等下次重启生效
    """
    rc, out = _run(["/usr/bin/systemctl", "show", BOOTC_TIMER,
                    "-p", "UnitFileState", "-p", "ActiveState"], timeout=8)
    enabled = active = ""
    for line in out.splitlines():
        k, _, v = line.partition("=")
        if k == "UnitFileState":
            enabled = v.strip()
        elif k == "ActiveState":
            active = v.strip()

    nxt = ""
    rc2, lt = _run(["/usr/bin/systemctl", "list-timers", BOOTC_TIMER, "--no-pager"], timeout=8)
    for line in lt.splitlines():
        if BOOTC_TIMER in line:
            parts = line.split()
            if len(parts) >= 3:
                nxt = " ".join(parts[:3])
            break

    staged = _read_text(BOOTC_STAGED)
    last = ""
    try:
        if BOOTC_LOG.is_file():
            lines = BOOTC_LOG.read_text(encoding="utf-8", errors="replace").splitlines()
            last = lines[-1] if lines else ""
    except OSError:
        pass

    on = (enabled == "enabled" and active == "active")
    bits = ["系统镜像自动更新：%s" % ("已开启" if on else "未开启")]
    if enabled == "masked":
        bits.append("（masked，被明确禁用）")
    if nxt:
        bits.append("下次检查 %s" % nxt)
    if staged:
        bits.append("已有新版本 %s 待重启生效" % staged)
    return {
        "ok": True,
        "timer": BOOTC_TIMER,
        "enabled": enabled,
        "active": active,
        "next": nxt,
        "staged_version": staged,
        "last_record": last,
        "note": "只更新系统镜像；不会自动重启，需手动重启才生效",
        "message": " · ".join(bits),
    }


def system_info(check=False):
    """系统版本与渠道。check=True 时额外联网比对渠道最新版（耗时几秒）。"""
    osi = _osinfo()
    ch = _channel()
    ver = osi.get("IMAGE_VERSION") or osi.get("VERSION") or osi.get("BUILD_ID") or ""
    out = {
        "ok": True,
        "name": osi.get("NAME") or "",
        "version": ver,
        "channel": ch.get("channel") or "",
        "image": ch.get("ref") or "",
        "kernel": os.uname().release,
        "uptime": _human_uptime(),
        "message": "%s %s（渠道 %s）" % (osi.get("NAME") or "系统", ver,
                                       ch.get("channel") or "未知"),
    }
    try:
        out["auto_update"] = auto_update_status()
    except Exception:  # noqa: BLE001
        pass
    if not check:
        return out

    latest, err = _ghcr_version(ch.get("channel") or "beta")
    if latest:
        out["latest"] = latest
        if latest == ver:
            out["up_to_date"] = True
            out["message"] += "，已是最新"
        else:
            out["up_to_date"] = False
            out["message"] += "，渠道最新为 %s（可升级）" % latest
    else:
        out["check_error"] = err
        # rc=35/28 基本就是这条网络通道抖，别把 curl 错误码甩给用户
        if any(k in err for k in ("rc=35", "rc=28", "eof", "EOF", "timed out", "timeout")):
            out["message"] += "，暂时连不上更新服务器（网络不稳，过会儿再试）"
        else:
            out["message"] += "，检查更新失败（%s）" % err
    return out


def guard_status():
    """自动回滚点守护的运行情况：定时器状态 + 下次时间 + 最近一次动作。

    这块是给用户看的「我不用管，它自己在存」的证据。
    """
    # 一次 systemctl show 拿到启停状态，省掉两次 fork（每次约 30ms）
    rc, out = _run(["systemctl", "show", GUARD_TIMER,
                    "-p", "UnitFileState", "-p", "ActiveState"], timeout=8)
    enabled = active = ""
    for line in out.splitlines():
        k, _, v = line.partition("=")
        if k == "UnitFileState":
            enabled = v.strip()
        elif k == "ActiveState":
            active = v.strip()
    # 下次触发时间非 root 读不到，从 list-timers 取（第二列）
    rc2, lt = _run(["systemctl", "list-timers", GUARD_TIMER, "--no-pager"], timeout=8)
    nxt = ""
    for line in lt.splitlines():
        if GUARD_TIMER in line:
            parts = line.split()
            if len(parts) >= 3:
                nxt = " ".join(parts[:3])
            break
    # 最近日志（只取最后几行有用的）
    lines = []
    try:
        if GUARD_LOG.is_file():
            lines = GUARD_LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-6:]
    except OSError:
        pass
    last_rollback = ""
    for ln in reversed(lines):
        if "rollback: recovered at" in ln or "auto-rollback" in ln:
            last_rollback = ln
            break
    return {
        "ok": True,
        "timer": GUARD_TIMER,
        "enabled": enabled,
        "active": active,
        "next": nxt.strip(),
        "interval": "每 10 分钟 + 开机 90 秒后",
        "recent": lines,
        "last_rollback": last_rollback,
    }


def decky_versions():
    """列出 services/ 下所有能用的 loader 版本（当前一份 + 若干 .bak）。

    社区版（ARM 掌机这类）换版本时会在旁边留 PluginLoader.vX.Y.Z.bak，
    这就是天然的回滚点。没有备份的机器会返回空列表，前端据此只显示「修复」。
    """
    cur = loader_version()
    out = []
    seen = set()
    try:
        entries = sorted(SERVICES.iterdir())
    except OSError:
        entries = []
    for f in entries:
        name = f.name
        if name == "PluginLoader":
            out.append({
                "version": cur or "?",
                "path": str(f),
                "size": f.stat().st_size if f.is_file() else 0,
                "mtime": int(f.stat().st_mtime) if f.is_file() else 0,
                "active": True,
                "valid": _valid_loader(f),
                "file": name,
            })
            if cur:
                seen.add(cur)
            continue
        m = re.match(r"^PluginLoader\.(v?[0-9][0-9A-Za-z.\-]*)\.bak$", name)
        if not m:
            continue
        ver = m.group(1)
        if not ver.startswith("v"):
            ver = "v" + ver
        if ver in seen:
            continue
        seen.add(ver)
        try:
            st = f.stat()
        except OSError:
            continue
        out.append({
            "version": ver,
            "path": str(f),
            "size": st.st_size,
            "mtime": int(st.st_mtime),
            "active": False,
            "valid": _valid_loader(f),
            "file": name,
        })
    out.sort(key=lambda x: (_ver_key(x["version"]), x["mtime"]), reverse=True)
    return out


def _history_load():
    p = DECKY_STATE / "decky-history.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _history_remember(ver, note=""):
    """把版本登记进历史（幂等：连续同名不重复写）。"""
    if not ver:
        return []
    hist = _history_load()
    if hist and hist[-1].get("version") == ver:
        return hist
    hist.append({"version": ver, "t": int(time.time()), "note": note})
    hist = hist[-40:]
    try:
        DECKY_STATE.mkdir(parents=True, exist_ok=True)
        (DECKY_STATE / "decky-history.json").write_text(
            json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    return hist


def _loader_backups():
    """services/ 下所有**有效**的 loader 备份：[(版本, 路径, 版本号元组)]。"""
    out = []
    try:
        files = list(SERVICES.glob("PluginLoader.*.bak"))
    except OSError:
        return out
    for f in files:
        m = re.match(r"^PluginLoader\.(v?[0-9][0-9A-Za-z.\-]*)\.bak$", f.name)
        if not m or not _valid_loader(f):
            continue
        v = m.group(1) if m.group(1).startswith("v") else "v" + m.group(1)
        out.append((v, f, _ver_key(v)))
    return out


def _pick_loader_backup(cur):
    """挑唯一该留的那份：优先「比当前更老的最新一份」，否则当前版本自己的拷贝。"""
    cur_key = _ver_key(cur) if cur and cur != "unknown" else None
    backs = _loader_backups()
    if cur_key is not None:
        older = [x for x in backs if x[2] < cur_key]
        if older:
            older.sort(key=lambda x: x[2], reverse=True)
            return older[0]
        for x in backs:
            if x[2] == cur_key:
                return x
        return None
    backs.sort(key=lambda x: x[2], reverse=True)
    return backs[0] if backs else None


def _prune_loader_backups(keep_path):
    """只留 keep_path 一份，其余全删（含比当前更新的预发布包、残包）。

    返回 (删掉的份数, 释放字节)。
    """
    n = freed = 0
    try:
        files = list(SERVICES.glob("PluginLoader.*.bak"))
    except OSError:
        return n, freed
    for f in files:
        if keep_path is not None and f == keep_path:
            continue
        try:
            sz = f.stat().st_size
            f.unlink()
            n += 1
            freed += sz
        except OSError:
            pass
    return n, freed


def decky_backup():
    """保证「有且只有一个」loader 回滚点（幂等）。

    2026-12-01 收紧：原来每个版本都存一份 33MB 的完整镜像，上限 8 份 = 264MB。
    实测那些备份往往一份都用不上 —— 与当前文件同内容的副本回滚不了，
    比当前更新的预发布版（ver_key >= cur）回滚逻辑也不会选，全是白占。
    现在只留 1 份：优先「比当前更老的最新一份」（真能回滚的目标），
    没有更老的就留当前版本自己的拷贝（下次升级后它就是更老的那份）。
    """
    cur = loader_version() or "unknown"
    ver = cur if cur.startswith("v") else ("v" + cur if cur != "unknown" else "")
    _history_remember(ver, "snapshot")
    if not LOADER_BIN.is_file():
        return {"ok": False, "error": "找不到 loader 本体：%s" % LOADER_BIN, "version": ver}

    have = _pick_loader_backup(ver) if ver else None
    if have is not None:
        v, f, _k = have
        n, freed = _prune_loader_backups(f)
        extra = ("，清掉 %d 份多余备份释放 %.1f MB" % (n, freed / 1048576.0)) if n else ""
        try:
            mb = f.stat().st_size / 1048576.0
        except OSError:
            mb = 0.0
        return {"ok": True, "version": ver, "path": str(f), "created": False,
                "message": "回滚点已有 %s（%.1f MB），不再多存一份%s" % (v, mb, extra)}

    dst = _backup_of(ver) if ver else SERVICES / "PluginLoader.bak"
    try:
        shutil.copy2(LOADER_BIN, dst)
    except OSError as exc:
        # 属主被 Decky 更新改成 root 时，目录可能写不进去
        ok, _msg = _sudo([CHOWN, "-R", "armada:armada", str(SERVICES)])
        if not ok:
            return {"ok": False, "error": "备份失败（%s），且抢不回属主" % exc, "version": ver}
        try:
            shutil.copy2(LOADER_BIN, dst)
        except OSError as exc2:
            return {"ok": False, "error": "备份失败：%s" % exc2, "version": ver}
    if LOADER_VER.is_file():
        try:
            shutil.copy2(LOADER_VER, SERVICES / (".loader.version.%s.bak" % ver))
        except OSError:
            pass
    n, freed = _prune_loader_backups(dst)
    extra = ("，清掉 %d 份多余备份释放 %.1f MB" % (n, freed / 1048576.0)) if n else ""
    return {"ok": True, "version": ver, "path": str(dst), "created": True,
            "message": "已把 %s 存成回滚点（%.1f MB）%s"
                       % (ver, dst.stat().st_size / 1048576.0, extra)}


def _pick_rollback_target(arg=""):
    """挑回滚目标：显式指定 > 历史里的上一个 > 版本号最接近的旧备份。"""
    arg = (arg or "").strip()
    cur = loader_version()
    vers = [v for v in decky_versions() if not v["active"] and v.get("valid")]
    if arg:
        want = arg if arg.startswith("v") else "v" + arg
        for v in vers:
            if v["version"] == want:
                return v, ""
        return None, "没有 %s 的可用备份（现有：%s）" % (
            want, "、".join(x["version"] for x in vers) or "无")

    hist = _history_load()
    # 「上一个版本」必须是**更早**的版本。历史里可能记着将来回滚后再往前的版本
    # （比如用户从 pre1 退到 3.3.1，历史里留着 pre1），那种不能当成回滚目标 ——
    # 否则点一次「回滚」反而升级到更未知的版本。
    if not arg:
        for rec in reversed(hist):
            ver = rec.get("version") or ""
            if not ver or ver == cur:
                continue
            if _ver_key(ver) >= _ver_key(cur):
                continue
            for v in vers:
                if v["version"] == ver:
                    return v, ""
    # 没有历史记录：退而求其次，取版本号低于当前的最高一档
    lower = [v for v in vers if _ver_key(v["version"]) < _ver_key(cur)]
    if lower:
        lower.sort(key=lambda x: _ver_key(x["version"]), reverse=True)
        return lower[0], "（没有历史记录，按版本号推断）"
    # 只剩比当前更新的版本 —— 那不叫回滚，别把机器带到更未知的地方
    newer = [v["version"] for v in vers if _ver_key(v["version"]) > _ver_key(cur)]
    if newer:
        return None, ("没有比 %s 更早的可用备份（只有 %s，更新，不建议回滚）。"
                      "如果只是跑不起来，用「修复 Decky」；要装回旧版，"
                      "把旧版 PluginLoader 放进 ~/homebrew/services/ 再试"
                      % (cur, "、".join(newer)))
    return None, "没有可回滚的备份。先用「修复 Decky」；要回滚得先有一个旧版本备份"


def decky_rollback(arg=""):
    """把 loader 换回上一个（或指定）版本，然后重启并等 API 恢复。"""
    before = decky_status()
    cur = loader_version() or "?"
    target, note = _pick_rollback_target(arg)
    if not target:
        return {"ok": False, "error": note, "from": cur, "before": before}

    steps = []
    # 1) 先停服务 —— loader 在跑时它的文件是「正在执行」，直接覆盖会 Text file busy。
    #    真实场景里 Decky 更新本身也是停服务再换。
    was_running = bool(loader_pids())
    if was_running:
        ok, msg = _sudo([SYSTEMCTL, "stop", LOADER_UNIT])
        steps.append({"text": "停 plugin_loader" + ("" if ok else "：%s" % msg), "ok": ok})
        for _ in range(20):
            if not loader_pids():
                break
            time.sleep(0.5)

    # 2) 把「当前这个坏版本」也备份下来，万一回滚选错了还能回来
    bk = decky_backup()
    steps.append({"text": "当前 %s 已存备份：%s" % (cur, bk.get("message") or bk.get("error")),
                  "ok": bool(bk.get("ok"))})

    # 3) 覆盖二进制
    src = Path(target["path"])
    ok_copy = True
    err = ""
    try:
        shutil.copy2(src, LOADER_BIN)
        os.chmod(LOADER_BIN, 0o755)
    except OSError:
        _sudo([CHOWN, "-R", "armada:armada", str(SERVICES)])
        try:
            shutil.copy2(src, LOADER_BIN)
            os.chmod(LOADER_BIN, 0o755)
        except OSError as exc2:
            ok_copy, err = False, str(exc2)
    if not ok_copy:
        steps.append({"text": "覆盖 loader 失败：%s" % err, "ok": False})
        # 换不上就赶紧把原来的拉起来，别让用户连 Decky 都没有
        _sudo([SYSTEMCTL, "start", LOADER_UNIT])
        return {"ok": False, "error": "覆盖 loader 失败：%s" % err,
                "from": cur, "to": target["version"], "steps": steps}

    # 3) 版本号一起改，否则下次判断会错
    try:
        LOADER_VER.write_text(target["version"] + "\n", encoding="utf-8")
    except OSError:
        pass
    steps.append({"text": "%s → %s（%.1f MB）" % (cur, target["version"],
                                                target["size"] / 1048576.0), "ok": True})
    _history_remember(target["version"], "rollback")

    # 4) 起服务 + 等 API
    ok, msg = _sudo([SYSTEMCTL, "start", LOADER_UNIT])
    steps.append({"text": "启动 plugin_loader" + ("" if ok else "：%s" % msg), "ok": ok})

    deadline = time.time() + 35
    api = False
    while time.time() < deadline:
        time.sleep(1.5)
        if _port_open(DECKY_PORT):
            api = True
            break
    after = decky_status()
    steps.append({"text": "1337 API %s" % ("已恢复" if api else "仍未响应"), "ok": api})
    return {"ok": api, "from": cur, "to": target["version"],
            "auto_note": note, "api_alive": api, "steps": steps,
            "after": after,
            "message": ("已回滚到 %s，Decky %s" % (target["version"],
                                                 "已恢复正常" if api else "还在启动，稍等再查"))}


def decky_repair(auto_rollback=True):
    """不需要重装的修复：补齐二进制 / 修属主 / 修权限 / 重启 / 验证。

    只处理「文件还在但跑不起来」这类问题；loader 真丢了且有备份时会自动回滚。
    """
    before = decky_status()
    steps = []

    # 0) 先存一份当前状态（哪怕是坏的），便于之后对比/回退
    try:
        snap = decky_backup()
        if snap.get("created"):
            steps.append({"text": snap.get("message") or "已存当前版本", "ok": True})
    except Exception:  # noqa: BLE001
        pass

    # 1) 二进制在不在
    if not LOADER_BIN.is_file():
        vers = [v for v in decky_versions() if not v["active"] and v.get("valid")]
        if vers:
            src = Path(vers[0]["path"])
            try:
                shutil.copy2(src, LOADER_BIN)
                os.chmod(LOADER_BIN, 0o755)
                steps.append({"text": "loader 缺失，已从 %s 恢复" % src.name, "ok": True})
            except OSError as exc:
                steps.append({"text": "loader 缺失且恢复失败：%s" % exc, "ok": False})
        else:
            steps.append({"text": "loader 本体不存在，也没有任何备份 —— 需要重装 Decky", "ok": False})
            return {"ok": False, "error": "没有可用的 loader 文件", "steps": steps, "before": before}

    # 2) 可执行位
    try:
        mode = LOADER_BIN.stat().st_mode
        if not (mode & 0o111):
            os.chmod(LOADER_BIN, 0o755)
            steps.append({"text": "补上可执行权限", "ok": True})
    except OSError:
        pass

    # 3) 属主/可写
    writable = os.access(LOADER_BIN, os.W_OK)
    if not writable:
        ok, msg = _sudo([CHOWN, "-R", "armada:armada", str(SERVICES)])
        steps.append({"text": "抢回 services 属主" + ("" if ok else "：%s" % msg), "ok": ok})

    # 4) daemon-reload（unit 文件被换过时需要；白名单没放行就跳过，不算失败）
    ok, msg = _sudo([SYSTEMCTL, "daemon-reload"])
    steps.append({"text": "daemon-reload" + ("" if ok else "（跳过：%s）" % msg[:80]), "ok": True})

    # 5) 重启
    ok, msg = _sudo([SYSTEMCTL, "restart", LOADER_UNIT])
    steps.append({"text": "重启 plugin_loader" + ("" if ok else "：%s" % msg), "ok": ok})

    deadline = time.time() + 35
    api = False
    while time.time() < deadline:
        time.sleep(1.5)
        if _port_open(DECKY_PORT):
            api = True
            break
    steps.append({"text": "1337 API %s" % ("已恢复" if api else "仍未响应"), "ok": api})

    if not api and auto_rollback:
        steps.append({"text": "修复无效，尝试回滚到上一个版本", "ok": True})
        rb = decky_rollback("")
        steps.extend(rb.get("steps") or [])
        after = decky_status()
        return {"ok": bool(rb.get("ok")), "repaired": False, "rolled_back": rb.get("ok"),
                "to": rb.get("to"), "steps": steps, "before": before, "after": after,
                "message": rb.get("message") or rb.get("error") or "回滚失败"}

    after = decky_status()
    return {"ok": api, "repaired": api, "rolled_back": False,
            "steps": steps, "before": before, "after": after,
            "message": ("Decky 已修复并恢复正常" if api
                        else "重启后 API 仍未响应，建议回滚或重装")}


def decky_plugin_fix(name="workbuddy"):
    """把某个插件从「消失」状态捞回来：去禁用标记、修属主、兼容 api_version。"""
    d = find_plugin(name)
    if not d:
        return {"ok": False, "error": "没找到插件目录：%s" % name}
    pdir = PLUGINS / d["dir"]
    steps = []

    flag = pdir / ".disabled"
    if flag.exists():
        try:
            flag.unlink()
            steps.append({"text": "移除 .disabled 标记", "ok": True})
        except OSError as exc:
            steps.append({"text": "移除 .disabled 失败：%s" % exc, "ok": False})

    ok, msg = _sudo([CHOWN, "-R", "armada:armada", str(PLUGINS)])
    steps.append({"text": "修插件目录属主" + ("" if ok else "（跳过：%s）" % msg[:60]), "ok": True})

    # loader 是 3.x 而插件写了 api_version > 1，Decky 会直接不加载
    pj = pdir / "plugin.json"
    cur_ver = loader_version()
    try:
        meta = json.loads(pj.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    av = meta.get("api_version")
    if isinstance(av, int) and av > 1 and _ver_key(cur_ver) < (4, 0, 0, 0):
        meta["api_version"] = 1
        try:
            pj.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            steps.append({"text": "api_version %s → 1（loader %s 只认 1）" % (av, cur_ver), "ok": True})
        except OSError as exc:
            steps.append({"text": "改 api_version 失败：%s" % exc, "ok": False})

    rf = refresh_decky(wait=12, delay=1)
    ok2, log2, w2 = wait_loaded(d["dir"], time.time() - 20, timeout=12)
    steps.append({"text": "插件重载%s（%.1fs）" % ("成功" if ok2 else "未见新日志", w2), "ok": ok2})
    return {"ok": bool(ok2) or bool(rf.get("ok")), "plugin": d["dir"],
            "loaded": ok2, "log": log2, "steps": steps,
            "message": ("%s 已重新加载" % d["dir"]) if ok2 else ("%s 仍未加载，建议回滚 Decky" % d["dir"])}


def wait_loaded(name, since_ts, timeout=12):
    """等插件出现「比 since_ts 更新的加载日志」，返回 (ok, 日志文件, 用时)。"""
    t0 = time.time()
    target = find_plugin(name)
    dname = target["dir"] if target else name
    while time.time() - t0 < timeout:
        it = plugin_meta(PLUGINS / dname)
        if it["last_load_ts"] > since_ts:
            return True, it["last_load_log"], round(time.time() - t0, 1)
        time.sleep(0.8)
    return False, "", round(time.time() - t0, 1)


def refresh_decky(wait=0, restart_steam=False, delay=3):
    """刷新 Decky，让新装/更新的插件出现在插件栏。

    顺序：
      1. loader 没跑 → 直接 start（不会杀到调用者）
      2. loader 在跑 → **延迟** restart（否则会把调用它的插件进程一起干掉）
      3. restart_steam=True 且前端仍未注入 → 再重启 gamescope 会话（最重的一招）

    wait>0 时轮询到「loader 在跑 + 1337 API 恢复」为止（Decky 重启一般要 12~20 秒）。
    """
    before = decky_status()
    # 动手之前先给「现在这版」留个退路。Decky 升级后如果插件栏挂了，
    # 有这份快照才能一键退回去。
    snap = {"ok": False}
    if before.get("loader_running"):
        try:
            snap = decky_backup()
        except Exception as exc:  # noqa: BLE001
            snap = {"ok": False, "error": str(exc)}
    started = restarted = False
    restart_at = time.time()
    if not before["loader_running"]:
        ok, msg = _sudo([SYSTEMCTL, "start", LOADER_UNIT])
        started = ok
        note = "已启动 plugin_loader" if ok else "启动失败：%s" % msg
    elif not before["api_alive"]:
        ok, msg = _sudo([SYSTEMCTL, "restart", LOADER_UNIT])
        restarted = ok
        note = "API 无响应 → 已重启 plugin_loader" if ok else "重启失败：%s" % msg
    else:
        # 正常在跑：延迟重启，避免杀掉调用者
        sh = _spawn(["sleep %d" % delay,
                     "sudo -n systemctl restart %s" % LOADER_UNIT], "decky-refresh")
        restarted = bool(sh)
        restart_at = time.time() + delay
        note = "%d 秒后重启 plugin_loader（避免打断当前进程）" % delay

    after = None
    if wait:
        deadline = time.time() + max(wait, 8)
        # 先等延迟重启真的发生
        if restarted and delay:
            time.sleep(min(delay + 1, 5))
        while time.time() < deadline:
            st = decky_status()
            if st["loader_running"] and st["api_alive"]:
                after = st
                break
            time.sleep(1.0)
        if after is None:
            after = decky_status()
            after["timeout"] = True

    if restart_steam:
        sh = _spawn(["sleep %d" % (delay + 2),
                     "systemctl --user restart gamescope-session-plus@steam.service"], "steam-restart")
        note += "；已排队重启 Steam 会话（约 30 秒）" if sh else "；排队重启 Steam 失败"

    return {
        "ok": True,
        "started": started,
        "restarted": restarted,
        "restart_at": restart_at,
        "note": note,
        "before": before,
        "after": after,
        "snapshot": snap,
    }


# ------------------------------------------------------------------ Steam VDF
T_MAP, T_STR, T_INT, T_END, T_INT64 = 0x00, 0x01, 0x02, 0x08, 0x07


def find_shortcuts_vdf():
    best = None
    ud = STEAM / "userdata"
    if not ud.is_dir():
        return None
    for d in ud.iterdir():
        p = d / "config" / "shortcuts.vdf"
        if p.is_file():
            if best is None or p.stat().st_mtime > best.stat().st_mtime:
                best = p
    return best


def _vdf_parse(buf, i=0):
    out = {}
    while i < len(buf):
        t = buf[i]
        if t == T_END:
            return out, i + 1
        i += 1
        j = buf.index(b"\x00", i)
        key = buf[i:j].decode("utf-8", "replace")
        i = j + 1
        if t == T_MAP:
            val, i = _vdf_parse(buf, i)
        elif t == T_STR:
            j = buf.index(b"\x00", i)
            val = buf[i:j].decode("utf-8", "replace")
            i = j + 1
        elif t == T_INT:
            val = struct.unpack("<i", buf[i:i + 4])[0]
            i += 4
        elif t == T_INT64:
            val = struct.unpack("<q", buf[i:i + 8])[0]
            i += 8
        else:
            raise ValueError("未知 VDF 类型 0x%02x" % t)
        out[key] = (t, val)
    return out, i


def _vdf_ser(d):
    out = bytearray()
    for k, (t, v) in d.items():
        out += bytes([t]) + k.encode() + b"\x00"
        if t == T_MAP:
            out += _vdf_ser(v)
        elif t == T_STR:
            out += str(v).encode() + b"\x00"
        elif t == T_INT:
            out += struct.pack("<i", v)
        elif t == T_INT64:
            out += struct.pack("<q", v)
    out += bytes([T_END])
    return bytes(out)


def appid_for(exe, name):
    return (binascii.crc32((exe + name).encode()) & 0xFFFFFFFF) | 0x80000000


def steam_running():
    return _run(["pgrep", "-x", "steam"], timeout=10)[0] == 0


def steam_shortcut(name, exe, start="", launch="", icon=""):
    """新增/更新 Steam 非 Steam 游戏快捷方式（写 shortcuts.vdf，自动备份）。

    注意：Steam 运行中会在退出时重写这个文件，所以调用方需要在 Steam 退出后写，
    或者写完后重启 Steam 会话。
    """
    vdf = find_shortcuts_vdf()
    if vdf is None:
        return {"ok": False, "error": "找不到 shortcuts.vdf（Steam 还没登录过？）"}

    exe = str(Path(exe).expanduser())
    if not start:
        start = str(Path(exe).parent)
    name = (name or Path(exe).stem).strip()[:120]

    raw = vdf.read_bytes()
    root, _ = _vdf_parse(raw)
    shortcuts = root.get("shortcuts", (T_MAP, {}))[1]

    hit = None
    for k, (t, v) in shortcuts.items():
        if t == T_MAP and str(v.get("AppName", (T_STR, ""))[1]).strip('"') == name:
            hit = k
            break

    idx = hit or str(len(shortcuts))
    appid = appid_for(exe, name)
    entry = {
        "appid": (T_INT, appid - 0x100000000),
        "AppName": (T_STR, name),
        "Exe": (T_STR, '"%s"' % exe),
        "StartDir": (T_STR, '"%s"' % start),
        "icon": (T_STR, icon or ""),
        "ShortcutPath": (T_STR, ""),
        "LaunchOptions": (T_STR, launch or ""),
        "IsHidden": (T_INT, 0),
        "AllowDesktopConfig": (T_INT, 1),
        "AllowOverlay": (T_INT, 1),
        "OpenVR": (T_INT, 0),
        "Devkit": (T_INT, 0),
        "DevkitGameID": (T_STR, ""),
        "LastPlayTime": (T_INT, 0),
        "tags": (T_MAP, {}),
    }
    if hit:
        shortcuts[hit] = (T_MAP, entry)
    else:
        shortcuts[idx] = (T_MAP, entry)

    bak = vdf.with_name(vdf.name + ".bak-" + time.strftime("%Y%m%d-%H%M%S"))
    try:
        bak.write_bytes(raw)
    except OSError:
        pass

    vdf.write_bytes(_vdf_ser({"shortcuts": (T_MAP, shortcuts)}))
    return {
        "ok": True,
        "action": "updated" if hit else "added",
        "name": name,
        "exe": exe,
        "start_dir": start,
        "appid": appid - 0x100000000,
        "vdf": str(vdf),
        "backup": str(bak),
        "steam_running": steam_running(),
    }


def steam_restart_session(delay=2):
    """重启 gamescope 会话让 Steam 重新读 vdf（会退出当前游戏模式界面，约 30 秒）。"""
    sh = _spawn(["sleep %d" % delay,
                 "systemctl --user restart gamescope-session-plus@steam.service"], "steam-restart")
    return {"ok": bool(sh), "note": "已排队重启 Steam 会话" if sh else "排队失败"}


# ------------------------------------------------------------------ 压缩包分析
def is_archive(p):
    low = str(p).lower()
    return any(low.endswith(e) for e in ARCHIVE_EXT)


def _zip_names(p):
    try:
        with zipfile.ZipFile(p) as z:
            return [n for n in z.namelist() if not n.endswith("/")]
    except Exception:  # noqa: BLE001
        return []


def _archive_names(p):
    """尽量列出压缩包里的文件（zip 直接读；其他交给 7z/bsdtar 列表）。"""
    low = str(p).lower()
    if low.endswith(".zip"):
        names = _zip_names(p)
        if names:
            return names
    if shutil.which("7z"):
        rc, out = _run(["7z", "l", "-ba", "-slt", str(p)], timeout=180)
        if rc == 0:
            names = []
            for line in out.splitlines():
                if line.startswith("Path = "):
                    v = line[7:].strip()
                    if v and v != str(p):
                        names.append(v)
            if names:
                return names
    if shutil.which("unar"):
        rc, out = _run(["lsar", str(p)], timeout=180)
        if rc == 0:
            return [ln.strip() for ln in out.splitlines() if ln.strip()]
    return []


def analyze_archive(p):
    """分析压缩包结构：顶层项、可执行候选、引擎特征、推荐安装名。

    返回的东西既给安装器用，也能直接给模型看（中文结论）。
    """
    p = Path(p)
    names = _archive_names(p)
    tops, counter = {}, {}
    exes, scripts, elf_like = [], [], []
    engine = []
    for n in names:
        clean = n.replace("\\", "/").lstrip("./")
        if not clean:
            continue
        parts = clean.split("/")
        top = parts[0]
        tops[top] = tops.get(top, 0) + 1
        base = parts[-1]
        low = base.lower()
        ext = os.path.splitext(low)[1]
        depth = len(parts)
        if ext == ".exe":
            exes.append(clean)
        elif ext == ".sh":
            scripts.append(clean)
        elif ext in (".appimage", ".x86_64", ".x64"):
            elf_like.append(clean)
        # 无扩展名的可执行文件（ELF）在压缩包里判断不出来，交给解压后的 find_entry
        # 用魔数识别，避免把 level0 / data 这类数据文件误报成入口。
        counter[low] = counter.get(low, 0) + 1
        if "unityplayer.dll" in low:
            engine.append("Unity")
        elif low.endswith(".pak") and parts[0].lower() in ("engine", "binaries"):
            engine.append("Unreal")

    uniq_engine = []
    for e in engine:
        if e not in uniq_engine:
            uniq_engine.append(e)

    # 入口候选排序：顶层/浅层的 .sh / .exe 优先，其次名字像 game/start 的
    def rank(path):
        parts = path.split("/")
        base = parts[-1].lower()
        score = len(parts) * 10
        if base in ("start.sh", "run.sh", "launch.sh", "game.sh", "play.sh"):
            score -= 8
        if base in ("start.exe", "launcher.exe", "game.exe", "play.exe"):
            score -= 6
        if "setup" in base or "unins" in base or "vcredist" in base or "crashpad" in base:
            score += 40
        if base.endswith(".so") or base.endswith(".dll"):
            score += 50
        return score

    candidates = sorted(set(scripts + exes + elf_like), key=rank)[:12]

    stem = re.sub(r"\.(part\d+)?\.?(zip|7z|rar|tar|gz|xz|zst|tgz)$", "", p.name, flags=re.I)
    if len(tops) == 1:
        inner = next(iter(tops))
        inner_stem = re.sub(r"\.(zip|7z|rar|tar|gz|xz|zst|tgz)$", "", inner, flags=re.I)
        if inner_stem and len(inner_stem) > 2 and inner_stem.lower() != stem.lower():
            stem = inner_stem
    suggest = re.sub(r"[^\w\u4e00-\u9fa5.-]+", "_", stem)[:60] or "game"

    return {
        "ok": bool(names),
        "file": str(p),
        "size": p.stat().st_size if p.is_file() else 0,
        "total_files": len(names),
        "top_level": sorted(tops.items(), key=lambda kv: -kv[1])[:8],
        "single_root": len(tops) == 1,
        "engine": uniq_engine,
        "executables": candidates,
        "has_exe": bool(exes),
        "has_script": bool(scripts),
        "suggest_name": suggest,
        "archives": names[:0],   # 占位，保持结构稳定
    }


def _is_elf(p):
    try:
        with open(p, "rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def find_entry(target):
    """在解压好的目录里找启动入口，返回 {exe, kind, start_dir} 或 None。"""
    target = Path(target)
    cands = []
    for root, dirs, files in os.walk(target):
        depth = len(Path(root).relative_to(target).parts)
        if depth > 3:
            dirs[:] = []
            continue
        for f in files:
            fp = Path(root) / f
            low = f.lower()
            if low.endswith(".exe"):
                cands.append((fp, "exe", depth))
            elif low.endswith(".sh"):
                cands.append((fp, "sh", depth))
            elif low.endswith((".appimage", ".x86_64", ".x64", ".bin")):
                cands.append((fp, "elf", depth))
            elif os.path.splitext(low)[1] == "" and depth <= 2 and _is_elf(fp):
                cands.append((fp, "elf", depth))
            elif os.path.splitext(low)[1] == "" and depth <= 1 and _is_elf(fp):
                cands.append((fp, "elf", depth))

    bad = ("unins", "setup", "vcredist", "crash", "dxsetup", "dotnet", "vc_redist")
    good = ("start", "run", "launch", "play", "game", "main")

    def score(item):
        fp, kind, depth = item
        low = fp.name.lower()
        s = depth * 10 + (0 if kind in ("sh", "elf") else 3)
        if any(b in low for b in bad):
            s += 100
        if any(low.startswith(g) or low == g or low == g + os.path.splitext(low)[1]
               for g in good):
            s -= 12
        if kind == "exe" and fp.parent.name.lower() in ("bin", "binaries", "win64", "win32"):
            s -= 4
        return s

    if not cands:
        return None
    cands.sort(key=score)
    fp, kind, _ = cands[0]
    return {"exe": str(fp), "kind": kind, "start_dir": str(fp.parent), "count": len(cands)}


# ------------------------------------------------------------------ 命令入口
def handle(cmd, arg=""):
    """给 host_exec 用的分发（白名单在 installer.HOST_CMDS 里）。"""
    cmd = (cmd or "").strip()
    if cmd == "decky-status":
        return decky_status()
    if cmd == "decky-refresh":
        force_steam = str(arg).strip() in ("1", "true", "steam", "yes")
        return refresh_decky(wait=3, restart_steam=force_steam)
    if cmd == "decky-find":
        it = find_plugin(arg)
        return {"ok": bool(it), "plugin": it, "query": arg}
    if cmd == "logs":
        return logs(arg)
    if cmd == "power-status":
        return power_status()
    if cmd == "opt-status":
        return opt_status(arg)
    if cmd == "auto-update":
        return auto_update_status()
    if cmd == "system-info":
        return system_info(check=str(arg).strip().lower() in ("check", "1", "yes", "true"))
    if cmd == "decky-guard":
        return guard_status()
    if cmd == "decky-versions":
        return {"ok": True, "current": loader_version(), "versions": decky_versions(),
                "history": _history_load()[-8:]}
    if cmd == "decky-backup":
        return decky_backup()
    if cmd == "decky-rollback":
        return decky_rollback(arg)
    if cmd == "decky-repair":
        return decky_repair(auto_rollback=str(arg).strip() not in ("0", "no", "off"))
    if cmd == "decky-plugin-fix":
        return decky_plugin_fix(arg or "workbuddy")
    if cmd == "steam-shortcut":
        # arg 形如 "名称|exe路径[|启动参数]"
        parts = [x.strip() for x in str(arg).split("|")]
        if len(parts) < 2:
            return {"ok": False, "error": "用法：名称|exe 路径[|启动参数]"}
        return steam_shortcut(parts[0], parts[1],
                              launch=parts[2] if len(parts) > 2 else "")
    if cmd == "steam-restart":
        return steam_restart_session()
    if cmd == "analyze":
        p = Path(arg).expanduser()
        if not p.is_file():
            return {"ok": False, "error": "文件不存在：%s" % p}
        return analyze_archive(p)
    return {"ok": False, "error": "未知指令：%s" % cmd}


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print(json.dumps(decky_status(), ensure_ascii=False, indent=1))
    else:
        print(json.dumps(handle(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else ""),
                         ensure_ascii=False, indent=1))
