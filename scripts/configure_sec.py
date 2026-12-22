"""Configure a declared contact for optional SEC EDGAR requests. No network calls."""
import getpass
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def save(destination, contact):
    from macro.official import valid_contact
    if contact and not valid_contact(contact):
        raise ValueError("请填写可接收邮件的联络邮箱。")
    if destination.is_symlink() or (destination.exists() and destination.stat().st_nlink != 1):
        raise ValueError("请检查本机配置文件，不能写入链接。")
    lines = destination.read_text(encoding="utf-8").splitlines() if destination.exists() else []
    lines = [line for line in lines if not re.match(r"^\s*(?:export\s+)?SEC_CONTACT\s*=", line)]
    if contact:
        lines.append("SEC_CONTACT=" + contact)
    fd, temporary = tempfile.mkstemp(prefix=".env.local.", dir=destination.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write("\n".join(lines) + "\n")
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    if not sys.stdin.isatty():
        raise SystemExit("请在交互式终端中运行。")
    print("启用后，荔观会把联络邮箱放在发往美国 SEC 的 User-Agent 请求头中。")
    contact = getpass.getpass("输入邮箱（隐藏输入，留空取消）：" if "--clear" not in sys.argv else
                              "输入 CLEAR 确认移除 SEC 邮箱（隐藏输入）：" ).strip()
    if not contact or ("--clear" in sys.argv and contact != "CLEAR"):
        raise SystemExit("已取消。")
    save(ROOT / ".env.local", "" if "--clear" in sys.argv else contact)
    print("已更新本机 .env.local。若系统另设 SEC_CONTACT 环境变量，以环境变量为准。")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("已取消。")
    except ValueError as exc:
        raise SystemExit(str(exc))
