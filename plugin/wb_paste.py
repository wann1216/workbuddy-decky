#!/usr/bin/env python3
"""把 stdin 的文字送进掌机的 X11 剪贴板，并给焦点窗口发一次 Ctrl+V。

为什么不用 wl-copy：gamescope 没实现 wl_data_device，Wayland 侧剪贴板是死的
（wl-copy 能跑，但 wl-paste 永远等不到数据）。掌机上所有东西（Steam、Proton 游戏）
都是 X11 客户端，所以必须在 X11 侧当选区持有者。

为什么不用 xclip/xdotool：机器上没有，根目录只读也装不了，只能用 ctypes 调 libX11。

模式：
  默认        读 stdin → 起常驻服务持有 CLIPBOARD → 发 Ctrl+V → 退出
  --serve     常驻服务本体（默认模式自己拉起它，不给人用）
  --clipboard-only  只设剪贴板，不按键
  --selftest  设完自己回读一遍，校验数据完整
  --read      只读当前 CLIPBOARD（排错用）
"""
import ctypes
import json
import os
import select
import subprocess
import sys
import time

libX11 = ctypes.CDLL("libX11.so.6")

c_void_p, c_ulong, c_int, c_uint, c_char_p = (
    ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_uint, ctypes.c_char_p)

libX11.XOpenDisplay.restype = c_void_p
libX11.XOpenDisplay.argtypes = [c_char_p]
libX11.XDefaultRootWindow.restype = c_ulong
libX11.XDefaultRootWindow.argtypes = [c_void_p]
libX11.XInternAtom.restype = c_ulong
libX11.XInternAtom.argtypes = [c_void_p, c_char_p, c_int]
libX11.XCreateSimpleWindow.restype = c_ulong
libX11.XCreateSimpleWindow.argtypes = [c_void_p, c_ulong, c_int, c_int, c_uint,
                                       c_uint, c_uint, c_ulong, c_ulong]
libX11.XSetSelectionOwner.argtypes = [c_void_p, c_ulong, c_ulong, c_ulong]
libX11.XGetSelectionOwner.restype = c_ulong
libX11.XGetSelectionOwner.argtypes = [c_void_p, c_ulong]
libX11.XNextEvent.argtypes = [c_void_p, c_void_p]
libX11.XPending.argtypes = [c_void_p]
libX11.XSendEvent.argtypes = [c_void_p, c_ulong, c_int, c_ulong, c_void_p]
libX11.XFlush.argtypes = [c_void_p]
libX11.XSync.argtypes = [c_void_p, c_int]
libX11.XConnectionNumber.argtypes = [c_void_p]
libX11.XConnectionNumber.restype = c_int
libX11.XChangeProperty.argtypes = [c_void_p, c_ulong, c_ulong, c_ulong, c_int,
                                   c_int, c_void_p, c_int]
libX11.XGetWindowProperty.argtypes = [
    c_void_p, c_ulong, c_ulong, c_ulong, c_ulong, c_int, c_ulong,
    ctypes.POINTER(c_ulong), ctypes.POINTER(c_int), ctypes.POINTER(c_ulong),
    ctypes.POINTER(c_ulong), ctypes.POINTER(c_void_p)]
libX11.XStringToKeysym.restype = c_ulong
libX11.XStringToKeysym.argtypes = [c_char_p]
libX11.XKeysymToKeycode.restype = ctypes.c_ubyte
libX11.XKeysymToKeycode.argtypes = [c_void_p, c_ulong]

EV_SIZE = 192          # sizeof(XEvent) on x86_64
SELECTION_NOTIFY = 31
SELECTION_REQUEST = 30
SELECTION_CLEAR = 29
XA_ATOM = 4
PROP_MODE_REPLACE = 0
SERVE_TIMEOUT = 180    # 持有选区的秒数，够任何粘贴用


class SelRequest(ctypes.Structure):
    _fields_ = [("type", c_int), ("serial", c_ulong), ("send_event", c_int),
                ("display", c_void_p), ("owner", c_ulong), ("requestor", c_ulong),
                ("selection", c_ulong), ("target", c_ulong), ("property", c_ulong),
                ("time", c_ulong)]


class SelNotify(ctypes.Structure):
    _fields_ = [("type", c_int), ("serial", c_ulong), ("send_event", c_int),
                ("display", c_void_p), ("requestor", c_ulong), ("selection", c_ulong),
                ("target", c_ulong), ("property", c_ulong), ("time", c_ulong)]


def open_display(display=":0"):
    d = libX11.XOpenDisplay(display.encode())
    if not d:
        raise RuntimeError("打不开 X display %s（需以 armada 身份运行）" % display)
    return d


def atom(d, name):
    return libX11.XInternAtom(d, name.encode(), 0)


def make_window(d):
    root = libX11.XDefaultRootWindow(d)
    return libX11.XCreateSimpleWindow(d, root, 0, 0, 1, 1, 0, 0, 0)


def serve(d, text, timeout=SERVE_TIMEOUT):
    """持有 CLIPBOARD 选区，应答所有 SelectionRequest。"""
    win = make_window(d)
    sel = atom(d, "CLIPBOARD")
    utf8 = atom(d, "UTF8_STRING")
    targets = atom(d, "TARGETS")
    string = atom(d, "STRING")
    text_atom = atom(d, "TEXT")
    plain = atom(d, "text/plain;charset=utf-8")
    plain2 = atom(d, "text/plain")
    data = text.encode("utf-8")

    libX11.XSetSelectionOwner(d, sel, win, 0)
    libX11.XSync(d, 0)
    if libX11.XGetSelectionOwner(d, sel) != win:
        return False

    print("READY", flush=True)

    fd = libX11.XConnectionNumber(d)
    deadline = time.time() + timeout
    buf = ctypes.create_string_buffer(EV_SIZE)
    while time.time() < deadline:
        try:
            ready, _, _ = select.select([fd], [], [], 1.0)
        except InterruptedError:
            continue
        if not ready:
            continue
        while libX11.XPending(d):
            libX11.XNextEvent(d, buf)
            etype = ctypes.cast(buf, ctypes.POINTER(c_int)).contents.value
            if os.environ.get("WB_DEBUG"):
                print("EVT %d" % etype, file=sys.stderr, flush=True)
            if etype == SELECTION_CLEAR:
                return True          # 别人抢走了选区，正常退出
            if etype != SELECTION_REQUEST:
                continue
            req = ctypes.cast(buf, ctypes.POINTER(SelRequest)).contents
            prop = req.property or req.target
            ok = True
            if req.target == targets:
                arr = (c_ulong * 5)(targets, utf8, string, text_atom, plain)
                libX11.XChangeProperty(d, req.requestor, prop, XA_ATOM, 32,
                                       PROP_MODE_REPLACE, ctypes.byref(arr), 5)
            elif req.target in (utf8, string, text_atom, plain, plain2):
                libX11.XChangeProperty(d, req.requestor, prop, utf8, 8,
                                       PROP_MODE_REPLACE, data, len(data))
            else:
                ok = False
            reply = ctypes.create_string_buffer(EV_SIZE)
            n = ctypes.cast(reply, ctypes.POINTER(SelNotify))
            n.contents.type = SELECTION_NOTIFY
            n.contents.send_event = 1
            n.contents.display = req.display
            n.contents.requestor = req.requestor
            n.contents.selection = req.selection
            n.contents.target = req.target
            n.contents.property = prop if ok else 0
            n.contents.time = req.time
            libX11.XSendEvent(d, req.requestor, 0, 0, reply)
            libX11.XFlush(d)
    return True


def read_selection(d, timeout=4):
    """自己读一遍 CLIPBOARD，用于 --selftest / --read。"""
    win = make_window(d)
    sel = atom(d, "CLIPBOARD")
    utf8 = atom(d, "UTF8_STRING")
    prop = atom(d, "WB_PASTE_TEST")
    libX11.XConvertSelection.argtypes = [c_void_p, c_ulong, c_ulong, c_ulong,
                                         c_ulong, c_ulong]
    libX11.XFree.argtypes = [c_void_p]
    libX11.XConvertSelection(d, sel, utf8, prop, win, 0)
    libX11.XSync(d, 0)
    fd = libX11.XConnectionNumber(d)
    buf = ctypes.create_string_buffer(EV_SIZE)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not select.select([fd], [], [], 0.3)[0]:
            continue
        libX11.XNextEvent(d, buf)
        if ctypes.cast(buf, ctypes.POINTER(c_int)).contents.value != SELECTION_NOTIFY:
            continue
        n = ctypes.cast(buf, ctypes.POINTER(SelNotify)).contents
        if not n.property:
            return None
        atype, aformat = c_ulong(), c_int()
        nitems, after = c_ulong(), c_ulong()
        pdata = c_void_p()
        libX11.XGetWindowProperty(d, win, prop, 0, 1 << 20, 0, 0,
                                  ctypes.byref(atype), ctypes.byref(aformat),
                                  ctypes.byref(nitems), ctypes.byref(after),
                                  ctypes.byref(pdata))
        if not pdata:
            return None
        try:
            return ctypes.string_at(pdata, nitems.value).decode("utf-8", "replace")
        finally:
            libX11.XFree(pdata)
    return None


def send_ctrl_v(d):
    xtst = ctypes.CDLL("libXtst.so.6")
    xtst.XTestFakeKeyEvent.argtypes = [c_void_p, c_uint, c_int, c_ulong]
    xtst.XTestFakeKeyEvent.restype = c_int
    ctrl = libX11.XKeysymToKeycode(d, libX11.XStringToKeysym(b"Control_L"))
    v = libX11.XKeysymToKeycode(d, libX11.XStringToKeysym(b"v"))
    if not ctrl or not v:
        return False
    for code, down in ((ctrl, 1), (v, 1), (v, 0), (ctrl, 0)):
        xtst.XTestFakeKeyEvent(d, code, down, 0)
        libX11.XSync(d, 0)
        time.sleep(0.03)
    return True


def start_server(text):
    """起一个全新进程持有选区。不能用 fork：Xlib 不是 fork-safe 的。"""
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    p = subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "--serve"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, env=env, start_new_session=True,
    )
    try:
        p.stdin.write(text.encode("utf-8"))
        p.stdin.close()
    except OSError:
        pass
    line = b""
    fd = p.stdout.fileno()
    deadline = time.time() + 6
    while time.time() < deadline:
        if not select.select([fd], [], [], 0.2)[0]:
            continue
        chunk = os.read(fd, 32)
        if not chunk:
            break
        line += chunk
        if b"READY" in line:
            return True
    return False


def main():
    if "--serve" in sys.argv:
        text = sys.stdin.buffer.read().decode("utf-8", "replace")
        d = open_display()
        serve(d, text)
        return 0

    if "--read" in sys.argv:
        d = open_display()
        got = read_selection(d)
        print(json.dumps({"ok": got is not None, "text": (got or "")[:200]},
                         ensure_ascii=False))
        return 0 if got else 1

    raw = sys.stdin.buffer.read()
    text = raw.decode("utf-8", "replace")
    if not text.strip():
        print(json.dumps({"ok": False, "error": "没有内容可粘贴"}, ensure_ascii=False))
        return 1

    try:
        d = open_display()
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1

    if not start_server(text):
        print(json.dumps({"ok": False, "error": "常驻进程没能拿到剪贴板选区"},
                         ensure_ascii=False))
        return 1

    time.sleep(0.2)     # 让选区在 X server 上稳住

    if "--selftest" in sys.argv:
        got = read_selection(d)
        print(json.dumps({"ok": got == text, "chars": len(text),
                          "readback": (got[:40] if got else None)},
                         ensure_ascii=False))
        return 0 if got == text else 1

    if "--clipboard-only" in sys.argv:
        print(json.dumps({"ok": True, "chars": len(text), "clipboard": True},
                         ensure_ascii=False))
        return 0

    if not send_ctrl_v(d):
        print(json.dumps({"ok": False, "copied": True,
                          "error": "剪贴板设好了，但按 Ctrl+V 失败"}, ensure_ascii=False))
        return 1

    print(json.dumps({"ok": True, "chars": len(text)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
