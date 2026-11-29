#!/usr/bin/env python3
"""Identify a local STB3.0 sample and show the verified static findings.

This helper only reads a file. It does not run the sample or contact a box.
"""

import argparse
import hashlib
from pathlib import Path


KNOWN_SIZE = 13_904_886
KNOWN_SHA256 = "ab70fe0f4e67889d69a97647399796d4c0b9dfb3e4b53240de8e4c233c434d15"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="只读核对本地 STB3.0 工具样本")
    parser.add_argument("file", type=Path, nargs="?", default=Path("stb3.0工具.exe"),
                        help="待核对的本地 EXE；默认当前目录的 stb3.0工具.exe")
    args = parser.parse_args()
    try:
        size = args.file.stat().st_size
        actual_hash = sha256_file(args.file)
    except OSError as error:
        parser.error(f"无法读取样本：{error}")
    known = size == KNOWN_SIZE and actual_hash == KNOWN_SHA256
    print(f"文件大小：{size} 字节")
    print(f"SHA-256：{actual_hash}")
    print(f"与已分析样本一致：{'是' if known else '否'}")
    if known:
        print("静态结论：PyInstaller 打包的 Windows 程序；业务代码从 go.py 进入 zte.py。")
        print("业务流程：读取目标 IPv4 地址，发送预置二进制数据，然后打印 ADB 提示。")
        print("该程序没有读取设备响应；打印提示不能证明盒子已开启 ADB。")
        print("详见 stb3.0-静态拆解说明.txt。")
    else:
        print("样本与已分析文件不同，不能套用该样本的拆解结论。")
    return 0 if known else 1


if __name__ == "__main__":
    raise SystemExit(main())
