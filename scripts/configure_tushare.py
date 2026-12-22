"""Save a locally entered Tushare token without displaying it or making API calls."""

import getpass
import os
from pathlib import Path
import re
import sys
import tempfile


def main():
    if not sys.stdin.isatty():
        print("请在交互式终端中运行此脚本，以便隐藏输入。")
        return 1

    destination = Path(__file__).resolve().parents[1] / ".env.local"
    token = getpass.getpass("粘贴 Tushare Token（不会显示），然后按回车：").strip()
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]+", token):
        print("未保存：Token 为空或包含空格、引号等非预期字符。请复制完整 Token。")
        return 1

    if destination.is_symlink():
        print("未保存：配置路径是符号链接，请先检查该文件。")
        return 1
    old_lines = (
        destination.read_text(encoding="utf-8").splitlines()
        if destination.exists()
        else []
    )
    lines = [
        line
        for line in old_lines
        if not re.match(r"^\s*(?:export\s+)?TUSHARE_TOKEN\s*=", line)
    ]
    lines.append("TUSHARE_TOKEN=" + token)
    fd, temporary = tempfile.mkstemp(prefix=".env.local.", dir=destination.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write("\n".join(lines) + "\n")
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    print("已保存到项目 .env.local。请确保只有本人可读取该文件。")
    print("Token 未显示、未发送；接口权限尚未验证。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyboardInterrupt, EOFError):
        print("\n已取消，未保存。")
        raise SystemExit(1)
