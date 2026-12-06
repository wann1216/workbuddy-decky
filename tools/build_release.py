#!/usr/bin/env python3
"""打 Decky 插件发布包。

产物：dist/workbuddy-decky.zip，结构对齐线上插件目录：

    workbuddy/plugin.json
    workbuddy/package.json
    workbuddy/main.py
    workbuddy/dist/index.js      （由 plugin/index.js 复制）
    workbuddy/wb_paste.py        （X11 剪贴板 + Ctrl+V 助手）
    workbuddy/assets/icon.png

插件的自动更新只按文件名捡这几样（main.py / package.json / plugin.json /
wb_paste.py / dist/index.js），改包结构前先看 main.py 的 _apply_release。

用法：
    python3 tools/build_release.py           # 版本号取自 plugin/package.json
"""

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugin"
OUT = ROOT / "dist" / "workbuddy-decky.zip"

# 进包的文件：(插件里的路径, 包里的路径)
ENTRIES = (
    ("plugin.json", "workbuddy/plugin.json"),
    ("package.json", "workbuddy/package.json"),
    ("main.py", "workbuddy/main.py"),
    ("wb_paste.py", "workbuddy/wb_paste.py"),
    ("index.js", "workbuddy/dist/index.js"),
)


def main() -> int:
    pj = json.loads((PLUGIN / "package.json").read_text(encoding="utf-8"))
    version = str(pj.get("version") or "").strip()
    if not version:
        print("plugin/package.json 里没有 version", file=sys.stderr)
        return 1

    # plugin.json 的 version 必须与 package.json 一致，自更新靠它比版本
    pl_path = PLUGIN / "plugin.json"
    pl = json.loads(pl_path.read_text(encoding="utf-8"))
    if str(pl.get("version") or "") != version:
        pl["version"] = version
        pl_path.write_text(
            json.dumps(pl, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print("plugin.json 的 version 已同步为 %s" % version)

    for src, _ in ENTRIES:
        if not (PLUGIN / src).is_file():
            print("缺少 plugin/%s" % src, file=sys.stderr)
            return 1

    OUT.parent.mkdir(parents=True, exist_ok=True)
    # 直接以 "w" 打开覆盖（不先 unlink：某些环境把 unlink 接管成回收站操作会失败）

    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for src, arc in ENTRIES:
            z.write(PLUGIN / src, arc)
        icon = PLUGIN / "assets" / "icon.png"
        if icon.is_file():
            z.write(icon, "workbuddy/assets/icon.png")

    size = OUT.stat().st_size
    print("v%s -> %s (%d bytes)" % (version, OUT.relative_to(ROOT), size))
    print("上传前自检：tag 应为 v%s，Release 不要勾 pre-release" % version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
