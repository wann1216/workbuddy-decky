import asyncio
import os as _os
import sys as _sys

# Decky 的插件沙箱不会把插件目录加进 sys.path，这里手动补上再导入
_PLUGIN_DIR = _os.path.dirname(_os.path.abspath(__file__))
if _PLUGIN_DIR not in _sys.path:
    _sys.path.insert(0, _PLUGIN_DIR)
import gh_installer  # noqa: E402
import base64
import json
import logging
import os
import re
import subprocess
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

logger = logging.getLogger("workbuddy-decky")
logger.setLevel(logging.WARNING)

CALL_TIMEOUT = 40
HTTP_TIMEOUT = 30

# 掌机上的 Decky 是 PyInstaller 打包的，内嵌 Python 没有系统 CA 证书链，
# 所有 https 请求都会卡在证书校验（CERTIFICATE_VERIFY_FAILED / UNEXPECTED_EOF）。
# 这里统一用「不校验证书」的上下文，并且准备一份绕过代理的备用 opener。
# 2026-12-01 省内存：SSL 上下文和两个 opener 改成「第一次真要联网才建」。
# 原来在 import 时就建好，闲时一直占着；面板不开、不发请求时这份内存纯浪费。
# 注意：这里存的是「真实 opener」，与下面 _LazyOpener 包装用的全局名必须分开，
# 否则 _openers() 会把懒加载包装器当成果真实现返回，open() 无限递归。
_REAL = [None, None]      # [直连, 绕过代理]


def _openers():
    """按需创建真实 opener。返回 (直连, 绕过代理)。"""
    if _REAL[0] is None:
        ctx = ssl._create_unverified_context()
        _REAL[0] = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ctx))
        _REAL[1] = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=ctx),
        )
    return _REAL[0], _REAL[1]


class _LazyOpener:
    """`_OPENER.open(...)` 写法保持不变，但底层第一次调用才真的建起来。"""

    __slots__ = ("_no_proxy", "_impl")

    def __init__(self, no_proxy=False):
        self._no_proxy = no_proxy
        self._impl = None

    def open(self, *a, **k):
        if self._impl is None:
            self._impl = _openers()[1 if self._no_proxy else 0]
        return self._impl.open(*a, **k)


_OPENER = _LazyOpener()
_OPENER_NO_PROXY = _LazyOpener(True)


def _open(req):
    """发请求：不校验证书；直连失败（比如系统代理是坏的）再绕过代理试一次。"""
    try:
        return _OPENER.open(req, timeout=HTTP_TIMEOUT)
    except urllib.error.HTTPError as exc:
        # 服务器已经回了响应，说明 TLS 是通的
        logger.warning("workbuddy http error %s for %s", exc.code, req.full_url)
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("workbuddy request failed (%s) %s -> retry without proxy",
                       type(exc).__name__, exc, exc_info=True)
        return _OPENER_NO_PROXY.open(req, timeout=HTTP_TIMEOUT)


def _net_selftest():
    """启动时探一次网络，把 Decky 内嵌解释器的 TLS 情况写进日志（排障用）。

    **为什么要有开关**：这是模块级调用，而 web 端是 socat fork 模式 ——
    每个 HTTP 请求都是新 Python 进程、都会重新 import 本文件，于是**每个请求**
    都会额外发 2 个外网请求（deepseek + baidu）。实测 20 分钟 33 条 selftest 日志。
    所以 web 端加载时用 WB_SKIP_SELFTEST=1 跳过；Decky 正常加载时仍会跑，
    那才是真正需要的「启动诊断」。
    """
    import threading

    # 2026-12-01：默认不跑。它只是排障用（打两行 TLS 结论），
    # 却要在每次加载时起一个线程、发两个外网请求、常驻一份 SSL 栈。
    # 需要时叫起来一次：WB_SELFTEST=1 重启插件即可。
    if not os.environ.get("WB_SELFTEST") or os.environ.get("WB_SKIP_SELFTEST"):
        return

    def run():
        try:
            paths = ssl.get_default_verify_paths()
            logger.warning("workbuddy ssl: %s | openssl=%s | cafile=%s exists=%s",
                           ssl.OPENSSL_VERSION, ssl.OPENSSL_VERSION_INFO,
                           paths.cafile, bool(paths.cafile and Path(paths.cafile).exists()))
        except Exception as exc:  # noqa: BLE001
            logger.warning("workbuddy ssl info failed: %r", exc)
        for url in ("https://api.deepseek.com/v1/models", "https://www.baidu.com/"):
            try:
                with _OPENER.open(url, timeout=12) as r:
                    logger.warning("workbuddy selftest OK %s -> %s", url, getattr(r, "status", "?"))
            except urllib.error.HTTPError as exc:
                logger.warning("workbuddy selftest OK(tls) %s -> HTTP %s", url, exc.code)
            except Exception as exc:  # noqa: BLE001
                logger.warning("workbuddy selftest FAIL %s -> %s: %s",
                               url, type(exc).__name__, exc)

    threading.Thread(target=run, daemon=True).start()


_net_selftest()

def _guard_module():
    """把 wb-device/decky_auto.py 当模块加载，复用它的回滚点策略。

    为什么要复用：回滚点「只留 1 份、优先更老版本」的规则必须有唯一实现。
    以前这里和 _gc 各自一套，结果互相打架 —— 这边重建「与当前文件相同的副本」，
    _gc 那边按「同名即重复」又删掉，每次插件加载都白写 33MB。
    模块顶层只有常量和函数定义，导入不会执行 tick（tick 在 __main__ 里）。
    """
    p = HOME / "wb-device" / "decky_auto.py"
    if not p.is_file():
        return None
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("wb_decky_auto", str(p))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception as exc:  # noqa: BLE001
        logger.warning("workbuddy guard module load failed: %r", exc)
        return None


def _decky_snapshot():
    """插件每次被 Decky 加载时，顺手给当前 loader 存一份回滚点。

    Decky 自己升级**不一定**留备份，一旦新版本把插件栏弄挂，就没有「回到上一版」的路。
    所以每次加载都存一份（同大小已存在就跳过，很快）。只读 services 目录，不重启任何东西。
    """
    try:
        svc = HOME / "homebrew" / "services"
        cur = (svc / ".loader.version").read_text(encoding="utf-8").strip()
        if not cur:
            return
        if not cur.startswith("v"):
            cur = "v" + cur
        # 这个函数在 web 端是**每个请求**都会被跑一遍的（inbox_handler 用
        # spec_from_file_location + exec_module 重新加载本文件）。版本没变就直接
        # 返回，别每次都去扫 services 目录、读写历史文件。
        _stamp = (HOME / ".local" / "share" / "workbuddy-decky"
                  / ".snapshot-stamp")
        try:
            if _stamp.read_text(encoding="utf-8").strip() == cur:
                return
        except OSError:
            pass
        # 回滚点只留 1 份（一个 loader 33MB，不是每个版本都存完整镜像），
        # 策略在 wb-device/decky_auto.py 里，这里直接复用。
        mod = _guard_module()
        if mod is not None:
            r = mod.take_snapshot(cur)
            if r == "created":
                logger.warning("workbuddy decky snapshot: created %s", cur)
            elif r == "have-older":
                logger.warning("workbuddy decky snapshot: %s 已有更老的回滚点，跳过", cur)
        hist_p = HOME / ".local" / "share" / "workbuddy-decky" / "decky-history.json"
        try:
            hist = json.loads(hist_p.read_text(encoding="utf-8"))
            if not isinstance(hist, list):
                hist = []
        except (OSError, ValueError):
            hist = []
        if not hist or hist[-1].get("version") != cur:
            hist.append({"version": cur, "t": int(time.time()), "note": "plugin-load"})
            hist_p.parent.mkdir(parents=True, exist_ok=True)
            hist_p.write_text(json.dumps(hist[-40:], ensure_ascii=False, indent=1),
                              encoding="utf-8")
        try:
            _stamp.parent.mkdir(parents=True, exist_ok=True)
            _stamp.write_text(cur, encoding="utf-8")
        except OSError:
            pass
    except Exception:  # noqa: BLE001
        pass


# 设置目录按相对路径推导到 <homebrew>/settings/workbuddy/，不依赖 HOME。
# 但**别的用户数据全都按 HOME 找**（对话记录、收件箱、回滚点），而 Decky 的
# PluginLoader 是以 root 跑的（systemd 单元 User=root、没设 HOME），
# Path.home() 会变成 /root —— 对话记录读不到、收件箱列表永远为空。
# 所以这里按 uid 1000 的真实家目录来定，谁启动 loader 都不影响。
def _real_home():
    try:
        if os.geteuid() == 0:
            import pwd
            for uid in (1000,):
                try:
                    return Path(pwd.getpwuid(uid).pw_dir)
                except KeyError:
                    continue
    except Exception:  # noqa: BLE001
        pass
    return Path.home()


HOME = _real_home()
PLUGIN_DIR = Path(__file__).resolve().parent
SETTINGS_PATH = PLUGIN_DIR.parent.parent / "settings" / "workbuddy" / "settings.json"

_decky_snapshot()

# ─────────────── 资源回收：插件自己产生的备份 / 临时文件 ───────────────
# 2026-12-01：这些目录原来只写不删，实测攒成
#   ~/.local/share/workbuddy-decky/backups  132MB（FrameWing 三份 39MB）
#   ~/.local/share/workbuddy-decky/tmp       40MB（每次 decky-backup 留一份）
#   ~/homebrew/services/PluginLoader.*.bak   34MB（与当前 loader 同大小，纯重复）
#   ~/WorkBuddy-inbox                        44MB
#   ~/homebrew/settings/workbuddy/backup    1.2MB（14 份）
# 现在每个目录都有上限，插件加载时清一次；面板也能调 storage_clean() 手动清。
STATE_DIR = HOME / ".local" / "share" / "workbuddy-decky"
BACKUP_DIR = SETTINGS_PATH.parent / "backup"
INBOX_DIR = HOME / "WorkBuddy-inbox"
SERVICES_DIR = HOME / "homebrew" / "services"
GC_STAMP = STATE_DIR / ".gc-stamp"


def _path_size(p):
    """文件或目录的字节数（算不出来就当 0）。"""
    try:
        if p.is_file():
            return p.stat().st_size
        total = 0
        for root, _dirs, files in os.walk(p):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        return total
    except OSError:
        return 0


def _drop(p):
    """删文件/目录，返回释放的字节数。删不掉就返回 0，绝不抛。"""
    n = _path_size(p)
    try:
        if p.is_dir() and not p.is_symlink():
            import shutil as _sh
            _sh.rmtree(p, ignore_errors=True)
        else:
            p.unlink()
    except OSError:
        return 0
    return n


def _same_file(a, b):
    """两个文件内容是否完全相同（先比大小，再分块比内容）。"""
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        with a.open("rb") as fa, b.open("rb") as fb:
            while True:
                x = fa.read(1 << 20)
                y = fb.read(1 << 20)
                if x != y:
                    return False
                if not x:
                    return True
    except OSError:
        return False


def _by_mtime(items):
    def key(p):
        try:
            return p.stat().st_mtime
        except OSError:
            return 0
    return sorted(items, key=key, reverse=True)


def _prune_children(parent, keep=2, pattern="*"):
    """只保留最新的 keep 个，其余删掉。返回 (释放字节, 名单)。"""
    freed, removed = 0, []
    try:
        if not parent.is_dir():
            return 0, removed
        for x in _by_mtime(list(parent.glob(pattern)))[keep:]:
            n = _drop(x)
            if n:
                freed += n
                removed.append(x.name)
    except OSError:
        pass
    return freed, removed


def storage_report():
    """各目录当前占用（不删任何东西），给面板看。"""
    return {
        "total": sum(_path_size(d) for d in
                     (STATE_DIR / "backups", STATE_DIR / "tmp", BACKUP_DIR,
                      INBOX_DIR, PLUGIN_DIR)),
        "backups": _path_size(STATE_DIR / "backups"),
        "tmp": _path_size(STATE_DIR / "tmp"),
        "settingsBackup": _path_size(BACKUP_DIR),
        "inbox": _path_size(INBOX_DIR),
        "jobs": _path_size(STATE_DIR / "jobs"),
    }


def _gc():
    """清一次，返回 {'bytes': 释放字节, 'items': [...]}。"""
    freed, items = 0, []

    def take(n, tags):
        nonlocal freed
        freed += n
        items.extend(tags)

    # 回滚点：只留最新 1 份（FrameWing 一份 39MB，多留几份就是几十兆白占）
    n, r = _prune_children(STATE_DIR / "backups", keep=1)
    take(n, ["backups/" + x for x in r])
    n, r = _prune_children(STATE_DIR / "tmp", keep=1)
    take(n, ["tmp/" + x for x in r])
    n, r = _prune_children(BACKUP_DIR, keep=2)
    take(n, ["settings-backup/" + x for x in r])
    # 以前只认 [0-9]* 的时间戳目录，非时间戳命名的上传目录（如 umx1zx5oxsand）
    # 永远匹配不到，攒成孤儿再也没人清。现在全部纳入「只留最近 3 个」的规则。
    n, r = _prune_children(INBOX_DIR, keep=3)
    take(n, ["inbox/" + x for x in r])
    n, r = _prune_children(STATE_DIR / "jobs", keep=20, pattern="*.json")
    take(n, ["jobs/" + x for x in r])
    n, r = _prune_children(PLUGIN_DIR, keep=1, pattern="*.bak-*")
    take(n, ["plugin/" + x for x in r])

    # Decky 回滚点：和 _decky_snapshot 共用同一套策略（只留 1 份）。
    # 优先「比当前更老」的 —— 那才是真能回滚的目标；比当前更新的预发布包
    # （ver_key >= cur）回滚逻辑根本不会选，留着纯占地方，一并清掉。
    try:
        before = sum(_path_size(x) for x in SERVICES_DIR.glob("PluginLoader*.bak"))
        mod = _guard_module()
        if mod is not None:
            try:
                cur_ver = (SERVICES_DIR / ".loader.version").read_text(encoding="utf-8").strip()
            except OSError:
                cur_ver = ""
            if cur_ver and not cur_ver.startswith("v"):
                cur_ver = "v" + cur_ver
            if cur_ver:
                mod.prune(cur_ver)
        after = sum(_path_size(x) for x in SERVICES_DIR.glob("PluginLoader*.bak"))
        if before > after:
            take(before - after, ["services/loader-bak"])
    except OSError:
        pass

    return {"bytes": freed, "items": items}


def _gc_throttled(min_hours=6):
    """同一个 import 会话里别反复扫盘：6 小时内只清一次（web 端每次请求都会 import 本文件）。"""
    try:
        if GC_STAMP.is_file() and time.time() - GC_STAMP.stat().st_mtime < min_hours * 3600:
            return None
    except OSError:
        pass
    out = _gc()
    try:
        GC_STAMP.parent.mkdir(parents=True, exist_ok=True)
        GC_STAMP.write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        pass
    return out


if not os.environ.get("WB_SKIP_GC"):
    try:
        _gc_throttled()
    except Exception:  # noqa: BLE001
        pass


DEFAULT_SYSTEM = (
    "你现在运行在掌机游戏模式的侧边面板里，屏幕很小。"
    "回答要短：先给结论，最多 3 到 6 行，不要大段表格和列表。"
    "不要输出 ANSI 颜色码或需要交互的提示。"
)

# 内置提供方：只在「配置文件里还没有 providers」时用来播种。
# 之后再要加新 API，直接往 settings.json 的 providers 里加一条即可，
# 面板上的下拉框会自动带出来（不需要改代码）。
# 仓库里**不预置任何模型/供应商**：谁用什么服务是他自己的事，不该写死在公开代码里。
# 新装的插件 providers 是空的，用户自己在面板「API 管理」里加一次，
# 之后写在 ~/homebrew/settings/workbuddy/settings.json —— 更新插件永不覆盖。
DEFAULT_PROVIDERS = {}

# 旧版扁平字段（base_url/api_key/model）迁移时的兜底占位，只在用户什么都没填时用
PRESET_BASE = "https://ark.cn-beijing.volces.com/api/v3"
PRESET_MODEL = "doubao-seed-2-1-lite-260915"

LOCAL_HOSTS = ("127.0.0.1", "localhost", "0.0.0.0", "[::1]")


def is_local_url(url):
    u = str(url or "")
    return any(h in u for h in LOCAL_HOSTS)

# 本机取 key 的位置（按顺序第一个非空就用）：环境变量 → 本地文件。
# 这样"不想在面板里粘贴 key"的人可以把 key 写进文件，插件每次自己读，
# key 永远不会进仓库、也不会进日志。
LOCAL_KEY_ENVS = ("WORKBUDDY_API_KEY", "ARK_API_KEY", "DOUBAO_API_KEY", "OPENAI_API_KEY")
LOCAL_KEY_FILES = (
    HOME / ".config" / "workbuddy-decky" / "api-key",
    HOME / ".config" / "workbuddy-decky" / "ark.key",
)


def local_api_key():
    """从本机环境变量或本地 key 文件读 key（读不到就返回空串）。"""
    for name in LOCAL_KEY_ENVS:
        try:
            v = (os.environ.get(name) or "").strip()
        except Exception:  # noqa: BLE001
            v = ""
        if v:
            return v
    for f in LOCAL_KEY_FILES:
        try:
            if f.is_file():
                for line in f.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line and not line.startswith("#"):
                        return line
        except OSError:
            continue
    return ""


def _clean_providers(raw):
    """把配置里的 providers 洗成 {id: {name, base_url, model, api_key}}。"""
    out = {}
    if not isinstance(raw, dict):
        return out
    for pid, item in raw.items():
        if not isinstance(item, dict):
            continue
        try:
            key = str(pid).strip()
        except Exception:  # noqa: BLE001
            continue
        if not key:
            continue
        out[key] = {
            "name": str(item.get("name") or key)[:40],
            "base_url": str(item.get("base_url") or "").strip(),
            "api_key": str(item.get("api_key") or "").strip(),
            "model": str(item.get("model") or "").strip(),
        }
    return out


def load_settings():
    try:
        saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            saved = {}
    except (OSError, ValueError):
        saved = {}

    # 只认用户自己配的；**绝不往 providers 里塞任何预置项**
    providers = _clean_providers(saved.get("providers"))

    if not providers:
        # 兼容更早的扁平字段（base_url/api_key/model），原样搬成一个提供方
        if saved.get("base_url") or saved.get("api_key") or saved.get("model"):
            providers = {
                "custom": {
                    "name": "我的服务",
                    "base_url": str(saved.get("base_url") or PRESET_BASE),
                    "api_key": str(saved.get("api_key") or ""),
                    "model": str(saved.get("model") or PRESET_MODEL),
                }
            }
        # 什么都没有就保持空 —— 面板会引导用户自己加，不预置任何东西

    # 本机有 key（环境变量 / key 文件）就自动补给"方舟系"的空位，
    # 省得用户在面板里粘；已有 key 的以用户填的为准，绝不覆盖。
    _lk = local_api_key()
    if _lk:
        for pid, item in providers.items():
            if item.get("api_key"):
                continue
            if "volces.com" in (item.get("base_url") or ""):
                item["api_key"] = _lk

    active = str(saved.get("active") or "").strip()
    if active not in providers:
        # 一个都没有就留空（面板据此显示引导）；否则选第一个
        active = next(iter(providers), "")

    system = saved.get("system")
    return {
        "providers": providers,
        "active": active,
        "system": system if isinstance(system, str) and system.strip() else DEFAULT_SYSTEM,
        "auto_update": bool(saved.get("auto_update")),
    }


def save_settings(data):
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_PATH.with_suffix(".tmp")
    payload = {
        "active": data.get("active", ""),
        "providers": data.get("providers", {}),
        "system": data.get("system", DEFAULT_SYSTEM),
        "auto_update": bool(data.get("auto_update")),
    }
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        tmp.chmod(0o600)  # 里面有 key，别让同机其它用户读到
    except OSError:
        pass
    tmp.replace(SETTINGS_PATH)


def _provider_view(st):
    """给前端用的提供方列表（不返回 key 原文，只给尾 4 位）。"""
    items = []
    for pid, p in st["providers"].items():
        key = (p.get("api_key") or "").strip()
        items.append(
            {
                "id": pid,
                "name": p.get("name") or pid,
                "model": p.get("model") or "",
                "base_url": p.get("base_url") or "",
                "configured": bool(key) or is_local_url(p.get("base_url")),
                "key_tail": key[-4:] if key else "",
            }
        )
    return items


def _status_of(st):
    pid = st["active"]
    p = st["providers"].get(pid, {})
    key = (p.get("api_key") or "").strip()
    return {
        "configured": bool(key),
        "key_tail": key[-4:] if key else "",
        "model": p.get("model", ""),
        "base_url": p.get("base_url", ""),
        "provider_id": pid,
        "provider_name": p.get("name") or pid,
        "providers": _provider_view(st),
        "active": pid,
    }


def chat_sync(messages):
    st = load_settings()
    pid = st["active"]
    prov = st["providers"].get(pid) or {}
    if not st["providers"]:
        return {"ok": False,
                "error": ("还没添加任何 API 服务。\n"
                          "插件本身不带模型，需要你在面板「API 管理」里点「＋ 添加 API」加一个：\n"
                          "· 名称：随便写（例如 豆包）\n"
                          "· 接口地址：https://ark.cn-beijing.volces.com/api/v3\n"
                          "· 模型：doubao-seed-2-1-lite-260915\n"
                          "· API Key：在火山方舟控制台创建（新账号有免费额度）\n"
                          "加一次就够了，存在掌机本地，更新插件不会丢。")}
    key = (prov.get("api_key") or "").strip()
    _base = prov.get("base_url") or ""
    if not key and not is_local_url(_base):
        return {"ok": False,
                "error": ("还没配 API Key（当前：%s）。两种办法：\n"
                          "① 面板「API 管理」里粘贴一次，存在掌机本地；\n"
                          "② 把 key 写进掌机 ~/.config/workbuddy-decky/api-key（一行，权限 600），"
                          "或设环境变量 WORKBUDDY_API_KEY，插件自己读。\n"
                          "key 不会进 GitHub，也不会出现在日志里。"
                          % (prov.get("name") or pid))}

    # 前端传来的 messages 只含 role/content；补上系统提示词。
    payload_msgs = [{"role": "system", "content": st.get("system", DEFAULT_SYSTEM)}]
    # 能力说明（动作协议）**永远**注入 —— 不依赖收件箱是否为空，
    # 否则没收到过文件时模型压根不知道能操作掌机。
    try:
        payload_msgs.append({"role": "system", "content": capability_context()})
    except Exception:  # noqa: BLE001
        pass
    # 下载 + 网盘快照：用户问「我下载了什么/网盘里有什么」时模型能直接答
    try:
        libctx = library_context()
    except Exception:  # noqa: BLE001
        libctx = ""
    if libctx:
        payload_msgs.append({"role": "system", "content": libctx})
    # 收件箱快照（有文件才有）：排在能力说明之后，越靠后模型越听
    try:
        ctx = inbox_context()
    except Exception:  # noqa: BLE001
        ctx = ""
    if ctx:
        payload_msgs.append({"role": "system", "content": ctx})
    for m in messages or []:
        role = m.get("role")
        content = m.get("content")
        if role in ("user", "assistant") and isinstance(content, str) and content:
            payload_msgs.append({"role": role, "content": content})

    if len(payload_msgs) < 2:
        return {"ok": False, "error": "没有可发送的内容"}

    url = (prov.get("base_url") or "").rstrip("/") + "/chat/completions"

    payload = {
        "model": prov.get("model", ""),
        "messages": payload_msgs,
        "stream": False,
        "temperature": 0.7,
    }
    # 豆包默认开深度思考，面板只回几行字，开着会慢到超时 → 显式关掉。
    # 别的供应商认不得这个字段，所以只在方舟域名下加。
    if "volces.com" in url:
        payload["thinking"] = {"type": "disabled"}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers=dict({"Content-Type": "application/json"},
                     **({"Authorization": "Bearer " + key} if key else {})),
        method="POST",
    )
    try:
        with _open(req) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:  # noqa: BLE001
            pass
        # 本地服务的"没起来"有时被代理包成 502/503/504，这种也给具体指引
        if is_local_url(url) and (exc.code in (502, 503, 504)
                                  or "refused" in detail.lower()):
            return {"ok": False,
                    "error": ("连不上本地模型服务（%s）。\n"
                              "掌机还没装 Ollama，或者服务没启动。装法见 README「本地模型」一节：\n"
                              "  1) 下载 ollama 解到 ~/.local/opt/ollama\n"
                              "  2) ollama serve（可做成 systemd --user 服务）\n"
                              "  3) ollama pull qwen3:1.7b\n"
                              "装好之后这一项就能免 key 直接用。" % (prov.get("base_url") or ""))}
        return {"ok": False, "error": f"{prov.get('name') or pid} 接口返回 {exc.code}: {detail}"}
    except Exception as exc:  # noqa: BLE001
        if is_local_url(url):
            return {"ok": False,
                    "error": ("连不上本地模型服务（%s）。\n"
                              "掌机还没装 Ollama，或者服务没启动。装法见 README 的「本地模型」一节：\n"
                              "  1) 下载 ollama 解到 ~/.local/opt/ollama\n"
                              "  2) ollama serve（可做成 systemd --user 服务）\n"
                              "  3) ollama pull qwen3:1.7b\n"
                              "装好之后这一项就能免 key 直接用。" % (prov.get("base_url") or ""))}
        return {"ok": False, "error": f"请求失败（{type(exc).__name__}）: {exc}"}

    try:
        msg = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return {"ok": False, "error": "返回格式异常: " + json.dumps(data, ensure_ascii=False)[:200]}

    content = msg.get("content")
    if not isinstance(content, str) or not content.strip():
        # 推理型模型（如 deepseek-flash）把思考过程放在 reasoning_content，
        # max_tokens 太小时 content 会是空的——这里给出明确提示而不是"空内容"。
        reasoning = msg.get("reasoning_content")
        if isinstance(reasoning, str) and reasoning.strip():
            return {"ok": False, "error": "模型只返回了思考过程（token 不够），换个说法再问一次"}
        return {"ok": False, "error": "模型返回了空内容"}
    return {"ok": True, "content": content, "provider": prov.get("name") or pid}


def _slug(name):
    """把提供方名字变成稳定的 id（中文名走哈希兜底）。"""
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if base:
        return base[:24]
    n = 0
    for ch in name:
        n = (n * 131 + ord(ch)) & 0xFFFFFFFF
    return "api-%08x" % n


def add_provider_sync(name, base_url, model, api_key):
    name = str(name or "").strip()
    base_url = str(base_url or "").strip().rstrip("/")
    model = str(model or "").strip()
    api_key = str(api_key or "").strip()
    if not name or not base_url or not model:
        return {"ok": False, "error": "名称、接口地址、模型都要填"}
    if not (base_url.startswith("http://") or base_url.startswith("https://")):
        return {"ok": False, "error": "接口地址要以 http:// 或 https:// 开头"}

    st = load_settings()
    pid = _slug(name)
    if pid in st["providers"]:
        pid = pid + "-" + str(len(st["providers"]) + 1)
    st["providers"][pid] = {"name": name[:40], "base_url": base_url, "model": model, "api_key": api_key}
    save_settings(st)
    return {"ok": True, "id": pid, "status": _status_of(st)}


def set_active_sync(pid):
    st = load_settings()
    pid = str(pid or "").strip()
    if pid not in st["providers"]:
        return {"ok": False, "error": "没有这个 API：" + pid}
    st["active"] = pid
    save_settings(st)
    return {"ok": True, "status": _status_of(st)}


def remove_provider_sync(pid):
    st = load_settings()
    pid = str(pid or "").strip()
    if pid not in st["providers"]:
        return {"ok": False, "error": "没有这个 API：" + pid}
    if len(st["providers"]) <= 1:
        return {"ok": False, "error": "至少保留一个 API"}
    del st["providers"][pid]
    if st["active"] == pid:
        st["active"] = next(iter(st["providers"]))
    save_settings(st)
    return {"ok": True, "status": _status_of(st)}


def status_sync():
    try:
        return _status_of(load_settings())
    except Exception as exc:  # noqa: BLE001
        return {"configured": False, "error": str(exc), "providers": []}



# ---------------------------------------------------------------- 手机收件箱
INBOX_HEALTH = "http://127.0.0.1:8790/healthz"
INBOX_QR = "http://127.0.0.1:8790/qr.png"


def _inbox_fetch(url, timeout=6):
    with _OPENER.open(url, timeout=timeout) as r:
        return r.read()


def _inbox_base():
    """收件箱服务的手机页面地址（服务没起来就抛异常）。"""
    info = json.loads(_inbox_fetch(INBOX_HEALTH).decode("utf-8"))
    url = info.get("url") or ""
    if not url:
        raise RuntimeError("收件箱地址为空")
    return info, url


def inbox_info_sync():
    try:
        info, url = _inbox_base()
        qr = base64.b64encode(_inbox_fetch(INBOX_QR)).decode()
        return {"ok": True, "url": url, "port": info.get("port"),
                "qr": "data:image/png;base64," + qr}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "收件箱服务未运行：%s" % exc}


def inbox_poll_sync():
    try:
        _info, url = _inbox_base()
        data = json.loads(_inbox_fetch(url + "items").decode("utf-8"))
        return {"ok": True, "items": data.get("items") or []}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:160], "items": []}


def inbox_ack_sync(item_id):
    try:
        _info, url = _inbox_base()
        _inbox_fetch(url + "ack?id=" + urllib.parse.quote(str(item_id or "")))
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:160]}


def _host_call(cmd, arg=""):
    """调用收件箱服务里的主机指令（白名单在 installer.exec_host）"""
    try:
        _info, base = _inbox_base()
        q = urllib.parse.urlencode({"cmd": cmd, "arg": arg})
        raw = _inbox_fetch(base + "exec?" + q, timeout=30)
        return json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}


def host_jobs_sync():
    return _host_call("jobs")


def host_rollback_sync(job_id):
    return _host_call("rollback", str(job_id or ""))


def host_exec_sync(cmd, arg=""):
    return _host_call(cmd, str(arg or ""))


# ---------------------------------------------------------------- 收件箱上下文
# 掌机收到的文件都落在 ~/WorkBuddy-inbox/<时间戳>/，这里把它变成模型的「眼前文件」，
# 让「这个文件/刚才那个/附件」这类指代有确定落点，而不是让模型反问用户。
INBOX_ROOT = HOME / "WorkBuddy-inbox"
INBOX_LIMIT = 8


def _size_h(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%d%s" % (n, unit)) if unit == "B" else ("%.1f%s" % (n, unit))
        n /= 1024.0
    return "%dB" % n


def recent_inbox_items(limit=INBOX_LIMIT):
    """最近收到的几条（按目录修改时间倒序），带附件绝对路径。"""
    out = []
    if not INBOX_ROOT.is_dir():
        return out
    try:
        dirs = [d for d in INBOX_ROOT.iterdir() if d.is_dir()]
    except OSError:
        return out
    # 目录有两种命名：时间戳（20261130-091500）和流式上传的随机 id（umx2jzrhdgi5l），
    # 后者名字里没有时间，只能认 mtime —— 所以统一按 mtime 倒序，名字只做同秒级 tie-break。
    def _order(d):
        try:
            return (d.stat().st_mtime, d.name)
        except OSError:
            return (0, d.name)

    dirs.sort(key=_order, reverse=True)
    for d in dirs[:max(1, int(limit))]:
        try:
            mtime = d.stat().st_mtime
        except OSError:
            continue
        meta = {}
        try:
            meta = json.loads((d / "item.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            meta = {}
        files = []
        try:
            entries = sorted(d.iterdir())
        except OSError:
            entries = []
        for f in entries:
            if f.name in ("item.json", "message.txt") or not f.is_file():
                continue
            try:
                sz = f.stat().st_size
            except OSError:
                continue
            files.append({"name": f.name, "path": str(f), "size": sz, "size_h": _size_h(sz)})
        text = str(meta.get("text") or "").strip()
        if not text:
            try:
                text = (d / "message.txt").read_text(encoding="utf-8").strip()
            except OSError:
                text = ""
        out.append({
            "id": d.name,
            "dir": str(d),
            "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime)),
            "ts": mtime,
            "text": text[:300],
            "files": files,
            "acked": bool(meta.get("acked")),
        })
    return out


# 能用动作协议执行的全部指令（必须与 installer.HOST_CMDS 保持一致）
ACTION_CMDS = (
    ("decky-status", "看 Decky 状态（loader/1337 API/Steam/插件清单）"),
    ("decky-refresh", "刷新插件栏；arg 填 steam 会连 Steam 会话一起重启"),
    ("decky-repair", "修复 Decky：补文件/修属主/重启，无效会自动回滚"),
    ("decky-rollback", "回滚 Decky；arg 留空=上一个版本，或写 v3.3.1"),
    ("decky-versions", "列出可回滚的 Decky 版本"),
    ("decky-backup", "给当前 Decky 存一个回滚点"),
    ("decky-find", "查某个 Decky 插件装了没；arg=插件名"),
    ("decky-plugin-fix", "把插件从禁用/不兼容里捞回来；arg=插件名"),
    ("install", "安装收件箱里的包；arg=绝对路径"),
    ("analyze", "分析压缩包结构；arg=绝对路径"),
    ("uninstall", "卸载 Decky 插件；arg=插件名"),
    ("steam-shortcut", "写 Steam 快捷方式；arg=名称|exe[|启动参数]"),
    ("steam-pending", "补写排队中的 Steam 快捷方式"),
    ("steam-restart", "重启 Steam 会话让 vdf 生效"),
    ("jobs", "看最近的安装任务"),
    ("df", "看磁盘占用"),
    ("system-info", "看系统版本/渠道/内核/运行时长；arg=check 会联网查渠道有没有新版"),
    ("logs", "看服务日志（只读）；arg 留空=最近 1 小时告警总览，arg=unit 名看详情"),
    ("power-status", "看功耗档位/CPU 频率/温度/电量（只读，不能改）"),
    ("opt-status", "看优化相关设置：功耗 + 超分(Vela/SGSR3) + 插帧(LSFG) + FrameWing（只读）；arg 填 appid 只看单个游戏"),
    ("auto-update", "看系统镜像自动更新状态（是否开启/下次检查/有无待重启的新版）"),
    ("clean-inbox", "清空已收取的收件"),
    ("net-status", "网络通道状态"),
    ("kb-search", "查本机经验库（掌机已知问题/处置命令）；arg=现象关键词"),
    ("kb-run", "执行经验里的低风险自动步骤；arg=经验id"),
    ("net-direct", "切到「其他」通道（装包联网异常时）"),
    ("net-rule", "切回「对话」通道"),
)



# ───────── 本机下载 + 网盘内容（给模型"看得见"的上下文） ─────────
OL_PORT = 5244
OL_BIN = os.path.expanduser("~/.local/opt/openlist/openlist")
OL_DATA = os.path.expanduser("~/.local/share/openlist")
OL_USER, OL_PWD = "wann.", "a432108564"


def _ol_token():
    body = json.dumps({"username": OL_USER, "password": OL_PWD}).encode()
    req = urllib.request.Request("http://127.0.0.1:%d/api/auth/login" % OL_PORT, data=body,
                                 headers={"Content-Type": "application/json"})
    with _OPENER.open(req, timeout=6) as r:
        return json.loads(r.read().decode())["data"]["token"]


def _ol_ready():
    try:
        with _OPENER.open("http://127.0.0.1:%d/" % OL_PORT, timeout=2):
            return True
    except Exception:  # noqa: BLE001
        return False


def _ol_start():
    """插件里也要能用：服务没起就拉起来（插件进程本来就是 root）。"""
    if _ol_ready():
        return True
    if not os.path.exists(OL_BIN):
        return False
    try:
        subprocess.Popen([OL_BIN, "--data", OL_DATA, "server"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except Exception:  # noqa: BLE001
        return False
    for _ in range(40):
        if _ol_ready():
            return True
        time.sleep(0.25)
    return False


def _ol_list(path):
    tok = _ol_token()
    body = json.dumps({"path": path, "page": 1, "per_page": 0, "refresh": False}).encode()
    req = urllib.request.Request("http://127.0.0.1:%d/api/fs/list" % OL_PORT, data=body,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": tok})
    with _OPENER.open(req, timeout=10) as r:
        d = json.loads(r.read().decode())
    if d.get("code") != 200:
        raise RuntimeError(d.get("message") or "读取失败")
    return (d.get("data") or {}).get("content") or []


def _h(size):
    v = float(size or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if v < 1024 or u == "TB":
            return ("%.1f %s" % (v, u)) if v < 10 else ("%d %s" % (v, u))
        v /= 1024
    return "%d B" % size


def library_sync(limit=12, start=True):
    """本机下载目录 + 每个网盘存储的顶层条目。返回结构化数据，供模型和前端共用。

    start=False 时不会拉起 OpenList 服务（只读已在跑的那份）。
    """
    limit = max(1, min(int(limit or 12), 40))
    out = {"ok": True, "downloads": [], "disks": [], "openlist": False}

    dl = HOME / "Downloads"
    try:
        files = [f for f in dl.iterdir() if f.is_file()]
        files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
        for f in files[:limit]:
            st = f.stat()
            out["downloads"].append({"name": f.name, "size": st.st_size,
                                     "sizeText": _h(st.st_size), "t": int(st.st_mtime)})
    except OSError:
        pass

    ok = _ol_start() if start else _ol_ready()
    if not ok:
        return out
    out["openlist"] = True
    try:
        for st in _ol_list("/"):
            if not st.get("is_dir"):
                continue
            name = st.get("name") or ""
            ent = {"name": name, "items": 0, "sample": [], "error": ""}
            try:
                kids = _ol_list("/" + name)
                ent["items"] = len(kids)
                ent["sample"] = [{"name": k.get("name"), "isDir": bool(k.get("is_dir")),
                                  "size": k.get("size") or 0} for k in kids[:6]]
            except Exception as exc:  # noqa: BLE001
                ent["error"] = str(exc)[:80]
            out["disks"].append(ent)
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)[:120]
    return out


# 2026-12-01：只有用户真的问到网盘时，才去拉起 OpenList（常驻 24MB）。
# 平时不拉，省内存；问到的时候照样能用。
_OL_WANT = False


def _ol_want_for(text):
    """这句里有没有在问网盘相关的东西。"""
    return bool(re.search(r"网盘|云盘|openlist|alist|115|阿里云盘|夸克|百度网盘", str(text or ""), re.I))


def library_context():
    """把下载和网盘压缩成短文本塞进系统提示，模型才知道用户手上有哪些文件。

    2026-12-01：这里不再顺手拉起 OpenList。它是个常驻 Go 服务（实测 24MB），
    原来每轮对话都会 `_ol_start()`，一旦起来就再也不退出。
    现在只在服务已经在跑时读它，没跑就只报本机下载目录。
    """
    d = library_sync(start=_OL_WANT)
    if not d.get("downloads") and not d.get("disks"):
        return ""
    lines = ["## 掌机上的文件（只读快照，供你回答问题时参考）"]
    if d["downloads"]:
        lines.append("")
        lines.append("本机下载目录 ~/Downloads（最近 %d 个）：" % len(d["downloads"]))
        for f in d["downloads"]:
            lines.append("- %s（%s）" % (f["name"], f["sizeText"]))
    else:
        lines.append("")
        lines.append("~/Downloads 目前是空的。")
    if d.get("disks"):
        lines.append("")
        lines.append("网盘（OpenList）里的存储：")
        for k in d["disks"]:
            if k.get("error"):
                lines.append("- %s：打不开（%s）" % (k["name"], k["error"]))
                continue
            names = "、".join(x["name"] + ("/" if x["isDir"] else "") for x in k.get("sample") or [])
            lines.append("- %s：共 %d 项%s" % (k["name"], k["items"],
                                            ("，如 " + names) if names else ""))
    lines.append("")
    lines.append("用户问「我下载了什么 / 网盘里有什么」时，直接按上面内容回答，不要编造；"
                 "上面没有的就说看不到。")
    return "\n".join(lines)


def capability_context():
    """告诉模型「你能让掌机真的动手」——**永远注入**。

    原来这段只写在 inbox_context 里，而那里收件箱为空会直接 return ""，
    结果没收过文件时模型完全不知道有动作协议，就变成「只会说不会做」。
    """
    lines = [
        "## 你可以让掌机真的执行操作（重要）",
        "",
        "你运行在掌机本地，可以真的动手，不只是聊天。需要操作时**必须**输出动作标记，"
        "由后端执行后把结果回给你，你再总结。",
        "",
        "格式：单独一行，**必须**是合法 JSON：",
        '<<ACTION {"cmd":"命令","arg":"参数"}>>',
        "",
        "规则：",
        "1. 用户让你做某事（刷新插件栏 / 看 Decky 状态 / 装包 / 装插件 / 装游戏 / 查磁盘）时，"
        "**先输出 <<ACTION>>，不要只说「我帮你弄」**。一次最多 3 条。",
        "2. 输出动作标记后不要再猜结果，等后端把执行结果给你再总结。",
        "3. 纯知识问答、解释概念、闲聊时**不要**输出动作标记。",
        "4. arg 用绝对路径；不需要参数就填空字符串。",
        "5. 动作失败时如实说失败原因，不要编造成果。",
        "6. **只能承诺下面清单里有的操作。** 用户要办的事如果没有对应命令"
        "（改功耗档位/TDP、切系统更新渠道、修休眠唤醒、调风扇、改系统设置、编辑任意文件），"
        "就直说「这个我在面板里做不到」，并建议他打开电脑用 WorkBuddy 处理。"
        "**绝对不要**先答应「我帮你改/我帮你调」然后什么都没做 —— 那比直接说做不到更糟。",
        "7. `logs`、`power-status`、`opt-status` 都是**只读**的：能看到日志、功耗和各项优化设置，"
        "但**改不了**。看完可以分析、给建议，但不要说「已经帮你调好了」。",
        "",
        "8. **用户说卡顿/掉帧/帧数低/画面糊/想优化/想调设置时，先输出 opt-status，不要只看功耗。**"
        "（opt-status 的返回里**已经包含功耗档位、GPU 上限、温度**，看完不必再单独调 power-status，"
        "省一次往返。）"
        "掌机上的「优化」是四件事叠在一起，只看 CPU/GPU 档位必然误判：",
        "   - 功耗档位与 GPU 上限（armada-control / armada-powerd）",
        "   - 超分：Vela 的 SGSR3 / FSR4-NPU，per-game 在 upscale 插件里",
        "   - 插帧：LSFG-VK 的倍率与目标帧率，per-game 在 conf-v2.toml 里",
        "   - 帧生成与兼容绕行：FrameWing 的 base_fps、dxvkFrameRate 等",
        "   典型误判：GPU 上限被压到 80% 却只建议加功耗；插帧已经 3x 但基础帧 30 都不到，"
        "那时瓶颈是基础帧不是插帧，再提倍率只会更糊。**先看全，再下结论。**",
        "",
        "9. 你**能看**这些插件的设置（opt-status），但**改不了**。给出建议时说清「去哪个插件的面板改哪一项」，"
        "不要假装改过了。要批量改配置，建议用户用电脑上的 WorkBuddy。",
        "",
        "可用命令：",
    ]
    for cmd, desc in ACTION_CMDS:
        lines.append("- %s：%s" % (cmd, desc))
    return "\n".join(lines)


def inbox_context():
    """拼成给模型看的「最近文件」清单 + 取文件规则。收件箱为空返回空串。"""
    items = recent_inbox_items()
    if not items:
        return ""
    lines = ["## 掌机收件箱：最近收到的文件（按时间从新到旧）", ""]
    for i, it in enumerate(items, 1):
        lines.append("%d. %s  id=%s%s" % (i, it["time"], it["id"],
                                          "（已读）" if it["acked"] else ""))
        if it["text"]:
            lines.append("   用户留言：%s" % it["text"].replace("\n", " ")[:200])
        if it["files"]:
            for f in it["files"]:
                lines.append("   - %s  (%s)" % (f["path"], f["size_h"]))
        else:
            lines.append("   - （只有文字，没有附件）")
    lines += [
        "",
        "## 硬性规则（必须遵守，优先级高于其它回答习惯）",
        "1. 用户说「这个文件 / 刚才那个 / 我发的 / 附件 / 这个包 / 这个 zip / 截图 / 视频 / 安装包」"
        "这类**没有给出明确路径**的指代时，默认就是上面第 1 条（最新一条）里的文件，"
        "直接按它回答或执行，**不要反问「是哪个文件」**。",
        "2. 用户指明了类型（截图/图片/视频/压缩包/apk/deb/插件包）时，"
        "在该类型的条目里取**最新的那一个**。",
        "3. 用户给了序号（第 2 个）或文件名时，按序号/名字匹配。",
        "4. 引用文件必须原样使用上面的**绝对路径**，不要改写、不要猜、不要把 ~ 展开成别的目录。",
        "5. 只有收件箱完全为空时，才可以向用户要文件。",
        "6. 用户说「装这个 / 装一下」时，直接对上面第 1 条里的绝对路径执行 install，"
        "不要再问一遍路径。",
    ]
    return "\n".join(lines)


# 容忍模型写不规范：`>>` 少一个 `>`、`<< ACTION` 中间有空格、JSON 后面跟空格。
# 实测真的会发生（模型输出过 `<<ACTION {...}>` 单个 `>`），
# 严格只认 `>>` 会让整条动作链断掉，用户直接看到裸标记。
ACTION_RE = re.compile(r"<<\s*ACTION\s*(\{.*?\})\s*>{0,2}", re.S)
ACTION_HEAD = "<<ACTION"
# 从 ACTION_CMDS 推导，避免「说明里写了但白名单没有」这类不同步
ALLOWED_ACTIONS = {c for c, _d in ACTION_CMDS} | {"rollback"}


def _balanced_json(text, start):
    """从 text[start] 的 '{' 起做括号配平，返回 (json 片段, 结束位置)。

    用于处理「模型把 JSON 写残了」的情况：配平能捞回大部分，
    捞不回来也不能把裸标记甩给用户。
    """
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1], i + 1
    return None, start


def extract_actions(text):
    """从模型回复里摘出 <<ACTION {...}>>，返回 (去掉标记的正文, 动作列表)。

    两级解析：
    1) 正则（已容忍缺 `>`）
    2) 括号配平兜底 —— 模型写了 `<<ACTION {` 但结尾残缺时仍能救回来；
       实在解析不了就把这段标记删掉，不让用户看到裸 JSON。
    """
    text = text or ""
    acts = []

    def _take(raw):
        try:
            obj = json.loads(raw)
        except Exception:  # noqa: BLE001
            return False
        if not isinstance(obj, dict):
            return False
        cmd = str(obj.get("cmd") or "").strip()
        if cmd not in ALLOWED_ACTIONS:
            return False
        acts.append({"cmd": cmd, "arg": str(obj.get("arg") or "")})
        return True

    def _grab(m):
        _take(m.group(1))
        return ""

    clean = ACTION_RE.sub(_grab, text)

    # 第二轮：处理正则没吃掉的残缺标记
    out, i = [], 0
    while True:
        j = clean.find(ACTION_HEAD, i)
        if j < 0:
            out.append(clean[i:])
            break
        out.append(clean[i:j])
        k = clean.find("{", j)
        if k < 0 or k - j > 40:          # 标记后面没跟 JSON，整段丢掉
            nl = clean.find("\n", j)
            i = nl if nl > 0 else len(clean)
            continue
        js, end = _balanced_json(clean, k)
        if js and _take(js):
            i = end
        elif js:
            i = end                       # JSON 合法但命令不认识：静默丢弃
        else:
            nl = clean.find("\n", j)
            i = nl if nl > 0 else len(clean)
    return "".join(out).strip(), acts[:3]


CHAT_LOG = HOME / ".local/share/workbuddy-decky/chat.jsonl"
CHAT_KEEP = 200      # 2026-12-01: 500/200 -> 200/120，读的时候也少搬一倍数据
CHAT_SHOW = 120


def _chat_trim():
    """超过 CHAT_KEEP 条时裁剪，只保留最近 CHAT_SHOW 条。"""
    try:
        if not CHAT_LOG.exists():
            return
        lines = CHAT_LOG.read_text(encoding="utf-8").splitlines()
        if len(lines) <= CHAT_KEEP:
            return
        CHAT_LOG.write_text("\n".join(lines[-CHAT_SHOW:]) + "\n", encoding="utf-8")
    except OSError:
        pass


# ============================================================
#  截图：抓当前合成帧 → 存盘 → 缩略图进对话
# ============================================================
# 为什么用 gamescope 而不是另写抓屏：游戏模式的画面就是 gamescope 合成的，
# 它自带 screenshot 命令，拿到的是和 Steam 截图同一层的那一帧，
# 不需要注入按键、也不需要装 xdotool/grim 之类的东西。
#
# 落盘位置：**根目录 / 是只读的**（composefs + rpm-ostree，/ 挂的是 ro overlay），
# `/shutcut` 建不出来。改落到 /var 下 —— 同一个系统盘、root 所有、系统升级不丢。
SHOT_DIR_DEFAULT = Path("/var/shutcut")


def _shot_dir():
    """截图目录：settings.json 的 shot_dir 优先，默认 /var/shutcut。"""
    d = SHOT_DIR_DEFAULT
    try:
        v = str(load_settings().get("shot_dir") or "").strip()
        if v:
            d = Path(v).expanduser()
    except Exception:  # noqa: BLE001
        pass
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        d = HOME / "shutcut"
        d.mkdir(parents=True, exist_ok=True)
    return d


def _shot_grab(path):
    """调 gamescope 截图。返回 (ok, error)。

    坑：命令是**异步落盘**的 —— 返回码 0 不代表文件写完，
    实测立刻 ls 会「文件不存在」。必须轮询到大小不再变化才算成功。
    """
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", "/run/user/1000")
    try:
        subprocess.run(["gamescopectl", "screenshot", str(path)],
                       env=env, capture_output=True, timeout=12)
    except FileNotFoundError:
        return False, "系统里没有 gamescopectl"
    except subprocess.TimeoutExpired:
        return False, "截图命令超时"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    last = 0
    for _ in range(30):          # 最多等 6 秒
        try:
            sz = path.stat().st_size
        except OSError:
            sz = 0
        if sz and sz == last:
            return True, ""
        last = sz
        time.sleep(0.2)
    if last:
        return True, ""
    return False, "画面没返回（游戏没在跑，或 gamescope 没响应）"


def _shot_thumb(path, width=520):
    """缩略图 data URL（优先 magick，退回 convert）。失败返回空串。

    为什么要缩略图：原图 365KB，base64 进 jsonl 会让对话记录膨胀十倍；
    缩到 520px 宽只要 8KB 左右，面板里也够看清。
    """
    for exe in ("magick", "convert"):
        try:
            p = subprocess.run([exe, str(path), "-resize", "%dx" % width,
                                "-quality", "72", "jpg:-"],
                               capture_output=True, timeout=15)
            if p.returncode == 0 and p.stdout:
                return "data:image/jpeg;base64," + base64.b64encode(p.stdout).decode("ascii")
        except Exception:  # noqa: BLE001
            continue
    return ""


def screenshot_sync(note=""):
    """截一张、存 /var/shutcut/、生成缩略图。"""
    try:
        d = _shot_dir()
    except OSError as exc:
        return {"ok": False, "error": "截图目录不可用：%s" % exc}
    ts = time.strftime("%Y%m%d-%H%M%S")
    name = "shot-%s.png" % ts
    tmp = Path("/tmp/wb-shot-%s.png" % ts)
    dest = d / name
    ok, err = _shot_grab(tmp)
    if not ok:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        return {"ok": False, "error": err}
    try:
        os.replace(str(tmp), str(dest))
    except OSError:
        # 跨设备就退回复制
        import shutil
        shutil.move(str(tmp), str(dest))
    try:
        os.chmod(dest, 0o644)
    except OSError:
        pass
    size = 0
    try:
        size = dest.stat().st_size
    except OSError:
        pass
    return {"ok": True, "path": str(dest), "name": name, "size": size,
            "img": _shot_thumb(dest), "note": note}


# ---------------------------------------------------------------- 粘贴到焦点输入框
# 掌机上「复制」这条路很长，记一下踩到的东西：
#   · gamescope 没实现 wl_data_device → Wayland 剪贴板是死的（wl-copy 能设，wl-paste 永远等不到）
#   · 掌机上 Steam、Proton 游戏全是 X11 客户端 → 只能当选区持有者，走 X11 CLIPBOARD
#   · 没有 xclip/xdotool，根目录只读装不了 → ctypes 直接调 libX11 + libXtst
#   · 插件后端是 root，XWayland 拒绝 root 连 :0（Authorization required）
#     → 实际动作交给 runuser -u armada 跑 wb_paste.py
PASTE_HELPER = PLUGIN_DIR / "wb_paste.py"


def paste_to_focus(text):
    """把一段文字塞进 X11 剪贴板并给当前焦点窗口发 Ctrl+V。"""
    text = str(text or "")
    if not text.strip():
        return {"ok": False, "error": "没有内容可粘贴"}
    if not PASTE_HELPER.is_file():
        return {"ok": False, "error": "缺少 wb_paste.py（插件文件不全）"}
    env_list = [
        "DISPLAY=:0",
        "XDG_RUNTIME_DIR=/run/user/1000",
        "WAYLAND_DISPLAY=gamescope-0",
        "HOME=%s" % HOME,
        "PATH=/usr/local/bin:/usr/bin:/bin",
    ]
    cmd = []
    if os.geteuid() == 0:
        cmd += ["runuser", "-u", "armada", "--"]
    cmd += ["env"] + env_list + ["python3", str(PASTE_HELPER)]
    try:
        p = subprocess.run(cmd, input=text.encode("utf-8"),
                           capture_output=True, timeout=25)
    except FileNotFoundError:
        return {"ok": False, "error": "找不到 runuser/python3"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "粘贴超时"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
    out = (p.stdout or b"").decode("utf-8", "replace").strip()
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                break
    err = (p.stderr or b"").decode("utf-8", "replace").strip()[:160]
    return {"ok": False, "error": err or ("粘贴助手返回 %d" % p.returncode)}


REPO_SLUG = "wann1216/workbuddy-decky"
RELEASE_URL = "https://api.github.com/repos/%s/releases/latest" % REPO_SLUG


def _ver_key(v):
    """把 v1.0.10 / 4.0.0-pre1 这类版本号变成等长数字元组，便于比较。"""
    import re as _re
    nums = [int(x) for x in _re.findall(r"\d+", str(v or ""))][:4]
    while len(nums) < 4:
        nums.append(0)
    return tuple(nums)


def plugin_version():
    """本地插件版本：优先 package.json，其次 plugin.json。"""
    for name in ("package.json", "plugin.json"):
        p = PLUGIN_DIR / name
        try:
            if p.is_file():
                v = json.loads(p.read_text(encoding="utf-8")).get("version")
                if v:
                    return str(v)
        except Exception:  # noqa: BLE001
            pass
    return "?"


def latest_release_sync():
    """GitHub /releases/latest —— 只返回正式版，预发布（-pre）本来就不会被它选中。"""
    req = urllib.request.Request(RELEASE_URL, headers={"User-Agent": "workbuddy-decky"})
    with _open(req) as r:
        return json.loads(r.read().decode("utf-8"))


def check_update_sync():
    cur = plugin_version()
    try:
        d = latest_release_sync()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {"ok": False, "current": cur,
                    "error": "GitHub 上还没有发布版本（先发一个 release 才能检查）"}
        return {"ok": False, "current": cur, "error": "HTTP %d" % exc.code}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "current": cur, "error": "%s: %s" % (type(exc).__name__, exc)}
    latest = (d.get("tag_name") or "").lstrip("v") or "?"
    return {"ok": True, "current": cur, "latest": latest,
            "url": d.get("html_url", ""), "notes": (d.get("body") or "")[:400],
            "newer": latest != "?" and cur != "?" and latest != cur}


# Release 资产下载源：GitHub 直连经常被间歇阻断，按顺序都试一遍。
ASSET_MIRRORS = ("", "https://ghproxy.net/", "https://gh-proxy.com/")


def _download_asset(rel):
    """尽力把发布包的 zip 拿下来：多域名 × 直连/绕代理，任一成功即返回 bytes。"""
    asset_id, zip_url = None, ""
    for a in rel.get("assets") or []:
        if (a.get("name") or "").lower().endswith(".zip"):
            zip_url = a.get("browser_download_url") or ""
            asset_id = a.get("id")
            break
    if not zip_url:
        raise RuntimeError("最新 Release 没有 zip 附件")

    urls = []
    if asset_id:
        urls.append("https://api.github.com/repos/%s/releases/assets/%s" % (REPO_SLUG, asset_id))
    for m in ASSET_MIRRORS:
        urls.append(m + zip_url)

    last = None
    for u in urls:
        for opener in (_OPENER_NO_PROXY, _OPENER):
            try:
                headers = {"User-Agent": "workbuddy-decky"}
                if "/releases/assets/" in u:
                    headers["Accept"] = "application/octet-stream"
                req = urllib.request.Request(u, headers=headers)
                with opener.open(req, timeout=HTTP_TIMEOUT) as r:
                    blob = r.read()
                if blob:
                    logger.warning("workbuddy update downloaded from %s (%d bytes)", u, len(blob))
                    return blob
            except Exception as exc:  # noqa: BLE001
                last = exc
                logger.warning("workbuddy update download failed %s -> %s", u, exc)
    raise last or RuntimeError("所有下载源都失败")


def _take_ownership():
    """Decky 重启会把插件目录属主重置成 root，更新前用白名单里的 chown 抢回来。

    sudoers 只放行这一条精确命令（-R armada:armada <plugins 目录>），不是开放任意 root。
    """
    try:
        r = subprocess.run(
            ["sudo", "-n", "chown", "-R", "armada:armada", str(PLUGIN_DIR.parent)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25)
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def _providers_snapshot():
    """记录当前提供方配置（只记 id / active，不碰 key），用于更新后核对没被冲掉。"""
    try:
        st = load_settings()
    except Exception:  # noqa: BLE001
        return {}
    return {"active": st.get("active") or "",
            "ids": sorted((st.get("providers") or {}).keys())}


def _install_release_sync(rel):
    """下载 Release 里的 zip，只覆盖 dist/index.js、main.py、package.json、plugin.json。"""
    import io
    import shutil
    import zipfile

    cur = plugin_version()
    latest = (rel.get("tag_name") or "").lstrip("v") or "?"
    try:
        blob = _download_asset(rel)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "current": cur, "latest": latest,
                "error": "下载安装包失败（网络）：%s" % exc}

    files = {}
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            n = info.filename.replace("\\", "/")
            base = n.rsplit("/", 1)[-1]
            if n.endswith("dist/index.js") or base == "index.js":
                files["dist/index.js"] = z.read(info)
            elif base in ("main.py", "package.json", "plugin.json", "wb_paste.py"):
                files[base] = z.read(info)
    if "dist/index.js" not in files:
        return {"ok": False, "current": cur, "latest": latest,
                "error": "zip 里没有 dist/index.js，安装包结构不对"}

    before = _providers_snapshot()

    ts = time.strftime("%Y%m%d-%H%M%S")
    # 备份放到 settings 目录：插件根目录常常是 root 拥有（Decky 装的），
    # 在那边新建 .bak 会 Permission denied，不能因为备份失败就放弃更新。
    backup_dir = SETTINGS_PATH.parent / "backup" / ts
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        backup_dir = None

    written, failed = [], {}
    fixed_owner = False
    for rel_path, content in files.items():
        dst = PLUGIN_DIR / rel_path
        first_err = None
        try:
            if dst.is_file() and backup_dir is not None:
                try:
                    shutil.copy2(dst, backup_dir / rel_path.replace("/", "__"))
                except OSError as exc:
                    logger.warning("workbuddy update backup failed for %s: %s", rel_path, exc)
            dst.write_bytes(content)
            written.append(rel_path)
            continue
        except OSError as exc:
            first_err = exc

        # 权限问题（Decky 把目录重置成 root）→ 抢回属主再试一次
        if isinstance(first_err, PermissionError) and not fixed_owner:
            fixed_owner = True
            if _take_ownership():
                logger.warning("workbuddy update: took ownership back, retrying %s", rel_path)
                try:
                    dst.write_bytes(content)
                    written.append(rel_path)
                    continue
                except OSError as exc2:
                    first_err = exc2
        failed[rel_path] = str(first_err)

    # 只有前端或后端没写进去才算失败；plugin.json 之类写不进去就跳过（下次再说）
    fatal = [k for k in ("dist/index.js", "main.py") if k in failed]
    if fatal:
        return {"ok": False, "current": cur, "latest": latest,
                "error": "写入 %s 失败：%s" % (fatal[0], failed[fatal[0]]),
                "written": written, "failed": failed}
    # 只是换代码，settings.json 一个字节都没动；这里再核一遍，
    # 确认用户自己加的提供方一个都没少（少一个就把这件事写进日志和返回结果）。
    after = _providers_snapshot()
    lost = [i for i in (before.get("ids") or []) if i not in (after.get("ids") or [])]
    if lost:
        logger.warning("workbuddy update kept providers but these look missing: %s", lost)

    logger.warning("workbuddy auto update %s -> %s, wrote %s, skipped %s, providers %s",
                   cur, latest, written, list(failed), after.get("ids"))
    return {"ok": True, "current": cur, "latest": latest, "updated": bool(written),
            "written": written, "failed": failed,
            "providers_kept": after.get("ids") or [],
            "providers_lost": lost}


def auto_update_sync():
    """自动更新：开关开启时调用，检查到新版就下载覆盖（重启 Decky 后生效）。"""
    st = load_settings()
    if not st.get("auto_update"):
        return {"ok": True, "skipped": True, "current": plugin_version()}
    try:
        rel = latest_release_sync()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {"ok": False, "current": plugin_version(),
                    "error": "GitHub 上还没有发布版本"}
        return {"ok": False, "current": plugin_version(), "error": "HTTP %d" % exc.code}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "current": plugin_version(),
                "error": "%s: %s" % (type(exc).__name__, exc)}
    latest = (rel.get("tag_name") or "").lstrip("v") or "?"
    cur = plugin_version()
    # 只有「确实更新」才装，避免本地开发版被旧 Release 反向覆盖
    if latest in ("", "?") or _ver_key(latest) <= _ver_key(cur):
        return {"ok": True, "current": cur, "latest": latest, "updated": False,
                "newer": _ver_key(latest) > _ver_key(cur)}
    return _install_release_sync(rel)


KB_PATH = Path(__file__).parent / "kb" / "armada.json"
_KB = {"mtime": 0.0, "entries": None}


def _kb_load():
    """读取本机经验库（文件改了自动重载）。"""
    try:
        m = KB_PATH.stat().st_mtime
    except OSError:
        return []
    if _KB["entries"] is None or _KB["mtime"] != m:
        try:
            _KB["entries"] = json.loads(KB_PATH.read_text(encoding="utf-8")).get("entries", [])
            _KB["mtime"] = m
        except Exception:
            return []
    return _KB["entries"]


def _kb_score(entry, q):
    q = (q or "").lower().strip()
    if not q:
        return 0
    score = 0
    for k in entry.get("keywords", []):
        kl = (k or "").lower()
        if kl and (kl in q or q in kl):
            score += 10
    for w in q.split():
        if w and w in entry.get("title", "").lower():
            score += 5
        if w and w in entry.get("symptom", "").lower():
            score += 3
    return score


def kb_list_sync():
    return {"ok": True, "items": [{"id": e.get("id"), "title": e.get("title")} for e in _kb_load()]}


def kb_search_sync(query, limit=3):
    ents = _kb_load()
    ranked = sorted(((_kb_score(e, query), e) for e in ents), key=lambda x: -x[0])
    hits = [e for sc, e in ranked if sc > 0][: int(limit)]
    return {"ok": True, "items": hits, "total": len(ents), "query": query}


def kb_run_sync(eid):
    """只执行 risk=low 且 auto=true 的步骤，其余标为需人工。"""
    for e in _kb_load():
        if e.get("id") != eid:
            continue
        outs = []
        for st in e.get("steps", []):
            cmd = st.get("cmd", "")
            if st.get("risk") != "low" or not st.get("auto"):
                outs.append("需人工：" + cmd[:80])
                continue
            try:
                p = subprocess.run(["bash", "-lc", cmd], capture_output=True, text=True, timeout=60)
                body = (p.stdout or p.stderr or "").strip()[:300]
                outs.append(("✅ " if p.returncode == 0 else "❌ ") + cmd[:70] + ("\n" + body if body else ""))
            except Exception as exc:  # noqa: BLE001
                outs.append("❌ %s → %s" % (cmd[:60], exc))
        return {"ok": True, "message": "【%s】\n%s" % (e.get("title", eid), "\n".join(outs))}
    return {"ok": False, "error": "没有这条经验：%s" % eid}


class Plugin:
    async def chat_append(self, role, text, img=""):
        """追加一条对话到本地记录（role: user / assistant）。

        img：可选缩略图 data URL（截图那条用），存进 jsonl 后重开面板也能看到图。
        """
        try:
            CHAT_LOG.parent.mkdir(parents=True, exist_ok=True)
            rec = {"t": int(time.time()), "role": str(role), "text": str(text)[:4000]}
            if img:
                rec["img"] = str(img)[:200000]
            with CHAT_LOG.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            _chat_trim()
            return {"ok": True}
        except OSError as exc:
            return {"ok": False, "error": str(exc)}

    async def chat_history(self, limit=50):
        """读最近 limit 条对话（时间正序返回）。"""
        try:
            if not CHAT_LOG.exists():
                return {"ok": True, "items": []}
            lines = CHAT_LOG.read_text(encoding="utf-8").splitlines()
            out = []
            for line in lines[-int(limit):]:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
            return {"ok": True, "items": out, "total": len(lines)}
        except OSError as exc:
            return {"ok": False, "error": str(exc), "items": []}

    async def chat_clear(self):
        try:
            if CHAT_LOG.exists():
                CHAT_LOG.unlink()
            return {"ok": True}
        except OSError as exc:
            return {"ok": False, "error": str(exc)}

    async def screenshot(self):
        """截当前画面 → 存 /var/shutcut/ → 顺手记进对话。

        返回的 img 是缩略图 data URL，前端直接铺在对话气泡里；
        原图留在 /var/shutcut/，文件名带时间戳。
        """
        try:
            r = await asyncio.to_thread(screenshot_sync)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        if not r.get("ok"):
            return r
        text = "📷 截图 %s（%.0f KB）" % (r["path"], (r.get("size") or 0) / 1024.0)
        # 截图本身就是对话的一部分：存进 jsonl，重开面板还在
        await self.chat_append("user", text, r.get("img") or "")
        return {"ok": True, "path": r["path"], "name": r["name"],
                "size": r.get("size") or 0, "img": r.get("img") or "",
                "text": text, "dir": str(_shot_dir())}

    async def paste_text(self, text):
        """把一条消息粘进当前焦点输入框（关闭 QAM 之后由前端调用）。

        前端负责先收面板，否则按键会打到面板自己身上。
        """
        try:
            r = await asyncio.to_thread(paste_to_focus, text)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        return r

    async def shots_recent(self, limit=10):
        """最近的截图（面板上列文件名用）。"""
        try:
            d = _shot_dir()
        except OSError as exc:
            return {"ok": False, "error": str(exc), "items": []}
        items = []
        try:
            for f in sorted(d.glob("shot-*.png"), key=lambda p: p.stat().st_mtime,
                            reverse=True)[:int(limit)]:
                items.append({"name": f.name, "path": str(f),
                              "size": f.stat().st_size,
                              "t": int(f.stat().st_mtime)})
        except OSError:
            pass
        return {"ok": True, "dir": str(d), "items": items}

    async def chat(self, messages):
        # ---- 本地快路径：这些不需要绕模型，避免"口头答应却没执行"
        global _OL_WANT
        try:
            _last = ""
            if messages:
                _last = str(messages[-1].get("content", ""))
            _OL_WANT = _ol_want_for(_last)   # 问到网盘才拉起 OpenList
            _m = re.search(r"(?:卸载|删除|移除)\s*([A-Za-z0-9_.\-]{2,64})\s*(?:插件)?", _last)
            if _m:
                _r = await asyncio.to_thread(host_exec_sync, "uninstall", _m.group(1))
                return {"ok": True, "content": _r.get("message") or _r.get("error") or "已处理"}
            if re.search(r"(刷新|重启|重新加载).{0,6}(decky|插件栏|插件面板)", _last, re.I):
                _r = await asyncio.to_thread(host_exec_sync, "decky-refresh", "")
                _a = _r.get("after") or {}
                return {"ok": True, "content": "已刷新 Decky：%s%s" % (
                    _r.get("note") or "",
                    ("｜现在的状态：" + (_a.get("verdict") or "")) if _a else "")}
        except Exception:
            pass

        # ---- 走模型；回复里若带了 <<ACTION ...>>，执行后继续下一轮
        #
        # 思考层次（最多 3 轮）：
        #   第 1 轮：判断要不要动手 → 不动手就直接是答案（简单问答 1 轮结束）
        #   第 2 轮：看到执行结果后总结 → 一般任务到这结束
        #   第 3 轮：第 2 轮看完结果发现「还差一步」时才开始用（复杂任务）
        #
        # 为什么要有第 3 轮：两轮的旧实现里，第 2 轮的提示写死了「不要再输出 ACTION」，
        # 于是模型即便判断还需要再补一步（比如先看 opt-status 再针对性看某个游戏的
        # launch.json），那一步也只能被丢掉，最后给个半成品结论。
        # 上限仍然卡在 3：单轮 40 秒，面板又小，再往上加用户会以为卡死了。
        MAX_ROUNDS = 3
        convo = list(messages or [])
        results = []
        clean = ""
        for rnd in range(1, MAX_ROUNDS + 1):
            last = rnd == MAX_ROUNDS
            try:
                res = await asyncio.wait_for(
                    asyncio.to_thread(chat_sync, convo), timeout=CALL_TIMEOUT
                )
            except asyncio.TimeoutError:
                if rnd == 1:
                    return {"ok": False, "error": "模型响应超时（40 秒），稍后再试"}
                break  # 已经有执行结果了，下面按结果兜底汇报
            if not res.get("ok"):
                if rnd == 1:
                    return res
                break

            clean, acts = extract_actions(res.get("content") or "")
            if not acts:
                # 这一轮没有动作 = 它就是最终答复
                res["content"] = clean or res.get("content") or ""
                if results:
                    res["actions"] = results
                return res

            for a in acts:
                if str(a["cmd"]).startswith("kb-"):
                    if a["cmd"] == "kb-search":
                        _k = await asyncio.to_thread(kb_search_sync, str(a.get("arg") or ""), 3)
                        _items = _k.get("items") or []
                        _txt = []
                        for _e in _items:
                            _txt.append("· %s｜原因：%s" % (_e.get("title"), _e.get("cause", "")))
                            for _st in _e.get("steps", [])[:3]:
                                _tag = "可自动" if (_st.get("risk") == "low" and _st.get("auto")) else "需人工"
                                _txt.append("  [%s] %s" % (_tag, _st.get("cmd", "")))
                            _txt.append("  id=%s" % _e.get("id"))
                        r = {"ok": True, "message": ("\n".join(_txt) if _txt
                                                     else "经验库无匹配（共 %d 条）" % _k.get("total", 0))}
                    else:
                        r = await asyncio.to_thread(kb_run_sync, str(a.get("arg") or ""))
                    results.append({"cmd": a["cmd"], "arg": a.get("arg", ""), "result": r})
                    continue
                r = await asyncio.to_thread(host_exec_sync, a["cmd"], a.get("arg", ""))
                results.append({"cmd": a["cmd"], "arg": a.get("arg", ""), "result": r})

            if last:
                break
            convo = convo + [
                {"role": "assistant", "content": clean or "（开始执行）"},
                {"role": "user", "content": "【掌机执行结果】\n"
                 + json.dumps(results, ensure_ascii=False)[:3000]
                 + "\n请用中文简短汇报（3~6 行）。"
                   "如果还需要下一步动作才能完成，就再输出 <<ACTION>>；"
                   "如果已经够了，直接汇报，不要再输出动作。"},
            ]

        # 到轮次上限或中途失败：把已经执行的结果如实告诉用户
        # （不能出现"装完了却说超时"这种前后矛盾）
        lines = []
        for x in results:
            rr = x["result"] or {}
            lines.append("%s → %s" % (x["cmd"],
                                      rr.get("message") or rr.get("note")
                                      or rr.get("error") or "完成"))
        return {"ok": True, "content": (clean + "\n\n" if clean else "") + "\n".join(lines),
                "actions": results}

    async def kb_list(self):
        return await asyncio.to_thread(kb_list_sync)

    async def kb_search(self, query=""):
        return await asyncio.to_thread(kb_search_sync, query)

    async def kb_get(self, eid=""):
        for e in _kb_load():
            if e.get("id") == eid:
                return {"ok": True, "item": e}
        return {"ok": False, "error": "没有这条经验"}

    async def kb_run(self, eid=""):
        return await asyncio.to_thread(kb_run_sync, eid)

    async def gh_plan(self, url):
        """分析一个 GitHub 仓库的 release：类型判定 + 推荐 asset + 本地已装版本。"""
        return await asyncio.to_thread(gh_installer.plan, str(url or ""))

    async def gh_install(self, url, tag="", asset=""):
        """按 release 装/更新插件（zip 内含 plugin.json 才装），装完自动重启 Decky。"""
        return await asyncio.to_thread(gh_installer.install, str(url or ""), str(tag or ""), str(asset or ""), False)

    async def check_update(self):
        """对比 GitHub 最新 release 与本地版本。"""
        return await asyncio.to_thread(check_update_sync)

    async def get_update_pref(self):
        """读自动更新开关（存在 settings.json 的 auto_update）。"""
        st = load_settings()
        return {"ok": True, "auto": bool(st.get("auto_update")), "current": plugin_version()}

    async def set_update_pref(self, enabled):
        st = load_settings()
        st["auto_update"] = bool(enabled)
        try:
            save_settings(st)
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "auto": bool(enabled), "current": plugin_version()}

    async def auto_update_run(self):
        """开关开启时由面板触发：检查 + 有新版就下载覆盖。"""
        return await asyncio.to_thread(auto_update_sync)

    async def get_status(self):
        try:
            return await asyncio.to_thread(status_sync)
        except Exception as exc:  # noqa: BLE001
            return {"configured": False, "error": str(exc), "providers": []}

    async def get_providers(self):
        return await self.get_status()

    async def set_active_provider(self, pid):
        try:
            return await asyncio.to_thread(set_active_sync, pid)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    async def add_provider(self, name, base_url, model, api_key):
        try:
            return await asyncio.to_thread(add_provider_sync, name, base_url, model, api_key)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    async def remove_provider(self, pid):
        try:
            return await asyncio.to_thread(remove_provider_sync, pid)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    async def library(self, limit=12):
        """本机下载 + 网盘内容（给面板列表用，和模型看到的是同一份数据）。"""
        try:
            return library_sync(limit)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc), "downloads": [], "disks": []}

    async def inbox_recent(self, limit=5):
        """最近收到的文件（只列文件本身，按时间倒序）。"""
        root = HOME / "WorkBuddy-inbox"
        out = []
        try:
            if root.is_dir():
                dirs = sorted([d for d in root.iterdir() if d.is_dir()],
                              key=lambda p: p.stat().st_mtime, reverse=True)
                skip = {"item.json", "install-result.json", "message.txt"}
                for d in dirs:
                    for f in sorted(d.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
                        if f.is_file() and f.name not in skip:
                            out.append({"name": f.name,
                                        "t": int(f.stat().st_mtime),
                                        "size": f.stat().st_size})
                        if len(out) >= int(limit):
                            break
                    if len(out) >= int(limit):
                        break
        except OSError:
            pass
        return {"ok": True, "items": out}

    async def inbox_info(self):
        return await asyncio.to_thread(inbox_info_sync)

    async def inbox_poll(self):
        return await asyncio.to_thread(inbox_poll_sync)

    async def inbox_ack(self, item_id):
        return await asyncio.to_thread(inbox_ack_sync, item_id)

    async def host_jobs(self):
        return await asyncio.to_thread(host_jobs_sync)

    async def host_rollback(self, job_id):
        return await asyncio.to_thread(host_rollback_sync, job_id)

    async def host_exec(self, cmd, arg=""):
        return await asyncio.to_thread(host_exec_sync, cmd, arg)

    async def recent_files(self, limit=8):
        """面板用：最近收到的文件（第一条就是「默认文件」）。"""
        try:
            items = recent_inbox_items(limit)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc), "items": []}
        pinned = None
        for it in items:
            if it["files"]:
                pinned = {"id": it["id"], "time": it["time"],
                          "name": it["files"][0]["name"],
                          "path": it["files"][0]["path"],
                          "count": len(it["files"]),
                          "text": it["text"]}
                break
        return {"ok": True, "items": items, "pinned": pinned}

    async def storage_report(self):
        """各目录占用（不删东西）。"""
        return await asyncio.to_thread(storage_report)

    async def storage_clean(self):
        """按保留策略清一次，返回释放字节数与清单。"""
        return await asyncio.to_thread(_gc)

    async def _unload(self):
        return True
