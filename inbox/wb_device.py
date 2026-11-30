#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WorkBuddy 本地运维端口（wb-device）

本机的一个轻量 JSON-RPC 端口，给运维脚本用：
在后台跑一个小服务，暴露 执行命令 / 读写文件 / 上传下载 / 截屏 等操作，
调用方只需 HTTP + Bearer 令牌，不依赖 SSH。

用途仅限本机运维，不涉及任何账户或云端识别。

只依赖 Python 标准库。
    WB_DEVICE_PORT   监听端口，默认 8765
    WB_DEVICE_BIND   绑定地址，默认 0.0.0.0（仅建议内网）
    WB_DEVICE_TOKEN  指定访问令牌；不给就自动生成并保存在 ~/.config/wb-device/token

接口：
    POST /mcp       JSON-RPC 2.0 over HTTP
    GET  /healthz   健康检查（不需要令牌）
    GET  /          人看的说明页
"""
import base64
import json
import mimetypes
import os
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

VERSION = "1.0.0"
SERVER_NAME = "workbuddy-ops"
PROTO_DEFAULT = "2024-11-05"

PORT = int(os.environ.get("WB_DEVICE_PORT", "8765"))
BIND = os.environ.get("WB_DEVICE_BIND", "0.0.0.0")
HOME = Path.home()
STATE_DIR = HOME / ".config" / "wb-device"
TOKEN_FILE = STATE_DIR / "token"

MAX_BODY = 32 * 1024 * 1024      # 单次请求上限（上传文件）
MAX_READ = 16 * 1024 * 1024      # 单次读取上限
MAX_OUT = 64 * 1024              # 命令输出回传上限
CALL_LOG = STATE_DIR / "calls.log"


def load_token():
    env = os.environ.get("WB_DEVICE_TOKEN")
    if env:
        return env.strip()
    try:
        tok = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if tok:
            return tok
    except OSError:
        pass
    tok = base64.urlsafe_b64encode(os.urandom(24)).decode().rstrip("=")
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(tok, encoding="utf-8")
    try:
        TOKEN_FILE.chmod(0o600)
    except OSError:
        pass
    return tok


TOKEN = load_token()


def log_call(name, ok, detail=""):
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        line = "%s\t%s\t%s\t%s\n" % (
            time.strftime("%Y-%m-%d %H:%M:%S"), "OK" if ok else "ERR", name, detail[:200])
        with CALL_LOG.open("a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass


# ---------------------------------------------------------------- 系统信息

def _read(path, default=""):
    try:
        return Path(path).read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return default


def _lan_ip():
    """取真正能在局域网里被访问到的地址（避开 127.*、TUN 假地址 198.18.*）。"""
    best = ""
    try:
        import fcntl
        import struct
        for _idx, name in socket.if_nameindex():
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                packed = struct.pack("256s", name[:15].encode())
                ip = socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x8915, packed)[20:24])
            except OSError:
                ip = ""
            finally:
                s.close()
            if not ip or ip.startswith("127."):
                continue
            if ip.startswith(("192.168.", "10.", "172.16.", "172.17.", "172.18.", "172.19.",
                              "172.2", "172.30.", "172.31.")):
                return ip
            if not best and not ip.startswith(("198.18.", "198.19.", "169.254.")):
                best = ip
    except Exception:  # noqa: BLE001
        pass
    if best:
        return best
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        best = s.getsockname()[0]
        s.close()
    except OSError:
        pass
    return best


def device_snapshot():
    # 不返回具体型号/设备名：这里只是本机运维信息，没必要暴露机器身份
    ip = _lan_ip()
    mem = {}
    for line in _read("/proc/meminfo").splitlines():
        k, _, v = line.partition(":")
        if k in ("MemTotal", "MemAvailable"):
            mem[k] = int(v.split()[0]) // 1024
    try:
        du = shutil.disk_usage(str(HOME))
        disk = {"total_gb": round(du.total / 2**30, 1), "free_gb": round(du.free / 2**30, 1)}
    except OSError:
        disk = {}
    bat = {}
    for p in Path("/sys/class/power_supply").glob("BAT*"):
        bat = {"capacity": _read(p / "capacity"), "status": _read(p / "status")}
        break
    return {
        "name": socket.gethostname(),
        "arch": platform.machine(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "user": HOME.name,
        "ip": ip,
        "port": PORT,
        "uptime_hours": round(float(_read("/proc/uptime", "0").split()[0] or 0) / 3600, 1),
        "memory_mb": mem,
        "disk": disk,
        "battery": bat,
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


# ---------------------------------------------------------------- 工具实现

def t_info(args):
    return json.dumps(device_snapshot(), ensure_ascii=False, indent=1), False


def t_run(args):
    cmd = str(args.get("command") or "").strip()
    if not cmd:
        return "command 不能为空", True
    cwd = str(args.get("cwd") or "").strip() or str(HOME)
    timeout = args.get("timeout", 60)
    try:
        timeout = max(1, min(int(timeout), 600))
    except (TypeError, ValueError):
        timeout = 60
    started = time.time()
    try:
        p = subprocess.run(["/bin/bash", "-lc", cmd], cwd=cwd, timeout=timeout,
                           capture_output=True, text=True, errors="replace")
        out, err, rc = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = "命令超时（%ss）被终止" % timeout
        rc = -1
    except Exception as e:  # noqa: BLE001
        return "执行失败：%s: %s" % (type(e).__name__, e), True
    trim = lambda s: s if len(s) <= MAX_OUT else s[:MAX_OUT] + "\n…（已截断，共 %d 字节）" % len(s)
    payload = {"returncode": rc, "cwd": cwd, "seconds": round(time.time() - started, 2),
               "stdout": trim(out), "stderr": trim(err)}
    ok = rc == 0
    log_call("run_command", ok, "%s (rc=%s)" % (cmd[:80], rc))
    return json.dumps(payload, ensure_ascii=False, indent=1), not ok and rc not in (0,)


def _p(path):
    p = Path(str(path or "")).expanduser()
    if not p.is_absolute():
        p = HOME / p
    return p


def t_ls(args):
    p = _p(args.get("path") or "~")
    if not p.exists():
        return "路径不存在：%s" % p, True
    if p.is_file():
        st = p.stat()
        return json.dumps({"path": str(p), "type": "file", "size": st.st_size,
                           "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))},
                          ensure_ascii=False, indent=1), False
    items = []
    try:
        for c in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:500]:
            try:
                st = c.stat()
                items.append({"name": c.name, "type": "dir" if c.is_dir() else "file",
                              "size": st.st_size,
                              "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))})
            except OSError:
                continue
    except OSError as e:
        return "读取目录失败：%s" % e, True
    return json.dumps({"path": str(p), "count": len(items), "items": items},
                      ensure_ascii=False, indent=1), False


def t_read(args):
    p = _p(args.get("path"))
    if not p.is_file():
        return "文件不存在：%s" % p, True
    size = p.stat().st_size
    if size > MAX_READ and str(args.get("encoding") or "text") != "base64":
        return "文件太大（%d 字节）> %d，请用 base64 分块下载" % (size, MAX_READ), True
    data = p.read_bytes()
    enc = str(args.get("encoding") or "text").lower()
    if enc == "base64":
        return json.dumps({"path": str(p), "size": size,
                           "mime": mimetypes.guess_type(p.name)[0] or "application/octet-stream",
                           "base64": base64.b64encode(data).decode()}, ensure_ascii=False), False
    text = data.decode(str(args.get("charset") or "utf-8"), "replace")
    limit = int(args.get("max_bytes") or 200000)
    truncated = False
    if len(text.encode("utf-8")) > limit:
        text = text.encode("utf-8")[:limit].decode("utf-8", "ignore")
        truncated = True
    return json.dumps({"path": str(p), "size": size, "truncated": truncated, "content": text},
                      ensure_ascii=False, indent=1), False


def t_write(args):
    p = _p(args.get("path"))
    if not p.name:
        return "path 不能为空", True
    p.parent.mkdir(parents=True, exist_ok=True)
    enc = str(args.get("encoding") or "text").lower()
    try:
        if enc == "base64":
            raw = base64.b64decode(str(args.get("content") or ""))
            if len(raw) > MAX_BODY:
                return "内容过大（%d 字节）" % len(raw), True
            with p.open("ab" if args.get("append") else "wb") as f:
                f.write(raw)
            n = len(raw)
        else:
            text = str(args.get("content") or "")
            with p.open("a" if args.get("append") else "w", encoding="utf-8") as f:
                f.write(text)
            n = len(text.encode("utf-8"))
    except Exception as e:  # noqa: BLE001
        return "写入失败：%s: %s" % (type(e).__name__, e), True
    log_call("write_file", True, "%s (%d bytes)" % (p, n))
    return json.dumps({"ok": True, "path": str(p), "bytes": n}, ensure_ascii=False), False


def t_shot(args):
    """截图：Wayland 用 grim，X11 用 import；都没有就报清楚。"""
    out = "/tmp/wb-device-shot.png"
    tries = []
    env = dict(os.environ)
    if env.get("WAYLAND_DISPLAY") and shutil.which("grim"):
        tries.append(["grim", str(args.get("output") or out)])
    if env.get("DISPLAY") and shutil.which("import"):
        tries.append(["import", "-window", "root", str(args.get("output") or out)])
    if shutil.which("grim"):
        tries.append(["grim", str(args.get("output") or out)])
    for cmd in tries:
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=20)
            if r.returncode == 0 and Path(cmd[-1]).is_file():
                data = Path(cmd[-1]).read_bytes()
                Path(cmd[-1]).unlink(missing_ok=True)
                return [{"type": "image", "data": base64.b64encode(data).decode(),
                         "mimeType": "image/png"}], False
        except Exception:  # noqa: BLE001
            continue
    return ("当前拿不到屏幕画面（gamescope 下一般需要 pipewire/xdg-desktop-portal 截图权限，"
            "或没装 grim）。可以改用 run_command 执行特定工具截图。"), True


TOOLS = [
    {
        "name": "info",
        "description": "读取本机信息：系统、IP、运行时长、内存、磁盘。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "run_command",
        "description": "在本机执行 shell 命令（/bin/bash -lc），返回 returncode / stdout / stderr。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "要执行的命令，支持管道与重定向"},
                "cwd": {"type": "string", "description": "工作目录，默认用户主目录"},
                "timeout": {"type": "integer", "description": "超时秒数，默认 60，最大 600"},
            },
            "required": ["command"],
        },
    },
    {
        "name": "list_dir",
        "description": "列目录内容（名称/类型/大小/修改时间），最多 500 项。",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "目录或文件路径，支持 ~"}},
            "required": ["path"],
        },
    },
    {
        "name": "read_file",
        "description": "读文本文件（默认 UTF-8，可截断）；encoding=base64 时返回原文用于下载大文件。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "max_bytes": {"type": "integer", "description": "文本模式下的截断字节数，默认 200000"},
                "encoding": {"type": "string", "enum": ["text", "base64"], "description": "默认 text"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "写文件（自动建目录）；encoding=base64 可传二进制/上传文件；append=true 追加。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
                "encoding": {"type": "string", "enum": ["text", "base64"], "description": "默认 text"},
                "append": {"type": "boolean", "description": "是否追加，默认覆盖"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "upload_file",
        "description": "上传文件到本机：content 传 base64 内容，path 传目标绝对路径。",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string", "description": "base64"}},
            "required": ["path", "content"],
        },
    },
    {
        "name": "download_file",
        "description": "从这台设备下载文件：返回 base64 原文（≤16MB）与大小、MIME。",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "screenshot",
        "description": "截取当前屏幕（Wayland/gamescope 可能需要授权，失败会说明原因）。",
        "inputSchema": {"type": "object", "properties": {"output": {"type": "string"}}},
    },
]

HANDLERS = {
    "info": lambda a: t_info(a),
    "run_command": t_run,
    "list_dir": t_ls,
    "read_file": t_read,
    "write_file": t_write,
    "upload_file": lambda a: t_write(dict(a, encoding="base64")),
    "download_file": lambda a: t_read(dict(a, encoding="base64")),
    "screenshot": t_shot,
}


def call_tool(name, args):
    fn = HANDLERS.get(name)
    if not fn:
        return [{"type": "text", "text": "没有这个工具：%s" % name}], True
    try:
        out, is_err = fn(args or {})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        log_call(name, False, repr(e))
        return [{"type": "text", "text": "工具执行异常：%s: %s" % (type(e).__name__, e)}], True
    if isinstance(out, list):
        return out, bool(is_err)
    return [{"type": "text", "text": out}], bool(is_err)


# ---------------------------------------------------------------- JSON-RPC

def rpc_one(msg):
    """处理单条 JSON-RPC 消息；通知返回 None。"""
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    is_note = "id" not in msg

    if method == "initialize":
        proto = params.get("protocolVersion") or PROTO_DEFAULT
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": proto,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": VERSION},
            "instructions": ("这是本机运维端口。run 可执行任意 shell；"
                             "upload_file/download_file 传文件；read_file/write_file 读写文本。"),
        }}
    if method in ("notifications/initialized", "notifications/cancelled", "initialized"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        content, is_err = call_tool(name, args)
        return {"jsonrpc": "2.0", "id": mid,
                "result": {"content": content, "isError": is_err}}
    if method in ("resources/list", "prompts/list"):
        key = "resources" if method.startswith("resources") else "prompts"
        return {"jsonrpc": "2.0", "id": mid, "result": {key: []}}
    if is_note:
        return None
    return {"jsonrpc": "2.0", "id": mid,
            "error": {"code": -32601, "message": "Method not found: %s" % method}}


def _client_allowed(addr):
    """默认只接受内网/回环来源，避免把 shell 挂到公网上。"""
    if os.environ.get("WB_DEVICE_ALLOW_PUBLIC") == "1":
        return True
    ip = (addr or "").split("::ffff:")[-1]
    try:
        import ipaddress
        a = ipaddress.ip_address(ip)
        return a.is_private or a.is_loopback
    except ValueError:
        return False


DEVICE_PAGE = """<!doctype html><html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="light">
<meta name="theme-color" content="#ffffff">
<title>WorkBuddy 运维端口</title>
<style>
:root{color-scheme:light;--ink:#1d1d1f;--sub:#6e6e73;--faint:#86868b;
      --hair:#e8e8ed;--fill:#f5f5f7;--blue:#0071e3}
*{box-sizing:border-box}
html,body{background:#fff}
body{margin:0;padding:max(26px,env(safe-area-inset-top)) 20px 40px;color:var(--ink);
  font:400 17px/1.47 -apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",
       "PingFang SC","Hiragino Sans GB","Microsoft YaHei",system-ui,sans-serif;
  -webkit-font-smoothing:antialiased;-webkit-text-size-adjust:100%%}
.wrap{max-width:560px;margin:0 auto}
.eyebrow{margin:0 0 10px;font-size:12px;font-weight:600;letter-spacing:.085em;
         text-transform:uppercase;color:var(--faint)}
h1{margin:0 0 8px;font-size:34px;line-height:1.12;font-weight:700;letter-spacing:-.022em}
.sub{margin:0 0 22px;font-size:15px;color:var(--sub)}
.card{padding:20px;border:1px solid var(--hair);border-radius:18px}
.row{padding:14px 0;border-bottom:1px solid var(--hair)}
.row:last-child{border-bottom:0;padding-bottom:0}
.row:first-child{padding-top:0}
.k{font-size:13px;color:var(--faint);margin-bottom:4px}
.v{font-size:15px;word-break:break-all}
code{font-family:"SF Mono",ui-monospace,Menlo,Consolas,monospace;
     font-size:13.5px;background:var(--fill);padding:2px 7px;border-radius:6px;color:var(--ink)}
.tags{margin-top:6px;font-size:14px;line-height:1.6;color:var(--sub)}
.dot{display:inline-block;width:7px;height:7px;border-radius:50%%;background:#34c759;
     margin-right:7px;vertical-align:middle}
.foot{margin:22px 0 0;font-size:12px;line-height:1.6;color:var(--faint)}
@media (min-width:700px){body{padding:56px 24px 72px}h1{font-size:40px}
  .wrap{max-width:600px}.foot{text-align:center}}
</style>
</head>
<body>
<main class="wrap">
  <p class="eyebrow">WorkBuddy</p>
  <h1>运维端口</h1>
  <p class="sub"><span class="dot"></span>服务运行中 · %s</p>
  <section class="card">
    <div class="row">
      <div class="k">接口地址</div>
      <div class="v"><code>http://%s:%d/mcp</code></div>
      <div class="tags">POST，需 Bearer 令牌</div>
    </div>
    <div class="row">
      <div class="k">可用工具</div>
      <div class="tags">run_command · list_dir · read_file · write_file ·
        up · down · shot · info</div>
    </div>
    <div class="row">
      <div class="k">令牌</div>
      <div class="v"><code>~/.config/wb-device/token</code></div>
    </div>
  </section>
  <p class="foot">这个端口只在局域网里提供接口，不需要时停掉 wb-device 服务即可。</p>
</main>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "wb-device/" + VERSION
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % a))

    def setup(self):
        # 每个连接进来都算「有活干」，推迟空闲退出
        super().setup()
        try:
            _touch()
        except NameError:      # 未启用空闲退出时 _touch 还不存在
            pass

    # ---- 工具方法
    def _json(self, code, obj, extra=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # 客户端提前断开是常态（手机切页面、脚本超时），
            # 让它冒到 socketserver 只会刷 30 行堆栈，掩盖真正的错误。
            self.close_connection = True

    def handle_one_request(self):
        """同样吃掉「客户端跑了」这一类异常。

        socketserver 默认会把 BrokenPipe/ConnectionReset 打成完整 traceback，
        而这两种在局域网 + 手机端场景下几乎每分钟都会发生一次。
        """
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _authed(self):
        tok = ""
        h = self.headers.get("Authorization") or ""
        if h.lower().startswith("bearer "):
            tok = h[7:].strip()
        if not tok:
            tok = (self.headers.get("X-WB-Token") or "").strip()
        if not tok:
            tok = (parse_qs(urlparse(self.path).query).get("token") or [""])[0]
        return tok == TOKEN

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/healthz":
            self._json(200, {"ok": True, "name": SERVER_NAME, "version": VERSION,
                             "host": socket.gethostname(), "time": time.strftime("%Y-%m-%d %H:%M:%S")})
            return
        if path == "/mcp":
            self.send_response(405)
            self.send_header("Allow", "POST")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/":
            _host = socket.gethostname()
            html = DEVICE_PAGE % (_host, _host, PORT)
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/mcp":
            self._json(404, {"ok": False, "error": "not found"})
            return
        if not _client_allowed(self.client_address[0]):
            self._json(403, {"ok": False, "error": "only private network allowed"})
            return
        if not self._authed():
            self._json(401, {"ok": False, "error": "unauthorized"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            self._json(400, {"ok": False, "error": "empty body"})
            return
        if n > MAX_BODY:
            self._json(413, {"ok": False, "error": "body too large"})
            return
        raw = self.rfile.read(n)
        try:
            msg = json.loads(raw.decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            self._json(400, {"jsonrpc": "2.0", "id": None,
                             "error": {"code": -32700, "message": "Parse error: %s" % e}})
            return

        if isinstance(msg, list):
            out = [r for r in (rpc_one(m) for m in msg) if r is not None]
            if not out:
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self._json(200, out, {"Mcp-Session-Id": "wb-device"})
            return

        resp = rpc_one(msg)
        if resp is None:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._json(200, resp, {"Mcp-Session-Id": "wb-device"})


# 空闲多久自动退出（秒）。0 = 不退出。
# 由 systemd socket 持有端口，进程退出后下一次连接会自动把它拉起来，
# 所以平时不占内存，用的时候才起。
IDLE_EXIT = int(os.environ.get("WB_DEVICE_IDLE_EXIT", "0") or 0)
LAST_HIT = [time.time()]


def _touch():
    LAST_HIT[0] = time.time()


def _idle_watch(srv):
    """空闲超时就退出：端口由 systemd socket 留着，下次连接自动复活。"""
    while True:
        time.sleep(min(30, max(5, IDLE_EXIT // 3)))
        if time.time() - LAST_HIT[0] < IDLE_EXIT:
            continue
        # 数一下当前活跃的处理线程，别把正在跑的请求掐掉
        busy = [t for t in threading.enumerate()
                if t is not threading.current_thread() and t.is_alive()
                and t.name.startswith("Thread-")]
        if busy:
            LAST_HIT[0] = time.time()
            continue
        print("[wb-device] 空闲 %ds，退出（端口仍由 systemd socket 持有）" % IDLE_EXIT, flush=True)
        os._exit(0)


def _listen_socket_from_systemd():
    """systemd socket activation：从 LISTEN_FDS 拿已 bind 好的 fd。"""
    try:
        n = int(os.environ.get("LISTEN_FDS") or 0)
    except ValueError:
        n = 0
    if n < 1:
        return None
    fd = 3  # systemd 固定从 3 开始传
    try:
        sock = socket.socket(fileno=fd)
        # 这个 fd 是 systemd 传的，别让 GC close 掉两次；dup 一份自己管
        owned = socket.fromfd(sock.fileno(), socket.AF_INET, socket.SOCK_STREAM)
        return owned
    except OSError as exc:
        print("[wb-device] socket activation 取 fd 失败：%s（退回自己 bind）" % exc, flush=True)
        return None


def main():
    listen_sock = _listen_socket_from_systemd()
    if listen_sock is not None:
        srv = ThreadingHTTPServer((BIND, PORT), Handler, bind_and_activate=False)
        srv.socket.close()
        srv.socket = listen_sock
        srv.server_address = listen_sock.getsockname()
        srv.daemon_threads = True
        via = "systemd socket"
    else:
        srv = ThreadingHTTPServer((BIND, PORT), Handler)
        srv.daemon_threads = True
        via = "自己 bind"
    info = device_snapshot()
    print("[wb-device] 监听 %s:%d（%s）" % (BIND, PORT, via), flush=True)
    print("[wb-device] 令牌见 ~/.config/wb-device/token", flush=True)
    print("[wb-device] 接口：POST http://%s:%d/mcp" % (info.get("ip") or "127.0.0.1", PORT), flush=True)
    if IDLE_EXIT > 0:
        threading.Thread(target=_idle_watch, args=(srv,), daemon=True).start()
        print("[wb-device] 空闲 %ds 自动退出" % IDLE_EXIT, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
