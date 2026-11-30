#!/usr/bin/env python3
"""workbuddy 流式上传服务：边收边写盘，内存恒定 1MB，不吃 base64。

用法：
    POST /u/<token>?name=xxx.zip&text=说明
    body 直接是文件字节（Content-Type: application/octet-stream）

设计要点：
- 单个连接一个线程，读 1MB 缓冲立即写盘，30GB 也不占内存
- 写盘用 .part 临时文件，收完再改名，避免半截文件被当成完整文件
"""
import json
import os
import re
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

INBOX = Path.home() / "WorkBuddy-inbox"
TOKEN_FILE = Path.home() / ".config" / "wb-inbox" / "token"
PORT = 8791
CHUNK = 1024 * 1024
IDLE_EXIT = 600          # 闲置多少秒后自动退出，省内存
LAST_HIT = [time.time()] if False else [0]


def load_token():
    try:
        return TOKEN_FILE.read_text().strip()
    except OSError:
        return ""


def safe_name(name):
    name = os.path.basename(str(name or "")).strip()
    name = re.sub(r"[^\w.\-+()\u4e00-\u9fff ]+", "_", name)
    return name[:180] or "file.bin"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _touch(self):
        LAST_HIT[0] = time.time()
    token = ""

    def log_message(self, *a):
        pass

    def _cors(self):
        # 页面在 8790，上传在 8791，属跨源，必须显式放行
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._touch()
        u = urllib.parse.urlparse(self.path)
        if u.path.endswith("/stat"):
            q = urllib.parse.parse_qs(u.query)
            nm = safe_name((q.get("name") or [""])[0])
            dd = (q.get("dir") or [""])[0]
            have = 0
            found_dir = dd
            if nm:
                if dd:
                    pp = INBOX / dd / (nm + ".part")
                    try:
                        have = pp.stat().st_size if pp.exists() else 0
                    except OSError:
                        have = 0
                else:
                    # 没给 dir（比如换了浏览器、清了缓存）：全盘找同名 .part
                    best = None
                    for p in INBOX.glob("*/" + nm + ".part"):
                        try:
                            t = p.stat().st_mtime
                        except OSError:
                            continue
                        if best is None or t > best[0]:
                            best = (t, p)
                    if best:
                        found_dir = best[1].parent.name
                        try:
                            have = best[1].stat().st_size
                        except OSError:
                            have = 0
            self._json(200, {"ok": True, "have": have, "dir": found_dir})
            return

        if u.path.endswith("/health"):
            self._json(200, {"ok": True, "port": PORT})
            return
        self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        self._touch()
        u = urllib.parse.urlparse(self.path)
        parts = [p for p in u.path.split("/") if p]
        if len(parts) < 2 or parts[0] != "u" or parts[1] != self.token:
            self._json(403, {"ok": False, "error": "token 不对"})
            return
        q = urllib.parse.parse_qs(u.query)
        name = safe_name((q.get("name") or ["file.bin"])[0])
        text = (q.get("text") or [""])[0]
        length = int(self.headers.get("Content-Length") or 0)
        offset = int((q.get("offset") or ["0"])[0])
        final = (q.get("final") or ["1"])[0] not in ("0", "false", "")
        want_dir = (q.get("dir") or [""])[0]

        if want_dir:
            # 断点续传：沿用调用方给的目录，同一文件的多段写进同一个 .part
            if not re.fullmatch(r"[0-9A-Za-z_.-]{1,40}", want_dir):
                self._json(400, {"ok": False, "error": "dir 不合法"})
                return
            d = INBOX / want_dir
            if not d.is_dir():
                d.mkdir(parents=True, exist_ok=True)
        else:
            ts = time.strftime("%Y%m%d-%H%M%S")
            d = INBOX / ts
            n = 1
            while d.exists():
                d = INBOX / ("%s-%d" % (ts, n))
                n += 1
            try:
                d.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                self._json(500, {"ok": False, "error": "建目录失败：%s" % exc})
                return

        part = d / (name + ".part")
        have = part.stat().st_size if part.exists() else 0
        if offset != have:
            self._json(409, {"ok": False, "error": "偏移不符，应从 %d 继续" % have,
                             "have": have})
            return

        got = 0
        try:
            with part.open("ab" if offset else "wb") as f:
                remain = length
                while remain > 0:
                    buf = self.rfile.read(min(CHUNK, remain))
                    if not buf:
                        break
                    f.write(buf)
                    got += len(buf)
                    remain -= len(buf)
        except Exception as exc:  # noqa: BLE001
            part.unlink(missing_ok=True)
            self._json(500, {"ok": False, "error": "写入失败：%s" % exc})
            return

        if length and got != length:
            self._json(400, {"ok": False, "error": "只收到 %d/%d 字节，可继续传" % (got, length),
                             "have": offset + got})
            return

        if not final:
            self._json(200, {"ok": True, "partial": True, "have": offset + got, "dir": d.name})
            return

        final_path = d / name
        try:
            part.rename(final_path)
        except OSError as exc:
            self._json(500, {"ok": False, "error": "改名失败：%s" % exc})
            return

        if text:
            (d / "message.txt").write_text(text, encoding="utf-8")
        meta = {"id": d.name, "dir": str(d), "text": text, "files": [name],
                "ts": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(d.stat().st_mtime)),
                "acked": False}
        (d / "item.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        self._json(200, {"ok": True, "dir": str(d), "name": name, "bytes": got})


def main():
    Handler.token = load_token()
    if not Handler.token:
        print("没有找到 token：%s" % TOKEN_FILE, file=sys.stderr)
        return 1
    import threading

    def watchdog():
        LAST_HIT[0] = time.time()
        while True:
            time.sleep(30)
            if time.time() - LAST_HIT[0] > IDLE_EXIT:
                os._exit(0)     # 闲置退出，下次由页面唤醒

    threading.Thread(target=watchdog, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    srv.daemon_threads = True
    print("stream upload on :%d" % PORT, file=sys.stderr, flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
