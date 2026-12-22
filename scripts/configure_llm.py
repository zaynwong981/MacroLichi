"""Configure local LLM credentials using hidden terminal input; no API requests."""

import argparse
import getpass
import os
from pathlib import Path
import re
import sys
import tempfile


PROVIDERS = {"openai": "OPENAI_API_KEY", "deepseek": "DEEPSEEK_API_KEY"}
DESTINATION = Path(__file__).resolve().parents[1] / ".env.local"


def read_lines(destination):
    if destination.is_symlink():
        raise ValueError("配置路径是符号链接，未读取或写入。")
    return (
        destination.read_text(encoding="utf-8").splitlines()
        if destination.exists()
        else []
    )


def configured(lines, name):
    pattern = re.compile(r"^\s*(?:export\s+)?" + re.escape(name) + r"\s*=(.*)$")
    matches = [pattern.match(line) for line in lines]
    values = [match.group(1).strip().strip("\"'") for match in matches if match]
    return bool(values and values[-1])


def save_keys(destination, updates):
    if not updates:
        return
    for name, value in updates.items():
        if name not in PROVIDERS.values() or not re.fullmatch(
            r"[A-Za-z0-9_.-]+", value
        ):
            raise ValueError("配置名称或密钥格式无效；未保存。")
    lines = read_lines(destination)
    patterns = [
        re.compile(r"^\s*(?:export\s+)?" + re.escape(name) + r"\s*=")
        for name in updates
    ]
    lines = [
        line for line in lines if not any(pattern.match(line) for pattern in patterns)
    ]
    lines.extend(name + "=" + value for name, value in updates.items())
    fd, temporary = tempfile.mkstemp(prefix=".env.local.", dir=destination.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write("\n".join(lines) + "\n")
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(
        description="隐藏输入并保存项目模型密钥，不调用接口。"
    )
    parser.add_argument(
        "--provider", choices=list(PROVIDERS), default="openai", help="选择要配置的模型服务。"
    )
    parser.add_argument(
        "--check", action="store_true", help="仅显示本地是否已配置，不显示密钥。"
    )
    args = parser.parse_args()
    lines = read_lines(DESTINATION)
    if args.check:
        for name in ["TUSHARE_TOKEN", *PROVIDERS.values()]:
            print(
                name
                + "："
                + ("本地已配置" if os.environ.get(name) or configured(lines, name) else "本地未配置")
            )
        print("以上仅检查本地配置存在性，不代表接口权限或余额有效。")
        return 0
    if not sys.stdin.isatty():
        print("请在交互式终端中运行，以便隐藏密钥输入。")
        return 1
    print("保存位置：" + str(DESTINATION))
    print("直接回车跳过该项，保留已有值；不会显示密钥，也不会调用接口。")
    names = [PROVIDERS[args.provider]] if args.provider else list(PROVIDERS.values())
    updates = {}
    for name in names:
        value = getpass.getpass("粘贴 " + name + " 后按回车（输入隐藏）：").strip()
        if value:
            updates[name] = value
    save_keys(DESTINATION, updates)
    if updates:
        print("已保存：" + "、".join(updates))
        print("其他配置已保留。请确保只有本人可读取该文件。")
    else:
        print("没有更改任何配置。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyboardInterrupt, EOFError):
        print("\n已取消，未保存。")
        raise SystemExit(1)
    except ValueError as error:
        print(str(error))
        raise SystemExit(1)
    except OSError:
        print("配置文件访问失败，请检查目录权限。未输出任何密钥。")
        raise SystemExit(1)
