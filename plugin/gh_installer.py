#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GitHub Release 安装器（Decky 插件用）。

设计目标：给一个 GitHub 链接，自动判断这个仓库的 release 是什么类型，
用正确的方式装 / 更新，而不是盲目解压。

用法（命令行自测）：
    python3 gh_installer.py plan    https://github.com/DeckThemes/SDH-CssLoader
    python3 gh_installer.py install https://github.com/xxx/yyy --tag v1.2.3
    python3 gh_installer.py install https://github.com/xxx/yyy --dry-run

在 workbuddy 插件里调用：
    import gh_installer
    gh_installer.plan(url)                     # 前端展示
    gh_installer.install(url, tag, dry_run=False)

支持的 release 形态：
    A. Decky 插件包（zip，内含 plugin.json）        → 解压到 ~/homebrew/plugins/<id>
    B. 源码包（-source.zip / .tar.gz，含 plugin.json 但通常是源码树）→ 需构建，仅提示
    C. 其他二进制（.deb/.rpm/.AppImage/.exe/.dmg）   → 不是 Decky 插件，拒绝并说明
    D. 无 asset，只有 tag 源码                          → 提示"无可安装产物"
"""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

UA = "workbuddy-gh-installer/1.0"
API = "https://api.github.com"
PLUGINS_DIR = Path("/var/home/armada/homebrew/plugins")
TOKEN_FILE = Path("/var/home/armada/.config/workbuddy/gh_token")

# 不是插件、但经常混在 release 里的文件
BIN_EXT = (".deb", ".rpm", ".appimage", ".exe", ".msi", ".dmg", ".apk", ".flatpak", ".app")
SRC_HINT = re.compile(r"source|src|full.?source", re.I)


# ---------------------------------------------------------------- 基础工具
def _token():
    t = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if t:
        return t.strip()
    try:
        return TOKEN_FILE.read_text(encoding="utf-8").strip()
    except Exception:  # noqa: BLE001
        return ""


def _get(url, timeout=20, raw=False):
    headers = {"User-Agent": UA, "Accept": "application/vnd.github+json"}
    tok = _token()
    if tok:
        headers["Authorization"] = "token " + tok
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
        return data if raw else json.loads(data.decode("utf-8", "replace"))


def parse_repo(url):
    """https://github.com/o/r(.git)(/tree/x)(/releases...) / o/r / git@github.com:o/r.git"""
    s = (url or "").strip()
    s = re.sub(r"^git@github\.com:", "https://github.com/", s)
    s = re.sub(r"\.git$", "", s)
    m = re.search(r"github\.com/([^/\s]+)/([^/\s#?]+)", s)
    if m:
        return m.group(1), m.group(2)
    m = re.fullmatch(r"([\w.-]+)/([\w.-]+)", s)
    if m:
        return m.group(1), m.group(2)
    raise ValueError("不是有效的 GitHub 仓库地址：" + url)


# ---------------------------------------------------------------- 类型判定
def classify_asset(asset):
    name = (asset.get("name") or "").lower()
    size = asset.get("size") or 0
    if name.endswith(BIN_EXT):
        return "binary", "系统安装包，不是 Decky 插件"
    if name.endswith((".zip",)):
        if SRC_HINT.search(name):
            return "source-zip", "源码压缩包（不是构建产物）"
        return "zip", "压缩包，需检查里面有没有 plugin.json"
    if name.endswith((".tar.gz", ".tgz", ".tar.xz")):
        return "source-tar", "源码归档（通常不是构建产物）"
    return "other", "未知类型"


def inspect_archive(path):
    """看压缩包里有没有 plugin.json，返回 (kind, payload)。

    kind: decky-plugin | theme | none
    """
    p = Path(path)
    if p.suffix.lower() == ".zip":
        with zipfile.ZipFile(p) as z:
            names = [n for n in z.namelist() if not n.startswith("__MACOSX")]
            hits = [n for n in names if n.rstrip("/").endswith("plugin.json")]
            if hits:
                hit = sorted(hits, key=lambda n: n.count("/"))[0]
                meta = {}
                try:
                    meta = json.loads(z.read(hit).decode("utf-8", "replace"))
                except Exception:  # noqa: BLE001
                    pass
                return "decky-plugin", {"json_path": hit, "meta": meta}
            if any(n.endswith("theme.json") for n in names):
                return "theme", {}
    return "none", {}


def _ver_key(v):
    nums = re.findall(r"\d+", str(v or ""))
    return tuple(int(n) for n in nums[:6]) or (0,)


def _release_brief(rel):
    out = {"tag": rel.get("tag_name") or rel.get("name") or "", "name": rel.get("name") or "",
           "published": (rel.get("published_at") or "")[:10],
           "prerelease": bool(rel.get("prerelease")), "assets": []}
    for a in rel.get("assets") or []:
        kind, why = classify_asset(a)
        out["assets"].append({"name": a.get("name"), "size": a.get("size"),
                              "url": a.get("browser_download_url"), "kind": kind, "why": why})
    return out


def plan(repo_url, limit=8):
    """列出最近若干 release，并给每个 asset 一个判定。"""
    owner, repo = parse_repo(repo_url)
    try:
        rels = _get(f"{API}/repos/{owner}/{repo}/releases?per_page={limit}")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"拉取 release 失败：{exc}"}
    items = [_release_brief(r) for r in rels]

    # 本地已装版本（按插件 id 猜：目录名 = repo 名 或 plugin.json 里的 name）
    installed = None
    for cand in (repo, repo.lower()):
        pj = PLUGINS_DIR / cand / "plugin.json"
        if pj.is_file():
            try:
                meta = json.loads(pj.read_text(encoding="utf-8"))
                installed = {"id": cand, "version": meta.get("version") or "",
                             "name": meta.get("name") or cand}
            except Exception:  # noqa: BLE001
                installed = {"id": cand, "version": "", "name": cand}
            break

    latest = items[0] if items else None
    recommend = None
    if latest:
        for a in latest["assets"]:
            if a["kind"] == "zip":
                recommend = a["name"]
                break
    upd = None
    if installed and latest:
        cur, new = installed.get("version") or "", latest["tag"]
        if cur:
            upd = "可更新" if _ver_key(new) > _ver_key(cur) else ("已是最新" if _ver_key(new) == _ver_key(cur) else "本地更新")
    return {"ok": True, "repo": f"{owner}/{repo}", "update": upd, "releases": items,
            "installed": installed, "latest": latest["tag"] if latest else "",
            "recommend_asset": recommend,
            "hint": "优先选 zip（里面含 plugin.json）；source/源码包需要自己构建"}


# ---------------------------------------------------------------- 安装
def _download(url, dest, timeout=180):
    headers = {"User-Agent": UA}
    tok = _token()
    if tok:
        headers["Authorization"] = "token " + tok
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)
    return Path(dest)


def _pick_plugin_root(tmp):
    """在解压结果里找含 plugin.json 的那一层目录。"""
    cands = sorted(tmp.rglob("plugin.json"), key=lambda p: len(p.parts))
    for c in cands:
        if "__MACOSX" in c.parts:
            continue
        return c.parent
    return None


def _load_meta(root):
    """plugin.json + package.json 合并；很多插件的 plugin.json 没有 version。"""
    meta = {}
    try:
        meta = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        meta = {}
    if not meta.get("version"):
        try:
            pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
            meta["version"] = pkg.get("version") or ""
        except Exception:  # noqa: BLE001
            pass
    return meta


def _restart_loader_detached():
    """脱离本进程重启 Decky（本进程随后会被杀掉）。"""
    unit = "wb-gh-reload-%d" % time.time()
    try:
        subprocess.run(["systemd-run", "--collect", "--unit=" + unit, "--on-active=3", "/bin/sh", "-c",
                        "systemctl stop plugin_loader; sleep 1; systemctl start plugin_loader"],
                       check=False, capture_output=True, timeout=8)
        return True
    except Exception:  # noqa: BLE001
        return False


def install(repo_url, tag="", asset_name="", dry_run=False, restart=True):
    """装 / 更新一个 Decky 插件。返回 {ok, id, version, path, backup, restarting, log}"""
    owner, repo = parse_repo(repo_url)
    rels = _get(f"{API}/repos/{owner}/{repo}/releases?per_page=20")
    if not rels:
        return {"ok": False, "error": "该仓库没有任何 release"}
    rel = None
    for r in rels:
        if tag and (r.get("tag_name") == tag or r.get("name") == tag):
            rel = r
            break
    if rel is None:
        rel = rels[0]
    tag_name = rel.get("tag_name") or rel.get("name") or ""

    assets = [_release_brief(rel)["assets"]][0]
    if not assets:
        return {"ok": False, "error": f"{tag_name} 没有任何可下载文件（可能只有源码 tag，需要自己构建）"}

    # 选 asset：显式指定 > 第一个 zip > 报错说明
    pick = None
    if asset_name:
        pick = next((a for a in assets if a["name"] == asset_name), None)
    if pick is None:
        pick = next((a for a in assets if a["kind"] == "zip"), None)
    if pick is None:
        kinds = "、".join(f"{a['name']}({a['kind']})" for a in assets)
        return {"ok": False, "error": "这个 release 里没有可安装的 zip：%s" % kinds}

    tmp = Path(tempfile.mkdtemp(prefix="wb-gh-"))
    try:
        zpath = _download(pick["url"], tmp / pick["name"])
        kind, info = inspect_archive(zpath)
        if kind != "decky-plugin":
            return {"ok": False, "error": f"{pick['name']} 里没有 plugin.json，不是 Decky 插件包"
                                          f"（判定：{kind}）"}

        with zipfile.ZipFile(zpath) as z:
            z.extractall(tmp / "x")
        root = _pick_plugin_root(tmp / "x")
        if root is None:
            return {"ok": False, "error": "解压后找不到 plugin.json"}

        meta = _load_meta(root)
        pid = root.name or repo
        target = PLUGINS_DIR / pid
        result = {"ok": True, "id": pid, "name": meta.get("name") or pid,
                  "version": meta.get("version") or "", "tag": tag_name,
                  "asset": pick["name"], "path": str(target), "dry_run": dry_run}

        if dry_run:
            result["exists"] = target.exists()
            result["log"] = "dry-run：未写入任何文件"
            return result

        backup = None
        if target.exists():
            backup = target.with_name(target.name + ".bak-" + time.strftime("%Y%m%d%H%M%S"))
            shutil.copytree(target, backup)

        staging = PLUGINS_DIR / (".wb-stage-" + pid)
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        shutil.copytree(root, staging)

        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        staging.rename(target)

        # 权限：插件目录属主 armada，root 可读
        subprocess.run(["chown", "-R", "armada:armada", str(target)], check=False, capture_output=True)
        subprocess.run(["chmod", "-R", "u+rwX,go+rX", str(target)], check=False, capture_output=True)

        result["backup"] = str(backup) if backup else ""
        result["restarting"] = bool(restart and _restart_loader_detached())
        return result
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- CLI
def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 1
    cmd, url = argv[1], argv[2]
    tag = ""
    asset = ""
    dry = "--dry-run" in argv
    for i, a in enumerate(argv):
        if a == "--tag" and i + 1 < len(argv):
            tag = argv[i + 1]
        if a == "--asset" and i + 1 < len(argv):
            asset = argv[i + 1]
    if cmd == "plan":
        print(json.dumps(plan(url), ensure_ascii=False, indent=2))
        return 0
    if cmd == "install":
        print(json.dumps(install(url, tag, asset, dry), ensure_ascii=False, indent=2))
        return 0
    print("未知命令：" + cmd)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
