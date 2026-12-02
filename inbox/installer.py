#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""workbuddy-decky 安装执行层

手机扫码发来的文件（Decky 插件 zip / deb / 游戏压缩包）自动识别并安装，
装之前把旧版整目录备份，出问题可一键回滚。

调用方：inbox_handler.py（每个 HTTP 请求一次进程）
状态：~/.local/share/workbuddy-decky/
    jobs/<jobid>.json     每个任务的步骤与结果
    backups/<name>-<ts>.tar.gz  旧版备份（归档，不存完整镜像）
    tmp/                  解压暂存

设计约定：
- 只做「能确定目标位置」的三类：Decky 插件、deb 包、游戏压缩包
- 任何一步失败都自动回滚，并把原因写进 job
- 不改系统只读区；deb 需要 usroverlay，失败会明确告知而不是静默降级
"""
import json
import os
import re
import shutil
import subprocess
import tarfile
import time
import zipfile
from pathlib import Path

HOME = Path.home()
STATE = HOME / ".local" / "share" / "workbuddy-decky"
JOBS = STATE / "jobs"
BACKUPS = STATE / "backups"
TMP = STATE / "tmp"
PLUGINS = HOME / "homebrew" / "plugins"
GAMES = HOME / "Games"

ARCHIVE_EXT = {".zip", ".7z", ".rar", ".tar", ".gz", ".xz", ".zst", ".tgz"}

try:                      # 设备工具层：Decky 刷新 / vdf / 压缩包结构分析
    import decky_tools as _dt
except Exception:         # noqa: BLE001
    _dt = None


def _now():
    return time.strftime("%Y%m%d-%H%M%S")


def _run(cmd, timeout=1800):
    """跑命令，返回 (rc, 合并输出尾部)。不抛异常。"""
    try:
        p = subprocess.run(cmd, shell=isinstance(cmd, str), stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=timeout)
        out = p.stdout.decode("utf-8", "replace")
        return p.returncode, out[-4000:]
    except subprocess.TimeoutExpired:
        return 124, "超时（%ss）" % timeout
    except Exception as exc:  # noqa: BLE001
        return 127, "%s: %s" % (type(exc).__name__, exc)


def _journal(job):
    JOBS.mkdir(parents=True, exist_ok=True)
    job["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    (JOBS / (job["id"] + ".json")).write_text(
        json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")


def _new_job(kind, src, name):
    job = {"id": "%s-%s" % (_now(), kind), "kind": kind, "source": str(src),
           "name": name, "status": "running", "steps": [], "backup": "",
           "rollback": False, "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    _journal(job)
    return job


def _step(job, text, ok=True):
    job["steps"].append({"t": time.strftime("%H:%M:%S"), "text": text, "ok": ok})
    _journal(job)


# ------------------------------------------------------------------ 识别
def classify(path):
    """返回 (kind, 说明)。kind: decky / deb / game / unknown"""
    p = Path(path)
    low = p.name.lower()

    if low.endswith(".deb"):
        return "deb", "Linux 安装包"

    # 分卷压缩包：xxx.zip.001 / xxx.7z.002（7z 会自动串起后续卷）
    if re.search(r"\.(zip|7z|rar)\.\d{3}$", low):
        return "game", "分卷压缩包（第 %s 卷）" % low.rsplit(".", 1)[-1]
    # 流式上传还没传完的临时文件
    if low.endswith(".part"):
        return "partial", "上传中（.part 未收完）"

    if low.endswith(".zip"):
        try:
            with zipfile.ZipFile(p) as z:
                names = z.namelist()
            # Decky 插件：zip 里带 plugin.json（可能在根或一层子目录）
            for n in names:
                if n.endswith("plugin.json") and n.count("/") <= 1:
                    return "decky", "Decky 插件（plugin.json）"
            return "game", "压缩包（按游戏包处理）"
        except Exception:  # noqa: BLE001
            return "unknown", "zip 无法读取"

    if p.suffix.lower() in ARCHIVE_EXT:
        return "game", "压缩包（按游戏包处理）"

    return "unknown", "无法识别的文件类型"


# ------------------------------------------------------------------ 备份 / 回滚
# 打包备份时跳过的东西：缓存 / 版本库 / 日志，存了也还原不回来，纯占地方
_SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".mypy_cache", ".pytest_cache"}
_SKIP_SUFFIX = (".pyc", ".pyo", ".log", ".tmp", ".swp")


def backup_dir(src_dir, tag):
    """把目录压成 tar.gz 存进备份区，返回备份路径；不存在返回空串。

    2026-12-01 改：原来是 shutil.move 整个目录，等于留一份完整镜像。
    FrameWing 的 bin/ 里一个自编译 gamescope 就 38MB，光这一份备份就占 39MB。
    现在打成 tar.gz —— 内容一个不少、回滚照样能整个还原，体积只有一半左右，
    并且跳过 __pycache__/.git/node_modules 这类存了也没用的东西。
    """
    src = Path(src_dir)
    if not src.exists():
        return ""
    BACKUPS.mkdir(parents=True, exist_ok=True)
    dst = BACKUPS / ("%s-%s.tar.gz" % (tag, _now()))

    def _skip(ti):
        base = os.path.basename(ti.name.rstrip("/"))
        if base in _SKIP_DIRS or ti.name.endswith(_SKIP_SUFFIX):
            return None
        return ti

    tmp = dst.parent / (dst.name + ".part")
    try:
        with tarfile.open(tmp, "w:gz", compresslevel=6) as tf:
            tf.add(str(src), arcname=src.name, filter=_skip)
        os.replace(tmp, dst)
        shutil.rmtree(src, ignore_errors=True)
        return str(dst)
    except Exception:  # noqa: BLE001
        # 压缩失败就退回「整个目录搬走」：宁可占地方，也不能没备份
        try:
            tmp.unlink()
        except OSError:
            pass
        dst2 = BACKUPS / ("%s-%s" % (tag, _now()))
        shutil.move(str(src), str(dst2))
        return str(dst2)


def _record(job, backup, target):
    job["backup"] = backup
    job["target"] = target
    _journal(job)


def rollback(job_id):
    """按 job 记录回滚：删掉新版，把备份放回去。"""
    f = JOBS / (job_id + ".json")
    if not f.is_file():
        return {"ok": False, "error": "找不到任务 %s" % job_id}
    job = json.loads(f.read_text(encoding="utf-8"))
    target = job.get("target")
    backup = job.get("backup")

    if not target:
        return {"ok": False, "error": "该任务没有记录安装目标，无法回滚"}

    # 删掉本次装上去的东西
    if os.path.isdir(target):
        shutil.rmtree(target, ignore_errors=True)
    elif os.path.isfile(target):
        try:
            os.remove(target)
        except OSError:
            pass

    # 备份放回（tar.gz 先解开再放回；老格式是整目录直接搬）
    if backup and os.path.exists(backup):
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        if backup.endswith(".tar.gz") and os.path.isfile(backup):
            _rst = TMP / ("restore-" + str(job.get("id")))
            shutil.rmtree(_rst, ignore_errors=True)
            _rst.mkdir(parents=True, exist_ok=True)
            with tarfile.open(backup, "r:gz") as tf:
                tf.extractall(_rst)
            _kids = list(_rst.iterdir())
            _src = _kids[0] if len(_kids) == 1 and _kids[0].is_dir() else _rst
            shutil.move(str(_src), target)
            shutil.rmtree(_rst, ignore_errors=True)
        else:
            shutil.move(backup, target)
        msg = "已恢复备份 → %s" % target
    else:
        msg = "已删除新版（原本没有旧版，无需恢复）"

    job["rollback"] = True
    job["status"] = "rolled-back"
    _step(job, "回滚：" + msg)
    return {"ok": True, "message": msg, "job": job}


# ------------------------------------------------------------------ 安装器
def install_decky(job, archive):
    """Decky 插件：解到临时区，找 plugin.json，替换 ~/homebrew/plugins/<name>"""
    TMP.mkdir(parents=True, exist_ok=True)
    work = TMP / ("decky-" + job["id"])
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    with zipfile.ZipFile(archive) as z:
        z.extractall(work)
    _step(job, "解压完成")

    # 找 plugin.json
    found = None
    for root, _dirs, files in os.walk(work):
        if "plugin.json" in files:
            found = Path(root)
            break
    if not found:
        raise RuntimeError("zip 里没有 plugin.json，不是 Decky 插件")

    meta = json.loads((found / "plugin.json").read_text(encoding="utf-8"))
    raw_name = meta.get("name") or found.name
    # 显示名允许空格/中文；目录名按 Decky 约定清洗，不要把用户拒之门外
    name = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(raw_name)).strip("-._")
    if not name:
        name = "plugin-" + job["id"]
    name = name[:64]
    if name != str(raw_name):
        _step(job, "目录名清洗：%r → %s" % (raw_name, name))

    target = PLUGINS / name
    _ensure_plugins_owned()          # Decky 重启后属主可能变回 root，先抢回来
    PLUGINS.mkdir(parents=True, exist_ok=True)

    # 装/更新插件会影响 Decky 的加载，动手前先把当前 loader 存成回滚点。
    # 这一步不需要用户记得点按钮 —— 只要走安装流程就自动有退路。
    if _dt is not None:
        try:
            snap = _dt.decky_backup()
            if snap.get("created"):
                _step(job, "Decky 回滚点：%s" % (snap.get("message") or "已保存"))
            job["decky_snapshot"] = snap
        except Exception as exc:  # noqa: BLE001
            _step(job, "回滚点保存失败（不影响安装）：%s" % exc, ok=False)

    backup = ""
    if target.exists():
        backup = backup_dir(target, name)
        _step(job, "旧版已备份 → %s" % backup)
    _record(job, backup, str(target))

    shutil.move(str(found), str(target))
    _step(job, "已安装 %s v%s" % (name, meta.get("version", "?")))

    # 校验：plugin.json 还在
    if not (target / "plugin.json").is_file():
        raise RuntimeError("安装后校验失败：plugin.json 不见了")

    # 让 Decky 立刻认出来：
    # 1) 先等 loader 自己 inotify 发现（多数情况 1~3 秒就好了，不用重启打断别人）
    # 2) 等不到就重启 plugin_loader，重启后再确认一遍插件确实被加载
    refresh = {}
    if _dt is not None:
        since = time.time() - 2
        loaded, logname, waited = _dt.wait_loaded(name, since, timeout=6)
        if loaded:
            refresh = {"ok": True, "how": "inotify", "loaded": True,
                       "log": logname, "waited": waited}
            _step(job, "Decky 已自动加载（%.1fs）" % waited)
        else:
            _step(job, "Decky 未自动加载，重启 plugin_loader")
            refresh = _dt.refresh_decky(wait=24, delay=1)
            ok2, log2, w2 = _dt.wait_loaded(name, refresh.get("restart_at", time.time()) - 1,
                                            timeout=12)
            refresh["loaded"] = ok2
            refresh["log"] = log2
            _step(job, "重启后%s（%.1fs）" % ("已加载" if ok2 else "仍未加载", w2),
                  ok=ok2)
            if not ok2:
                # 最后一招：连 Steam 会话一起重启，让前端重新注入 Decky
                _dt.steam_restart_session(delay=2)
                _step(job, "已排队重启 Steam 会话（插件栏需要前端重新注入）", ok=False)
        job["decky"] = refresh

    return "插件 %s 安装完成（v%s）" % (name, meta.get("version", "?"))


def _ar_members(path):
    """解析 ar 归档（deb 就是 ar），返回 [(name, bytes)]。不依赖 ar 命令。"""
    data = open(path, "rb").read()
    if not data.startswith(b"!<arch>\n"):
        raise RuntimeError("不是 ar/deb 格式")
    i = 8
    out = []
    while i + 60 <= len(data):
        hdr = data[i:i + 60]
        name = hdr[0:16].decode("ascii", "replace").strip().rstrip("/")
        try:
            size = int(hdr[48:58].decode("ascii").strip())
        except ValueError:
            break
        body = data[i + 60:i + 60 + size]
        if name and not name.startswith("//"):
            out.append((name, body))
        i += 60 + size + (size & 1)
    return out


def install_deb_user(job, deb, pkg="", version="?"):
    """无 dpkg 的系统（Fedora/bootc）走用户级安装：解到 ~/.local/opt，bin 软链到 ~/.local/bin"""
    import gzip
    import lzma

    members = _ar_members(deb)
    names = [n for n, _ in members]
    meta = next((b for n, b in members if n.startswith("control.tar")), None)
    data = next((b for n, b in members if n.startswith("data.tar")), None)
    if data is None:
        raise RuntimeError("deb 里没有 data.tar（成员：%s）" % ", ".join(names))

    # control 里取包名与版本
    if meta is not None:
        inner = meta
        ctl_name = next((n for n in names if n.startswith("control.tar")), "")
        try:
            if ctl_name.endswith(".xz"):
                inner = lzma.decompress(meta)
            elif ctl_name.endswith(".gz"):
                inner = gzip.decompress(meta)
            else:
                inner = None
            if inner:
                import tarfile
                import io as _io
                with tarfile.open(fileobj=_io.BytesIO(inner)) as tf:
                    for m in tf.getmembers():
                        if m.name.endswith("control"):
                            txt = tf.extractfile(m).read().decode("utf-8", "replace")
                            for line in txt.splitlines():
                                if line.startswith("Package:") and not pkg:
                                    pkg = line.split(":", 1)[1].strip()
                                elif line.startswith("Version:") and version == "?":
                                    version = line.split(":", 1)[1].strip()
                            break
        except Exception:  # noqa: BLE001
            pass

    pkg = re.sub(r"[^A-Za-z0-9_.+-]", "", pkg or "") or ("deb-" + _now())
    _step(job, "无 dpkg → 用户级安装：%s %s" % (pkg, version))

    work = TMP / ("deb-" + job["id"])
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    data_name = next(n for n in names if n.startswith("data.tar"))
    blob = data
    if data_name.endswith(".xz"):
        import tarfile, io as _io
        with tarfile.open(fileobj=_io.BytesIO(lzma.decompress(blob))) as tf:
            tf.extractall(str(work))
    elif data_name.endswith(".gz"):
        import tarfile, io as _io
        with tarfile.open(fileobj=_io.BytesIO(gzip.decompress(blob))) as tf:
            tf.extractall(str(work))
    elif data_name.endswith(".zst"):
        zp = work.parent / (job["id"] + ".tar.zst")
        zp.write_bytes(blob)
        rc, out = _run(["zstd", "-d", "-f", str(zp)], timeout=600)
        if rc != 0:
            raise RuntimeError("zstd 解压失败：%s" % out[-300:])
        rc, out = _run(["tar", "-xf", str(zp.with_suffix("")), "-C", str(work)], timeout=1200)
        if rc != 0:
            raise RuntimeError("tar 解压失败：%s" % out[-300:])
    else:
        raise RuntimeError("不支持的 data.tar 压缩：%s" % data_name)

    target = HOME / ".local" / "opt" / pkg
    backup = ""
    if target.exists():
        backup = backup_dir(target, pkg)
        _step(job, "旧版已备份 → %s" % backup)
    _record(job, backup, str(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(work), str(target))

    # bin 软链
    linked = 0
    bindir = HOME / ".local" / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    for sub in ("usr/bin", "bin", "usr/sbin"):
        d = target / sub
        if not d.is_dir():
            continue
        for f in d.iterdir():
            if not f.is_file():
                continue
            link = bindir / f.name
            try:
                if link.is_symlink() or link.exists():
                    link.unlink()
                link.symlink_to(f)
                linked += 1
            except OSError:
                pass
    if linked:
        _step(job, "已在 ~/.local/bin 建 %d 个软链" % linked)

    return "deb（用户级）已装到 %s%s" % (target, "，%d 个命令已链接" % linked if linked else "")


def install_deb(job, deb):
    """deb：bootc 只读根 → 先 usroverlay，失败则明确报错。"""
    if not shutil.which("dpkg-deb"):
        return install_deb_user(job, deb)
    rc, out = _run(["dpkg-deb", "-f", str(deb), "Package"])
    if rc != 0:
        raise RuntimeError("不是有效 deb：%s" % out.strip()[:200])
    pkg = out.strip().splitlines()[0]

    rc, ver = _run(["dpkg-deb", "-f", str(deb), "Version"])
    version = ver.strip().splitlines()[0] if rc == 0 else "?"

    # 只读根检查
    rc, ro = _run(["findmnt", "-no", "OPTIONS", "/usr"])
    readonly = "ro" in (ro or "").split(",")

    if readonly:
        rc, out = _run(["sudo", "-n", "bootc", "usroverlay"], timeout=120)
        _step(job, "只读根 → bootc usroverlay rc=%d" % rc,
              ok=(rc == 0))
        if rc != 0:
            raise RuntimeError(
                "根文件系统只读且无法临时解锁（%s）。请在桌面终端执行 "
                "`sudo bootc usroverlay` 后重试，或改用 transient 安装。"
                % out.strip()[:160])

    # 记录旧版本（用于回滚提示）
    rc, oldv = _run(["dpkg-query", "-W", "-f=${Version}", pkg])
    if rc == 0 and oldv.strip():
        _step(job, "已装旧版本：%s" % oldv.strip())
        old_file = BACKUPS / ("%s-%s.deb" % (pkg, oldv.strip()))
        BACKUPS.mkdir(parents=True, exist_ok=True)
        _run("dpkg-repack %s >/dev/null 2>&1 && mv %s*.deb %s 2>/dev/null"
             % (pkg, pkg, str(BACKUPS)), timeout=300)
        _step(job, "旧版本已尝试归档到 %s" % BACKUPS, ok=old_file.exists())

    _record(job, "", pkg)

    rc, out = _run(["sudo", "-n", "dpkg", "-i", str(deb)], timeout=900)
    if rc != 0:
        raise RuntimeError("dpkg 安装失败：%s" % out.strip()[-600:])
    _step(job, "dpkg -i 完成")
    return "deb 安装完成：%s %s" % (pkg, version)


PENDING_SHORTCUTS = STATE / "pending-shortcuts.json"


def _load_pending():
    try:
        return json.loads(PENDING_SHORTCUTS.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []


def _save_pending(items):
    STATE.mkdir(parents=True, exist_ok=True)
    PENDING_SHORTCUTS.write_text(json.dumps(items, ensure_ascii=False, indent=1),
                                 encoding="utf-8")


def _queue_pending(name, exe, start):
    items = _load_pending()
    items = [i for i in items if i.get("name") != name]
    items.append({"name": name, "exe": exe, "start": start})
    _save_pending(items)


def apply_pending_shortcuts():
    """Steam 退出后补写排队的快捷方式（steam-restart / 面板手动调用时用）。"""
    if _dt is None:
        return {"ok": False, "error": "decky_tools 未加载"}
    items = _load_pending()
    if not items:
        return {"ok": True, "applied": 0, "message": "没有待写入的快捷方式"}
    if _dt.steam_running():
        return {"ok": False, "error": "Steam 还在运行，先退出再补写"}
    done = []
    for it in items:
        try:
            r = _dt.steam_shortcut(it["name"], it["exe"], it.get("start") or "")
            if r.get("ok"):
                done.append(it["name"])
        except Exception:  # noqa: BLE001
            continue
    _save_pending([i for i in items if i["name"] not in done])
    return {"ok": True, "applied": len(done), "names": done}


def _steam_shortcut_with_restart(job, name, entry):
    """写 Steam 快捷方式；Steam 在跑就先优雅退出，写完再拉起会话。

    为什么必须退出：Steam 运行期间会在退出时用内存里的列表重写 shortcuts.vdf，
    不停 Steam 直接改，改动会在它下次退出时被覆盖，等于白写。
    """
    if _dt is None:
        raise RuntimeError("decky_tools 未加载，无法写 Steam 快捷方式")
    exe, start = entry["exe"], entry["start_dir"]
    if entry["kind"] in ("sh", "elf"):
        try:
            os.chmod(exe, os.stat(exe).st_mode | 0o111)
        except OSError:
            pass

    allow = os.environ.get("WB_NO_STEAM_RESTART") != "1"
    was = _dt.steam_running()

    if was and allow:
        _step(job, "Steam 在运行：先优雅退出（否则 vdf 会被回写覆盖）")
        _run(["steam", "-shutdown"], timeout=60)
        for _ in range(60):
            if not _dt.steam_running():
                break
            time.sleep(0.5)

    res = _dt.steam_shortcut(name, exe, start)
    job["shortcut"] = res
    if not res.get("ok"):
        _step(job, "写快捷方式失败：%s" % res.get("error"), ok=False)
        return res

    _step(job, "Steam 快捷方式已%s：%s（appid=%s）" % (
        "更新" if res.get("action") == "updated" else "新增", name, res.get("appid")))

    if _dt.steam_running():
        # 没退出（或用户关了自动重启）：排队，等 Steam 下次退出后补写
        _queue_pending(name, exe, start)
        _step(job, "Steam 仍在运行 → 已排队，重启 Steam 后自动补写", ok=False)
    elif was and allow:
        _dt.steam_restart_session(delay=2)
        _step(job, "已排队重启 Steam 会话（约 30 秒后回到游戏模式并载入新条目）")
    return res


def install_game(job, archive, name_hint=""):
    """游戏压缩包：分析结构 → 解压到合适位置 → 找启动入口 → 写 Steam 快捷方式。"""
    TMP.mkdir(parents=True, exist_ok=True)

    info = {}
    if _dt is not None:
        try:
            info = _dt.analyze_archive(archive)
        except Exception as exc:  # noqa: BLE001
            _step(job, "结构分析失败（按普通压缩包继续）：%s" % exc, ok=False)

    if info.get("ok"):
        tops = "、".join("%s×%d" % (k, v) for k, v in info["top_level"][:4])
        line = "结构：%d 个文件｜顶层：%s" % (info["total_files"], tops)
        if info.get("engine"):
            line += "｜引擎：%s" % "/".join(info["engine"])
        _step(job, line)
        if info.get("executables"):
            _step(job, "可执行候选：%s" % "、".join(info["executables"][:5]))
        job["analyze"] = {k: info[k] for k in
                          ("total_files", "top_level", "engine", "executables",
                           "single_root", "suggest_name") if k in info}

    stem = (name_hint or (info.get("suggest_name") if info.get("ok") else "")
            or re.sub(r"\.(part\d+)?\.?(zip|7z|rar|tar|gz|xz|zst|tgz)$", "",
                      Path(archive).name, flags=re.I))
    stem = re.sub(r"[^\w\u4e00-\u9fa5.-]+", "_", stem)[:60] or "game"

    target = GAMES / stem
    GAMES.mkdir(parents=True, exist_ok=True)

    backup = ""
    if target.exists():
        backup = backup_dir(target, stem)
        _step(job, "旧版已备份 → %s" % backup)
    _record(job, backup, str(target))
    target.mkdir(parents=True, exist_ok=True)

    low = str(archive).lower()
    multipart = bool(re.search(r"\.\d{3}$", low))
    if multipart:
        # 分卷：7z 会从 .001 自动续后面的 .002/.003…
        rc, out = _run(["7z", "x", "-y", "-o" + str(target), str(archive)], timeout=14400)
    elif low.endswith(".zip"):
        # 大包（几个 GB）优先 7z：多线程，比 unzip 快一截；失败再退回 unzip
        if shutil.which("7z"):
            rc, out = _run(["7z", "x", "-y", "-o" + str(target), str(archive)], timeout=14400)
        else:
            rc, out = 1, ""
        if rc != 0:
            rc, out = _run(["unzip", "-q", "-o", str(archive), "-d", str(target)], timeout=14400)
    elif low.endswith((".7z", ".rar")):
        tool = "7z" if shutil.which("7z") else "unar"
        if tool == "7z":
            rc, out = _run(["7z", "x", "-y", "-o" + str(target), str(archive)], timeout=7200)
        else:
            rc, out = _run(["unar", "-q", "-f", "-o", str(target), str(archive)], timeout=7200)
    else:
        rc, out = _run(["bsdtar", "-xf", str(archive), "-C", str(target)], timeout=7200)

    if rc != 0:
        raise RuntimeError("解压失败：%s" % (out or "")[-600:])

    # 只有一层目录时提上来，避免 ~/Games/x/x/...
    kids = [p for p in target.iterdir()]
    if len(kids) == 1 and kids[0].is_dir():
        inner = kids[0]
        for item in inner.iterdir():
            shutil.move(str(item), str(target / item.name))
        inner.rmdir()

    _step(job, "解压完成 → %s" % target)

    # 找启动入口并写 Steam 快捷方式
    if _dt is None:
        return "游戏已解到 %s（decky_tools 未加载，未建快捷方式）" % target
    entry = _dt.find_entry(target)
    if not entry:
        _step(job, "包内没找到可执行入口（.sh/.exe/ELF），只解压未建快捷方式", ok=False)
        return "游戏已解到 %s，但没找到启动入口，请手动指定" % target

    _step(job, "启动入口：%s（%s，共 %d 个候选）" % (
        Path(entry["exe"]).name, entry["kind"], entry["count"]))
    res = _steam_shortcut_with_restart(job, stem, entry)
    if res.get("ok"):
        return "游戏已装到 %s，并已加入 Steam 库（%s）" % (
            target, "已更新" if res.get("action") == "updated" else "新增条目")
    return "游戏已解到 %s，快捷方式没写成：%s" % (target, res.get("error"))


def handle_item(item_dir, text=""):
    """收件箱里的一条 item（可能含多个文件）。返回 {jobs:[...]}"""
    d = Path(item_dir)
    files = sorted(p for p in d.iterdir() if p.is_file() and p.name != "item.json"
                   and p.name != "message.txt")
    results = []
    for f in files:
        kind, desc = classify(f)
        job = _new_job(kind, f, f.name)
        _step(job, "识别为：%s" % desc)
        try:
            if kind == "partial":
                job["status"] = "skipped"
                job["message"] = "上传未完成，先跳过（传完后会自动处理）"
                _step(job, "跳过：%s" % desc)
                results.append(job)
                continue
            if kind == "decky":
                msg = install_decky(job, f)
            elif kind == "deb":
                msg = install_deb(job, f)
            elif kind == "game":
                msg = install_game(job, f)
            else:
                raise RuntimeError("不支持的文件类型，已保留在收件箱")
            job["status"] = "done"
            job["message"] = msg
            _step(job, msg)
        except Exception as exc:  # noqa: BLE001
            job["status"] = "failed"
            job["message"] = str(exc)
            _step(job, "失败：%s" % exc, ok=False)
            # 自动回滚
            if job.get("target"):
                try:
                    rollback(job["id"])
                    job["message"] += "（已自动回滚）"
                except Exception as exc2:  # noqa: BLE001
                    job["message"] += "（回滚也失败：%s）" % exc2
        results.append(job)
    return {"ok": True, "jobs": results}


def list_jobs(limit=20):
    out = []
    if JOBS.is_dir():
        for f in sorted(JOBS.glob("*.json"), reverse=True)[:limit]:
            try:
                out.append(json.loads(f.read_text(encoding="utf-8")))
            except Exception:  # noqa: BLE001
                continue
    return out


# ------------------------------------------------------------------ 主机操作（面板可调用）
HOST_CMDS = {
    "jobs": "最近安装任务",
    "df": "磁盘占用",
    "system-info": "系统版本与更新渠道（arg=check 时联网查渠道最新版）",
    "auto-update": "系统镜像自动更新状态（是否开启/下次检查/有无待重启的新版）",
    "logs": "服务日志（只读；arg 留空=最近 1 小时告警，arg=unit 名看详情）",
    "power-status": "功耗档位/CPU 频率/温度/电量（只读）",
    "opt-status": "优化相关设置汇总：功耗档位 + 超分/Vela + 插帧/LSFG + FrameWing（只读，arg=appid 可过滤单个游戏）",
    "clean-inbox": "清空已收取的收件",
    "rollback": "回滚指定任务（需 id）",
    "install": "按路径安装（需 path）",
    "uninstall": "卸载插件（需 arg=插件名）",
    "net-status": "网络状态（对话/其他）",
    "net-direct": "切换到「其他」通道（装包/联网异常时用）",
    "net-rule": "切回「对话」通道",
    "decky-status": "Decky 状态（loader/API/插件清单/是否加载）",
    "decky-refresh": "刷新 Decky（arg=steam 时连 Steam 会话一起重启）",
    "decky-find": "查某个 Decky 插件是否装了（arg=名字）",
    "decky-guard": "自动回滚点守护状态（定时器/下次时间/最近动作）",
    "decky-versions": "列出可回滚的 Decky 版本（当前 + 各备份 + 历史）",
    "decky-backup": "给当前 Decky 存一个回滚点",
    "decky-rollback": "回滚 Decky（arg 留空=上一个版本，或写 v4.0.0）",
    "decky-repair": "修复 Decky（补文件/修属主/重启/必要时自动回滚）",
    "decky-plugin-fix": "把插件从禁用/不兼容里捞回来（arg=插件名，默认 workbuddy）",
    "analyze": "分析压缩包结构（arg=路径）",
    "steam-shortcut": "写 Steam 快捷方式（arg=名称|exe[|启动参数]）",
    "steam-pending": "补写排队的 Steam 快捷方式",
    "steam-restart": "重启 Steam 会话（让 vdf 生效）",
}


CLASH_CFG = HOME / "homebrew" / "data" / "DeckyClash" / "running_config.yaml"


def _clash():
    """从 DeckyClash 的运行配置里读控制器地址与 secret。"""
    ctrl, secret = "127.0.0.1:9090", ""
    try:
        for line in CLASH_CFG.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("external-controller:"):
                ctrl = line.split(":", 1)[1].strip().strip("'\"")
            elif line.startswith("secret:"):
                secret = line.split(":", 1)[1].strip().strip("'\"")
    except OSError:
        return None, None
    return ctrl, secret


def _clash_call(path, method="GET", body=None, timeout=8):
    import urllib.request
    ctrl, secret = _clash()
    if not ctrl:
        raise RuntimeError("找不到 DeckyClash 配置")
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request("http://%s%s" % (ctrl, path), data=data, method=method)
    req.add_header("Authorization", "Bearer " + secret)
    if data:
        req.add_header("Content-Type", "application/json")
    raw = urllib.request.urlopen(req, timeout=timeout).read()
    return json.loads(raw) if raw else {}


def _norm(n):
    """插件名归一化：空格/横线/大小写都抹平，用于匹配配套目录。"""
    return re.sub(r"[^a-z0-9]", "", str(n).lower())


def _clean_companions(name):
    """删除 settings / data / logs 下与该插件同名的残留目录。

    Decky 的插件列表会参考这些目录：本体删了但这里还留着，
    界面就会显示一个带感叹号的"幽灵插件"。
    """
    key = _norm(name)
    removed = []
    for sub in ("settings", "data", "logs"):
        base = HOME / "homebrew" / sub
        if not base.is_dir():
            continue
        for d in base.iterdir():
            if d.is_dir() and _norm(d.name) == key:
                try:
                    shutil.rmtree(d)
                    removed.append("%s/%s" % (sub, d.name))
                except OSError:
                    pass
    return removed


def _prune_orphans():
    """清理所有"没有本体"的配套目录，自愈历史残留。"""
    if not PLUGINS.is_dir():
        return []
    alive = {_norm(p.name) for p in PLUGINS.iterdir() if p.is_dir()}
    gone = []
    for sub in ("settings", "data", "logs"):
        base = HOME / "homebrew" / sub
        if not base.is_dir():
            continue
        for d in base.iterdir():
            if d.is_dir() and _norm(d.name) not in alive:
                try:
                    shutil.rmtree(d)
                    gone.append("%s/%s" % (sub, d.name))
                except OSError:
                    pass
    return gone


def _ensure_plugins_owned():
    """插件目录被 Decky 重置成 root 时，用白名单里的 chown 命令抢回属主。"""
    try:
        subprocess.run(
            ["sudo", "-n", "chown", "-R", "armada:armada", str(PLUGINS)],
            check=False, timeout=20,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return True
    except Exception:
        return False


def _uninstall(name):
    """把插件目录移到备份区（不直接删，可恢复）。"""
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "缺少插件名"}
    if name == "workbuddy":
        return {"ok": False, "error": "不能卸载 WorkBuddy 自身"}
    target = PLUGINS / name
    if not target.exists():
        low = name.lower()
        names = [p.name for p in PLUGINS.iterdir() if p.is_dir()]
        # 依次尝试：完全忽略大小写 → 前缀 → 包含，支持"lsfg"这种简称
        cand = [n for n in names if n.lower() == low]
        if not cand:
            cand = [n for n in names if n.lower().startswith(low)]
        if not cand:
            cand = [n for n in names if low in n.lower()]
        if not cand:
            return {"ok": False, "error": "没有找到插件：%s" % name}
        if len(cand) > 1:
            return {"ok": False, "error": "「%s」匹配到多个插件，说全一点：%s" % (name, "、".join(sorted(cand)))}
        target = PLUGINS / cand[0]
    bak_root = HOME / ".local" / "share" / "workbuddy-decky" / "backups"
    bak_root.mkdir(parents=True, exist_ok=True)
    dest = bak_root / ("%s-removed-%s" % (target.name, time.strftime("%Y%m%d-%H%M%S")))
    try:
        shutil.move(str(target), str(dest))
    except OSError:
        # 目录属主是 root 时先抢回来再试一次
        _ensure_plugins_owned()
        try:
            shutil.move(str(target), str(dest))
        except OSError as exc:
            return {"ok": False, "error": "移动失败：%s（已尝试修属主）" % exc}
    cleaned = _clean_companions(target.name)
    extra = ("；已清理 %d 个配套目录" % len(cleaned)) if cleaned else ""
    return {
        "ok": True,
        "message": "已卸载 %s，备份在 %s%s。界面如仍显示，重启 Steam 后消失。" % (target.name, dest, extra),
    }


def _net(cmd):
    try:
        cfg = _clash_call("/configs")
        mode = cfg.get("mode")
        tun = (cfg.get("tun") or {}).get("enable")
        if cmd == "net-status":
            return {"ok": True, "message": "代理模式：%s｜TUN：%s" % (mode, "开" if tun else "关")}
        target = "direct" if cmd == "net-direct" else "rule"
        _clash_call("/configs", "PATCH", {"mode": target})
        return {"ok": True, "message": "已切换到 %s 模式" % target}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "代理控制失败：%s: %s" % (type(exc).__name__, exc)}


def exec_host(cmd, arg=""):
    """面板里能触发的主机操作，白名单限定，不执行任意命令。"""
    cmd = (cmd or "").strip()
    if cmd not in HOST_CMDS:
        return {"ok": False, "error": "不支持的指令：%s（可用：%s）"
                % (cmd or "空", "、".join(sorted(HOST_CMDS)))}

    if cmd == "uninstall":
        return _uninstall(arg)

    if cmd in ("net-status", "net-direct", "net-rule"):
        return _net(cmd)

    # 注意：这里还有一个「转发给 decky_tools.handle」的显式列表，
    # 和上面的 HOST_CMDS 是**两份**名单。新命令只加 HOST_CMDS 不够，
    # 不在这里登记会一路落到末尾的 "未实现"（opt-status 第一次就踩了这个）。
    if cmd in ("decky-status", "decky-refresh", "decky-find", "decky-guard", "decky-versions",
               "system-info", "logs", "power-status", "opt-status", "auto-update",
               "decky-backup", "decky-rollback", "decky-repair", "decky-plugin-fix",
               "analyze", "steam-shortcut", "steam-restart"):
        if _dt is None:
            return {"ok": False, "error": "decky_tools 未加载"}
        return _dt.handle(cmd, arg)

    if cmd == "steam-pending":
        return apply_pending_shortcuts()

    if cmd == "jobs":
        return {"ok": True, "jobs": list_jobs(10)}

    if cmd == "df":
        rc, out = _run(["df", "-h", str(HOME)], timeout=30)
        return {"ok": rc == 0, "output": out.strip()}

    if cmd == "clean-inbox":
        inbox = HOME / "WorkBuddy-inbox"
        n = 0
        if inbox.is_dir():
            for d in inbox.iterdir():
                if d.is_dir():
                    meta = d / "item.json"
                    acked = False
                    try:
                        acked = json.loads(meta.read_text(encoding="utf-8")).get("acked")
                    except Exception:  # noqa: BLE001
                        pass
                    if acked:
                        shutil.rmtree(d, ignore_errors=True)
                        n += 1
        return {"ok": True, "message": "已清理 %d 个已收取的收件" % n}

    if cmd == "rollback":
        if not arg:
            return {"ok": False, "error": "需要任务 id"}
        return rollback(safe_job_id(arg))

    if cmd == "install":
        if not arg:
            return {"ok": False, "error": "需要文件路径"}
        p = Path(arg)
        if not p.is_file():
            return {"ok": False, "error": "文件不存在：%s" % arg}
        kind, desc = classify(p)
        if kind == "unknown":
            return {"ok": False, "error": "无法识别的文件类型：%s" % p.name}
        # 建一个一次性收件目录，交给 install_cli 异步执行
        TMP.mkdir(parents=True, exist_ok=True)
        d = TMP / ("manual-" + _now())
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(str(p), str(d / p.name))
        except OSError:
            shutil.copy2(str(p), str(d / p.name))
        return {"ok": True, "message": "识别为 %s（%s），已排队安装" % (kind, desc),
                "dir": str(d)}

    return {"ok": False, "error": "未实现"}


def safe_job_id(s):
    s = re.sub(r"[^0-9A-Za-z_.-]", "", str(s or ""))
    return s[:80]
