#!/usr/bin/env python3
"""
smart_fetch.py — 统一抓取入口，自动选择最优工具。

策略：
  1. 先尝试轻量 HTTP 请求（类似 webfetch）
  2. 如果内容太少 / 像 JS 空壳 / 没有实质文本 → fallback 到 jina
  3. 返回 Markdown 格式结果

用法：
  python smart_fetch.py <URL> [--force-jina] [--format md|json|html]
"""

import argparse
from html import unescape as html_unescape
import re
import subprocess
import sys
import urllib.request
import urllib.error
from html.parser import HTMLParser
from pathlib import Path

JINA_SCRIPT = Path(__file__).parent / "jina.py"

# 已知需要 JS 渲染的域名模式
JS_HEAVY_PATTERNS = [
    r"twitter\.com", r"x\.com",
    r"facebook\.com", r"instagram\.com",
    r"linkedin\.com",
    r"reddit\.com",  # 部分页面需要 JS
    r"\.spa\.", r"\.app\.",
    r"discord\.com",
    r"notion\.so",
    r"figma\.com",
]

# 内容质量判断
MIN_TEXT_LENGTH = 200  # 少于这个字数说明可能没渲染
EMPTY_SHELL_PATTERNS = [
    r"enable javascript",
    r"please enable js",
    r"you need to enable javascript",
    r"loading\.\.\.",
    r"log in to continue",
    r"sign in to continue",
    r"access denied",
    r"captcha",
    r"cloudflare",
]


class TextExtractor(HTMLParser):
    """从 HTML 中提取纯文本，用于质量判断。"""

    def __init__(self):
        super().__init__()
        self.texts = []
        self.skip_tags = {"script", "style", "noscript"}
        self._skip = False

    def handle_starttag(self, tag, attrs):
        if tag in self.skip_tags:
            self._skip = True

    def handle_endtag(self, tag):
        if tag in self.skip_tags:
            self._skip = False

    def handle_data(self, data):
        if not self._skip:
            self.texts.append(data)

    def get_text(self) -> str:
        return " ".join(self.texts)


def is_js_heavy_url(url: str) -> bool:
    """检查 URL 是否匹配已知的 JS 重渲染站点。"""
    for pattern in JS_HEAVY_PATTERNS:
        if re.search(pattern, url):
            return True
    return False


def quick_fetch(url: str, timeout: int = 15) -> tuple[str, str]:
    """
    轻量 HTTP 抓取，返回 (status, content)。
    status: "ok" | "error" | "empty_shell"
    """
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            html = resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        return "error", str(e)

    # 提取纯文本判断质量
    extractor = TextExtractor()
    try:
        extractor.feed(html)
    except Exception:
        pass

    text = extractor.get_text()

    # 检查是否是空壳
    text_lower = text.lower()
    for pattern in EMPTY_SHELL_PATTERNS:
        if pattern in text_lower:
            return "empty_shell", html

    # 内容太少
    if len(text.strip()) < MIN_TEXT_LENGTH:
        return "empty_shell", html

    return "ok", html


def html_to_markdown_basic(html: str) -> str:
    """极简 HTML → Markdown 转换（只处理常见标签）。"""
    # 移除 script/style
    html = re.sub(r"<script[^>]*>.*?</script>", "", html, flags=re.DOTALL | re.IGNORECASE)
    html = re.sub(r"<style[^>]*>.*?</style>", "", html, flags=re.DOTALL | re.IGNORECASE)
    html = re.sub(r"<!--.*?-->", "", html, flags=re.DOTALL)

    # 标题
    for i in range(1, 7):
        html = re.sub(
            rf"<h{i}[^>]*>(.*?)</h{i}>",
            lambda m: f"\n{'#' * i} {m.group(1).strip()}\n",
            html,
            flags=re.DOTALL | re.IGNORECASE,
        )

    # 段落
    html = re.sub(r"<p[^>]*>(.*?)</p>", r"\n\1\n", html, flags=re.DOTALL | re.IGNORECASE)

    # 链接
    html = re.sub(
        r'<a[^>]*href="([^"]*)"[^>]*>(.*?)</a>',
        r"[\2](\1)",
        html,
        flags=re.DOTALL | re.IGNORECASE,
    )

    # 加粗/斜体
    html = re.sub(r"<strong[^>]*>(.*?)</strong>", r"**\1**", html, flags=re.DOTALL | re.IGNORECASE)
    html = re.sub(r"<em[^>]*>(.*?)</em>", r"*\1*", html, flags=re.DOTALL | re.IGNORECASE)

    # 代码
    html = re.sub(r"<code[^>]*>(.*?)</code>", r"`\1`", html, flags=re.DOTALL | re.IGNORECASE)
    html = re.sub(r"<pre[^>]*>(.*?)</pre>", r"\n```\n\1\n```\n", html, flags=re.DOTALL | re.IGNORECASE)

    # 列表
    html = re.sub(r"<li[^>]*>(.*?)</li>", r"- \1\n", html, flags=re.DOTALL | re.IGNORECASE)

    # 移除剩余 HTML 标签
    html = re.sub(r"<[^>]+>", "", html)

    # 清理多余空行
    html = re.sub(r"\n{3,}", "\n\n", html)

    # 解码 HTML 实体
    html = html_unescape(html)

    return html.strip()


def fetch_with_jina(url: str, fmt: str = "md") -> str:
    """调用 jina.py 抓取。"""
    cmd = [sys.executable, str(JINA_SCRIPT), url, "--format", fmt]
    result = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120
    )
    if result.returncode != 0:
        return f"[error] jina failed: {result.stderr}"
    return result.stdout


def smart_fetch(url: str, force_jina: bool = False, fmt: str = "md") -> str:
    """
    智能抓取：先尝试轻量方式，质量不够再 fallback jina。
    """
    # 已知 JS 重站 → 直接 jina
    if force_jina or is_js_heavy_url(url):
        return fetch_with_jina(url, fmt)

    # 尝试轻量抓取
    status, content = quick_fetch(url)

    if status == "ok":
        # 成功，转 markdown
        return html_to_markdown_basic(content)

    if status == "error":
        # 请求失败，试 jina
        print(f"[smart_fetch] direct fetch failed ({content}), trying jina...", file=sys.stderr)
        return fetch_with_jina(url, fmt)

    # empty_shell → fallback jina
    print(f"[smart_fetch] content looks like JS shell, falling back to jina...", file=sys.stderr)
    return fetch_with_jina(url, fmt)


def main():
    parser = argparse.ArgumentParser(description="Smart URL fetcher: webfetch + jina combo")
    parser.add_argument("url", help="URL to fetch")
    parser.add_argument("--force-jina", action="store_true", help="Skip direct fetch, use jina only")
    parser.add_argument("--format", choices=["md", "json", "html"], default="md", help="Output format (for jina fallback)")
    args = parser.parse_args()

    result = smart_fetch(args.url, force_jina=args.force_jina, fmt=args.format)
    print(result)


if __name__ == "__main__":
    main()