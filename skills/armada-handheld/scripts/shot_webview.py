#!/usr/bin/env python3
"""离屏截图模板：把任意本地 Web 应用渲染成 PNG。
用法（在掌机上）：
  DISPLAY=:0 python3 shot_webview.py <app.py 路径> <URL> <输出 png> [JS表达式]
例：
  DISPLAY=:0 python3 shot_webview.py ~/.local/opt/openlist-app/app.py http://127.0.0.1:5250/ /tmp/a.png "openDl()"
"""
import importlib.util, sys, threading, time
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("WebKit", "6.0")
from gi.repository import GLib, Gtk, WebKit

app_py, url, out = sys.argv[1], sys.argv[2], sys.argv[3]
js = sys.argv[4] if len(sys.argv) > 4 else ""

spec = importlib.util.spec_from_file_location("m", app_py)
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
if hasattr(m, "ensure_server"):
    m.ensure_server()
if hasattr(m, "serve_ui"):
    threading.Thread(target=m.serve_ui, daemon=True).start()
time.sleep(1.5)

class A(Gtk.Application):
    def do_activate(self):
        w = Gtk.ApplicationWindow(application=self); w.set_default_size(1920, 1080)
        self.wv = WebKit.WebView(); w.set_child(self.wv); w.fullscreen(); w.present()
        self.wv.load_uri(url)
        GLib.timeout_add(2800, self.step)
    def step(self):
        if js:
            self.wv.evaluate_javascript(js, -1, None, None, None, None, None)
        GLib.timeout_add(2000, self.snap)
        return False
    def snap(self):
        self.wv.get_snapshot(WebKit.SnapshotRegion.VISIBLE, WebKit.SnapshotOptions.NONE, None, self.done, None)
        return False
    def done(self, wv, res, _):
        wv.get_snapshot_finish(res).save_to_png(out)
        print("SAVED", out, flush=True); self.quit()

A().run([])
