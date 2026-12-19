#!/usr/bin/env python3
"""
webfetch_wrapper.py — 模拟 OpenCode webfetch 接口，内部使用 smart_fetch。

用法（与 webfetch 一致）：
  python webfetch_wrapper.py <URL> [--format markdown|text|html] [--timeout 30]
"""

import argparse
import sys
from pathlib import Path

# 添加 scripts 目录到路径
sys.path.insert(0, str(Path(__file__).parent))

from smart_fetch import smart_fetch, is_js_heavy_url


def main():
    parser = argparse.ArgumentParser(description="webfetch wrapper with smart fallback")
    parser.add_argument("url", help="URL to fetch")
    parser.add_argument("--format", choices=["markdown", "text", "html"], default="markdown")
    parser.add_argument("--timeout", type=int, default=30)
    args = parser.parse_args()

    # 转换 format 参数给 smart_fetch
    fmt_map = {"markdown": "md", "text": "md", "html": "html"}
    fmt = fmt_map.get(args.format, "md")

    # 调用 smart_fetch
    result = smart_fetch(args.url, force_jina=False, fmt=fmt)

    # 输出
    print(result)


if __name__ == "__main__":
    main()