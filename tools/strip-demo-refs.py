#!/usr/bin/env python3
"""清掉主题包里的演示店专属引用（`shopify://...`）。

## 为什么

官方 Theme Store requirements §22 原文：

    Make sure your .json files don't include resources specific to your demo
    store admin (for example, custom metafields or URLs starting with shopify://).

§14 另有一条：资源型设置的默认值「must exist in all stores」。

我们的 `templates/*.json` / `sections/*.json` / `config/settings_data.json` 是
演示店的镜像，里面写的是 `shopify://shop_images/xxx.webp` 这类**只存在于自己店铺**
的引用。商家或 reviewer 装包后这些资源不存在 —— 首页横幅空、全站 logo 裂、
页头博客链接 404。

## 做法

把值为 `shopify://...` 的**整条键删掉**（不是置空字符串）。删键等于「未配置」，
各 section 都按「探测 + 未配置就不渲染」写的，删完是降级而不是报错。

**只改包内副本**：出包脚本把 HEAD 取到临时目录再跑本脚本，工作区永远不动。

## 用法

    python3 tools/strip-demo-refs.py                  # 预演，只报不动
    python3 tools/strip-demo-refs.py --apply          # 写盘
    python3 tools/strip-demo-refs.py --check          # 有残留则退出码 1（可挂 CI）
    python3 tools/strip-demo-refs.py --root <dir>     # 出包脚本对临时目录用

退出码：0 干净 / 1 `--check` 发现残留 / 2 文件解析失败。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SCHEME = "shopify://"

# 只扫这三类：模板、section group、全局设置数据。
# settings_schema.json 是定义不是数据，跳过（它里面也不该出现 shopify://）。
TARGETS = (
    "config/settings_data.json",
    "sections/*.json",
    "templates/*.json",
)
SKIP_NAMES = {"settings_schema.json"}

# Shopify dev 同步会在 JSON 顶上写一段 /* */ 提示，解析前要剥、写盘后要补回。
HEADER_RE = re.compile(r"\A\s*/\*.*?\*/\s*", re.S)


def split_header(text: str) -> tuple[str, str]:
    m = HEADER_RE.match(text)
    if not m:
        return "", text
    return text[: m.end()], text[m.end():]


def strip_node(node, path: str, sink: list[tuple[str, str]]) -> None:
    """就地删除 shopify:// 值，把命中项记进 sink。"""
    if isinstance(node, dict):
        for key in list(node.keys()):
            value = node[key]
            here = f"{path}.{key}" if path else key
            if isinstance(value, str) and value.startswith(SCHEME):
                sink.append((here, value))
                del node[key]
            else:
                strip_node(value, here, sink)
    elif isinstance(node, list):
        kept = []
        for index, value in enumerate(node):
            here = f"{path}[{index}]"
            if isinstance(value, str) and value.startswith(SCHEME):
                sink.append((here, value))
            else:
                strip_node(value, here, sink)
                kept.append(value)
        node[:] = kept


def collect_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for pattern in TARGETS:
        files.extend(sorted(root.glob(pattern)))
    return [f for f in files if f.name not in SKIP_NAMES]


def main() -> int:
    ap = argparse.ArgumentParser(description="清掉主题包里的 shopify:// 演示店引用")
    ap.add_argument("--root", default=".", help="主题根目录（默认当前目录）")
    ap.add_argument("--apply", action="store_true", help="写盘；不加只预演")
    ap.add_argument("--check", action="store_true", help="有残留则退出码 1")
    args = ap.parse_args()

    root = Path(args.root)
    if not (root / "config" / "settings_data.json").is_file():
        print(f"✗ {root} 不像主题根目录（找不到 config/settings_data.json）", file=sys.stderr)
        return 2

    files = collect_files(root)
    hits: dict[Path, list[tuple[str, str]]] = {}
    total = 0

    for path in files:
        raw = path.read_text(encoding="utf-8")
        header, body = split_header(raw)
        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            print(f"✗ {path.relative_to(root)}: JSON 解析失败 —— {exc}", file=sys.stderr)
            return 2

        sink: list[tuple[str, str]] = []
        strip_node(data, "", sink)
        if not sink:
            continue

        hits[path] = sink
        total += len(sink)

        if args.apply:
            new_body = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
            path.write_text(header + new_body, encoding="utf-8")

    if not hits:
        print(f"✓ 没有 {SCHEME} 残留（扫了 {len(files)} 个 JSON）")
        return 0

    verb = "已清理" if args.apply else "待清理"
    print(f"→ {verb} {total} 处，分布在 {len(hits)} 个文件（共扫 {len(files)} 个）")
    for path, items in hits.items():
        print(f"  {path.relative_to(root)}  {len(items)} 处")
        for here, value in items:
            print(f"    · {here} → {value}")

    if args.check:
        print(f"\n✗ --check：仍有 {total} 处 {SCHEME} 引用", file=sys.stderr)
        return 1

    if not args.apply:
        print("\n（预演，未写盘。加 --apply 执行）")

    # 提醒：还有一类「演示店专属」不在本脚本职责内——裸 handle。
    # 它们不是 shopify://，删了就丢功能，得由商家自己在编辑器里重配。
    settings_data = root / "config" / "settings_data.json"
    if settings_data.is_file():
        _, body = split_header(settings_data.read_text(encoding="utf-8"))
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            data = {}
        compare = (data.get("current") or {}).get("compare_collections")
        if compare:
            print(
                f"\n⚠️  另有 {len(compare)} 个裸 handle 未动：settings_data.json → "
                f"current.compare_collections = {compare}\n"
                "    （对比工具的集合入口，清掉后商家需在编辑器里重选；不是 shopify:// 引用，不属本脚本范围）"
            )

    return 0


if __name__ == "__main__":
    sys.exit(main())
