#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""由 inbox_handler 派生的安装任务进程：install_cli.py <收件目录> <日志文件>

独立进程是为了让「上传」这条 HTTP 请求立刻返回，安装（解压/备份/回滚）
在后台继续跑，手机和面板都不用等。
"""
import json
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import installer  # noqa: E402


def main():
    if len(sys.argv) < 2:
        print("用法: install_cli.py <item_dir> [log_file]")
        return 2
    item = sys.argv[1]
    log_path = sys.argv[2] if len(sys.argv) > 2 else ""

    lines = []

    def say(msg):
        line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
        lines.append(line)
        print(line, flush=True)
        if log_path:
            try:
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    say("开始处理 %s" % item)
    try:
        res = installer.handle_item(item)
        for job in res.get("jobs", []):
            say("%s %s → %s" % (job["kind"], job["name"], job["status"]))
            say("  %s" % job.get("message", ""))
            if job.get("backup"):
                say("  备份: %s" % job["backup"])
    except Exception:  # noqa: BLE001
        say("异常：\n" + traceback.format_exc())
        return 1
    say("完成")
    # 结果另存一份，面板可直接读
    try:
        (Path(item) / "install-result.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
