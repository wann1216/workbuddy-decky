#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Decky 自动回滚点守护：由 systemd timer 定时跑，与 Decky 本身完全无关。

为什么需要它：
  1. Decky 自己升级时**不一定**留 .bak，等它把插件栏弄挂了再想回滚，已经没有旧版本了；
  2. 靠「插件被加载时顺手存一份」也不行 —— 插件栏挂了插件就不会被加载，正好错过；
  3. 靠用户点按钮更不行 —— 出事的那一刻人往往在掌机上，不在网页前。

所以这里独立跑一个 tick：
  · 只在 **loader 在跑 + 1337 API 有响应** 时才存快照 —— 保证存下来的都是「确实能跑」的版本；
  · 版本号变了就记一条事件，网页端能看到「什么时候换的版本、之前是哪个」；
  · 只留 1 份回滚点（2026-12-01 从 8 份收紧：一个 loader 33MB，8 份就是 264MB）。

退出码永远是 0，异常只写日志 —— 这个进程绝不能因为自己出错影响别的服务。
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
SERVICES = HOME / "homebrew" / "services"
LOADER = SERVICES / "PluginLoader"
VER_FILE = SERVICES / ".loader.version"
STATE = HOME / ".local" / "share" / "workbuddy-decky"
HIST = STATE / "decky-history.json"
LOCK = STATE / "decky-tick.lock"
LOG = STATE / "decky-guard.log"

LOADER_UNIT = "plugin_loader"
SYSTEMCTL = "/usr/bin/systemctl"
CHOWN = "/usr/bin/chown"

PORT = 1337
KEEP = 1            # 只留 1 份回滚点（原来是 8 份，一个 33MB 就是 264MB）
MIN_BYTES = 1024 * 1024


# ------------------------------------------------------------------ 工具
def log(msg):
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        line = "%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line)
        # 日志别无限涨
        if LOG.stat().st_size > 512 * 1024:
            tail = LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-800:]
            LOG.write_text("\n".join(tail) + "\n", encoding="utf-8")
    except OSError:
        pass


def port_open(port, timeout=0.5):
    s = socket.socket()
    s.settimeout(timeout)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def loader_pids():
    try:
        r = subprocess.run(["pgrep", "-f", "services/PluginLoader"],
                           capture_output=True, timeout=10)
        return [int(x) for x in r.stdout.split() if x.isdigit()]
    except (OSError, subprocess.TimeoutExpired):
        return []


def cur_version():
    try:
        v = VER_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    if v and not v.startswith("v"):
        v = "v" + v
    return v


def sudo(args, timeout=40):
    try:
        r = subprocess.run(["sudo", "-n"] + list(args), capture_output=True, timeout=timeout)
        return r.returncode == 0, (r.stdout + r.stderr).decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)


def valid(p):
    """只认 ELF 且 >=1MB —— 残包/截断文件不能当退路。"""
    try:
        if not p.is_file() or p.stat().st_size < MIN_BYTES:
            return False
        with open(p, "rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def ver_key(v):
    nums = [int(x) for x in re.findall(r"\d+", str(v or ""))][:4]
    while len(nums) < 4:
        nums.append(0)
    return tuple(nums)


def read_hist():
    try:
        d = json.loads(HIST.read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def write_hist(h):
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        HIST.write_text(json.dumps(h[-60:], ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError as exc:
        log("history write failed: %s" % exc)


# ------------------------------------------------------------------ 主体
def _cands():
    """所有有效备份：[(版本号元组, mtime, 路径, 版本串)]；顺手清掉残包。"""
    out = []
    for f in SERVICES.glob("PluginLoader.*.bak"):
        m = re.match(r"^PluginLoader\.(v?[0-9][0-9A-Za-z.\-]*)\.bak$", f.name)
        if not m:
            continue
        if not valid(f):
            # 残包/截断文件留着只会害人（回滚过去等于把机器弄死），直接清
            try:
                f.unlink()
                log("removed invalid backup %s" % f.name)
            except OSError:
                pass
            continue
        v = m.group(1) if m.group(1).startswith("v") else "v" + m.group(1)
        try:
            out.append((ver_key(v), f.stat().st_mtime, f, v))
        except OSError:
            continue
    return out


def take_snapshot(ver):
    """存回滚点 —— 只在「一份更老的有效备份都没有」时才存当前版本。

    2026-12-01 收紧。原来每 10 分钟就核一次、每个版本存一份完整镜像（33MB），
    上限 8 份 = 264MB。但真正能回滚的只有**比当前更老**的版本：
      · 已经有更老的有效备份 → 不用再存，那份就是退路；
      · 一份更老的都没有 → 存当前版本这一份（现在是自拷贝，
        等下次升级它就成了那一份更老的）。
    """
    if not ver:
        return "skip"
    vk = ver_key(ver)
    if [x for x in _cands() if x[0] < vk]:
        return "have-older"
    dst = SERVICES / ("PluginLoader.%s.bak" % ver)
    try:
        if dst.is_file() and dst.stat().st_size == LOADER.stat().st_size and valid(dst):
            return "exists"
    except OSError:
        pass
    tmp = SERVICES / (".PluginLoader.%s.tmp" % ver)
    try:
        shutil.copy2(LOADER, tmp)
        os.chmod(tmp, 0o755)
        os.replace(tmp, dst)          # 原子替换，不会留下半截文件
        return "created"
    except OSError as exc:
        log("snapshot %s failed: %s" % (ver, exc))
        try:
            tmp.unlink()
        except OSError:
            pass
        return "failed"


def prune(keep_ver):
    """只留 1 份：优先「比当前更老的最新一份」，否则当前版本自己那份。

    比当前更新的（预发布版之类）一律删 —— 回滚判据是 ver_key < cur，
    它们永远不会被选中，留着纯占地方。
    """
    cands = _cands()
    if not cands:
        return
    vk = ver_key(keep_ver)
    older = [x for x in cands if x[0] < vk]
    if older:
        older.sort(key=lambda x: (x[0], x[1]), reverse=True)
        keep = {x[2] for x in older[:KEEP]}
    else:
        same = [x for x in cands if x[0] == vk]
        keep = {x[2] for x in same[:KEEP]}
    for _k, _mt, f, _v in cands:
        if f in keep:
            continue
        try:
            f.unlink()
            log("pruned backup %s" % f.name)
        except OSError:
            pass


def self_heal(ver, running, api):
    """三步救：起服务 → 等 API → 还不行就回滚到上一个可用版本。

    全程只动 loader 服务与 services/ 里的文件，不碰插件目录、不碰 settings。
    失败就记日志退出，下一轮 tick（10 分钟后）再试，绝不在这里死循环。
    """
    if not running:
        ok, msg = sudo([SYSTEMCTL, "start", LOADER_UNIT])
        log("heal: start plugin_loader -> ok=%s %s" % (ok, msg[:120]))
        if not ok:
            # unit 文件坏了 / 状态卡死，清一下再试
            sudo([SYSTEMCTL, "reset-failed", LOADER_UNIT])
            sudo([SYSTEMCTL, "daemon-reload"])
            ok, msg = sudo([SYSTEMCTL, "start", LOADER_UNIT])
            log("heal: retry start -> ok=%s %s" % (ok, msg[:120]))
    else:
        ok, msg = sudo([SYSTEMCTL, "restart", LOADER_UNIT])
        log("heal: restart plugin_loader -> ok=%s %s" % (ok, msg[:120]))

    # 等 API（Decky 冷启动实测 10~20 秒）
    for _ in range(20):
        time.sleep(1.5)
        if port_open(PORT):
            log("heal: api recovered on %s" % ver)
            return True

    log("heal: api still down after restart, trying rollback")
    return auto_rollback(ver)


def auto_rollback(cur):
    """回滚到比当前更早的、有效的备份版本。"""
    cands = []
    for f in SERVICES.glob("PluginLoader.*.bak"):
        m = re.match(r"^PluginLoader\.(v?[0-9][0-9A-Za-z.\-]*)\.bak$", f.name)
        if not m:
            continue
        v = m.group(1) if m.group(1).startswith("v") else "v" + m.group(1)
        if v == cur or not valid(f):
            continue
        if ver_key(v) >= ver_key(cur):
            continue
        cands.append((ver_key(v), f, v))
    if not cands:
        log("rollback: no earlier valid backup for %s" % cur)
        return False
    # 优先级：历史里「验证过健康」且更早的最新一个 > 不带 -pre/-rc 的正式版 > 其它
    # 这样出事时退的是「确实跑起来过」的版本，而不是随手一个更新的预发布版。
    hist = read_hist()
    ok_vers = []
    for h in hist:
        v = h.get("version") or ""
        if h.get("verified") and v and v != cur and ver_key(v) < ver_key(cur):
            if any(c[2] == v for c in cands) and v not in ok_vers:
                ok_vers.append(v)

    def is_pre(v):
        return bool(re.search(r"-(pre|rc|beta|alpha)", v, re.I))

    def rank(c):
        v = c[2]
        return (
            0 if v in ok_vers else 1,          # 验证过的优先
            0 if not is_pre(v) else 1,         # 正式版优先
            -c[0][0], -c[0][1], -c[0][2],      # 版本号从高到低
        )

    cands.sort(key=rank)
    _k, src, ver = cands[0]
    log("rollback: picked %s from %s" % (ver, [c[2] for c in cands[:3]]))

    sudo([SYSTEMCTL, "stop", LOADER_UNIT])
    for _ in range(20):
        if not loader_pids():
            break
        time.sleep(0.5)
    try:
        tmp = SERVICES / ".PluginLoader.rollback.tmp"
        shutil.copy2(src, tmp)
        os.chmod(tmp, 0o755)
        os.replace(tmp, LOADER)          # 原子替换
        VER_FILE.write_text(ver + "\n", encoding="utf-8")
    except OSError as exc:
        log("rollback: copy failed %s" % exc)
        sudo([SYSTEMCTL, "start", LOADER_UNIT])
        return False

    ok, msg = sudo([SYSTEMCTL, "start", LOADER_UNIT])
    log("rollback: %s -> %s start ok=%s %s" % (cur, ver, ok, msg[:100]))
    for _ in range(20):
        time.sleep(1.5)
        if port_open(PORT):
            h = read_hist()
            h.append({"version": ver, "t": int(time.time()),
                      "note": "auto-rollback", "prev": cur,
                      "from": cur, "verified": True})
            write_hist(h)
            log("rollback: recovered at %s" % ver)
            return True
    log("rollback: still down at %s" % ver)
    return False


def tick(mode="all"):
    """mode:
      all      —— 巡检 + 建备份点（默认，兼容旧调用）
      health   —— 只做健康巡检与自愈，**不碰备份点**（几毫秒，可高频跑）
      snapshot —— 只做备份点与清理，巡检也做但仅用于判断"这版能不能当退路"
    分开的原因：建备份点要拷 33MB（重），健康巡检只是 pgrep + 连一下端口（轻）。
    把两者绑在一个低频 timer 上，等于「插件栏坏了」要等一周才被发现。
    """
    STATE.mkdir(parents=True, exist_ok=True)

    # 单实例：上一次还没跑完就跳过，避免并发写同一个 .bak
    try:
        fd = os.open(str(LOCK), os.O_CREAT | os.O_RDWR, 0o644)
        import fcntl
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0
    except OSError:
        fd = None

    try:
        ver = cur_version()
        if not ver or not LOADER.is_file():
            log("skip: version=%r loader_exists=%s" % (ver, LOADER.is_file()))
            return 0

        pids = loader_pids()
        api = port_open(PORT)
        healthy = bool(pids) and api

        hist = read_hist()
        last = hist[-1] if hist else {}
        changed = (last.get("version") != ver)

        if changed:
            hist.append({
                "version": ver,
                "t": int(time.time()),
                "note": "version-change" if last else "first-seen",
                "prev": last.get("version") or "",
                "healthy": healthy,
            })
            write_hist(hist)
            log("version %s -> %s (healthy=%s)" % (last.get("version") or "-", ver, healthy))

        if not healthy:
            # 不健康时**不**存快照：坏版本存进去等于把退路变成陷阱。
            # 但要自动救 —— 用户可能在掌机上，根本没机会打开网页。
            log("unhealthy: pids=%d api=%s => try self-heal" % (len(pids), api))
            self_heal(ver, bool(pids), api)
            return 0

        if mode == "health":
            # 巡检模式到此为止：确认健康就够了，不做任何磁盘拷贝。
            # 留一行日志，运维时能确认这条分支真的走到了（否则分不清
            # 是"没备份"还是"备份逻辑被跳过"）。
            log("health ok (%s, api=%s, 未动备份)" % (ver, api))
            return 0

        r = take_snapshot(ver)
        if r == "created":
            log("snapshot created: %s" % ver)
        elif r == "have-older":
            log("snapshot skipped: %s 已有更老的可用回滚点" % ver)
        prune(ver)

        # 把「这个版本验证过能用」写进历史，网页端据此判断备份可信
        hist = read_hist()
        if hist and hist[-1].get("version") == ver and not hist[-1].get("verified"):
            hist[-1]["verified"] = True
            write_hist(hist)
        return 0
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def _parse_mode(argv):
    """支持 --mode=health / --mode=snapshot / --mode=all，也接受裸参数。"""
    want = "all"
    for a in argv[1:]:
        v = a.split("=", 1)[1] if a.startswith("--mode=") else a.lstrip("-")
        v = (v or "").strip().lower()
        if v in ("all", "health", "snapshot"):
            want = v
    return want


if __name__ == "__main__":
    _mode = _parse_mode(sys.argv)
    try:
        sys.exit(tick(_mode))
    except Exception as exc:  # noqa: BLE001
        log("tick crashed: %r" % (exc,))
        sys.exit(0)
