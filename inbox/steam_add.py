#!/usr/bin/env python3
"""给 Steam 添加/更新一个非 Steam 游戏快捷方式（二进制 VDF 读写）。

用法：
    python3 steam_add.py "<显示名>" "<启动命令>" ["<起始目录>"]

启动命令一般是 wiliwili 那种启动脚本，或 bin 文件。
"""
import binascii
import struct
import sys
from pathlib import Path

STEAM = Path.home() / ".local/share/Steam"
USERDATA = STEAM / "userdata"

T_MAP, T_STR, T_INT, T_END, T_INT64 = 0x00, 0x01, 0x02, 0x08, 0x07


def find_vdf():
    best = None
    for ud in USERDATA.iterdir():
        p = ud / "config" / "shortcuts.vdf"
        if p.is_file() and (best is None or p.stat().st_mtime > best.stat().st_mtime):
            best = p
    return best


def parse(buf, i=0):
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
            val, i = parse(buf, i)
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
            raise ValueError("未知类型 0x%02x" % t)
        out[key] = (t, val)
    return out, i


def ser(d):
    out = bytearray()
    for k, (t, v) in d.items():
        out += bytes([t]) + k.encode() + b"\x00"
        if t == T_MAP:
            out += ser(v)
        elif t == T_STR:
            out += v.encode() + b"\x00"
        elif t == T_INT:
            out += struct.pack("<i", v)
        elif t == T_INT64:
            out += struct.pack("<q", v)
    out += bytes([T_END])
    return bytes(out)


def appid_for(exe, name):
    return (binascii.crc32((exe + name).encode()) & 0xFFFFFFFF) | 0x80000000


def main():
    if len(sys.argv) < 3:
        print("用法: steam_add.py <显示名> <可执行路径> [起始目录]")
        return 2
    name, exe = sys.argv[1], sys.argv[2]
    start = sys.argv[3] if len(sys.argv) > 3 else str(Path(exe).parent)

    vdf = find_vdf()
    if not vdf:
        print("找不到 shortcuts.vdf")
        return 1

    buf = vdf.read_bytes()
    root, _ = parse(buf)
    shortcuts = root.get("shortcuts", (T_MAP, {}))[1]

    # 已有同名 → 更新
    hit = None
    for k, (t, v) in shortcuts.items():
        if t == T_MAP and v.get("AppName", (T_STR, ""))[1].strip('"') == name:
            hit = k
            break

    idx = hit or str(len(shortcuts))
    appid = appid_for(exe, name)
    entry = {
        "appid": (T_INT, appid - 0x100000000),
        "AppName": (T_STR, name),
        "Exe": (T_STR, '"%s"' % exe),
        "StartDir": (T_STR, '"%s"' % start),
        "icon": (T_STR, ""),
        "ShortcutPath": (T_STR, ""),
        "LaunchOptions": (T_STR, ""),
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

    root["shortcuts"] = (T_MAP, shortcuts)
    vdf.with_suffix(".vdf.bak-add").write_bytes(buf)
    vdf.write_bytes(ser({"shortcuts": (T_MAP, shortcuts)}))
    print("已%s快捷方式：%s (%s)" % ("更新" if hit else "新增", name, exe))
    print("appid=%d" % (appid - 0x100000000))
    return 0


if __name__ == "__main__":
    sys.exit(main())
