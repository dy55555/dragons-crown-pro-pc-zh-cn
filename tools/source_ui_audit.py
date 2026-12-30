#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按上游源码审计 zh-UI.tsv，找出「源码确认是界面文案、但语言包还没收」的条目。

权威白名单（不要用逆向 exe 猜界面串）：
  1. launcher/localization/pt_br_ui_text.cpp 中 R"PTBR(...)" 表的左列
  2. launcher/**/*.cpp/.h 中 Tr() / TrValue() 的第一个字符串参数

用法：
    python tools/source_ui_audit.py --root <上游源码目录> [--zh <zh-UI.tsv>] [--out <报告路径>]

输出：
    source_keys / zh_entries / missing / zh_not_in_source 四个数字 + 明细报告。
    missing 里必须人工甄别：职业名等内部键、Tr("A" "B") 相邻字面量拼接伪条目要排除，
    其余才是真正需要补译的界面文案。
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent


def ui_unescape(s: str) -> str:
    r"""译文表的 \s / \n / \t / \\ 转义还原。"""
    out, i = [], 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            c = s[i + 1]
            out.append({"s": " ", "n": "\n", "t": "\t", "\\": "\\"}.get(c, "\\" + c))
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def cpp_unescape(s: str) -> str:
    """C++ 字符串字面量还原。"""
    out, i = [], 0
    while i < len(s):
        if s[i] != "\\" or i + 1 >= len(s):
            out.append(s[i])
            i += 1
            continue
        c = s[i + 1]
        i += 2
        if c == "x":
            j = i
            while j < len(s) and s[j] in "0123456789abcdefABCDEF":
                j += 1
            out.append(chr(int(s[i:j], 16)))
            i = j
        else:
            out.append({"n": "\n", "t": "\t", "r": "\r", "0": "\0",
                        "\\": "\\", '"': '"', "'": "'"}.get(c, c))
    return "".join(out)


def load_zh(path: Path) -> dict[str, str]:
    table = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        k, _, v = line.partition("\t")
        if k:
            table[ui_unescape(k)] = ui_unescape(v)
    return table


def extract_calls(text: str) -> list[str]:
    """提取 Tr(...) / TrValue(...) 第一个参数，含相邻字面量拼接。"""
    result: list[str] = []
    for m in re.finditer(r"\b(?:Tr|TrValue)\s*\(", text):
        i = m.end()
        depth = 1
        pieces: list[str] = []
        while i < len(text) and depth:
            c = text[i]
            if c == '"':
                j = i + 1
                buf = []
                while j < len(text):
                    if text[j] == "\\":
                        buf.append(text[j:j + 2])
                        j += 2
                        continue
                    if text[j] == '"':
                        break
                    buf.append(text[j])
                    j += 1
                pieces.append(cpp_unescape("".join(buf)))
                i = j + 1
                continue
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            i += 1
        if depth == 0 and pieces:
            result.append("".join(pieces))
    return result


def source_keys(root: Path) -> tuple[list[str], dict[str, list[str]]]:
    pt = root / "launcher/localization/pt_br_ui_text.cpp"
    txt = pt.read_text(encoding="utf-8")
    m = re.search(r'R"PTBR\((.*?)\)PTBR"', txt, re.S)
    if not m:
        raise SystemExit(f"找不到 pt_br UI 原文表：{pt}")
    keys: list[str] = []
    where: dict[str, list[str]] = {}
    for line in m.group(1).splitlines():
        if "\t" not in line:
            continue
        k = ui_unescape(line.split("\t", 1)[0])
        if k and k not in where:
            keys.append(k)
            where[k] = ["pt_br_ui_text.cpp"]
    for p in sorted((root / "launcher").rglob("*")):
        if p.suffix not in {".cpp", ".h", ".hpp", ".inc"}:
            continue
        rel = p.relative_to(root).as_posix()
        try:
            s = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for k in extract_calls(s):
            if not k:
                continue
            if k not in where:
                keys.append(k)
                where[k] = []
            where[k].append(rel)
    return keys, where


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True, help="上游源码目录（已切到目标 tag）")
    ap.add_argument("--zh", default=str(REPO / "zh-UI.tsv"))
    ap.add_argument("--out", default=str(HERE / "source_ui_audit.txt"))
    a = ap.parse_args()

    root = Path(a.root)
    zh = load_zh(Path(a.zh))
    keys, where = source_keys(root)
    missing = [k for k in keys if k not in zh]
    unused = [k for k in zh if k not in set(keys)]

    lines = [
        "# 源码 UI 清单审计",
        f"root={root}",
        f"source_keys={len(keys)} zh_entries={len(zh)} missing={len(missing)} zh_not_in_source={len(unused)}",
        "",
        "## 源码确认但未收录（需人工甄别是否界面文案）",
    ]
    for k in missing:
        lines.append(f"MISSING\t{k}\t{' | '.join(where[k][:4])}")
    lines += ["", "## 语言包里有但源码扫描未匹配（定点补丁/跨版本兼容/非 Tr 调用）"]
    for k in unused:
        lines.append(f"ZH_ONLY\t{k}\t{zh[k]}")
    Path(a.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"source={len(keys)} zh={len(zh)} missing={len(missing)} zhonly={len(unused)}")
    print(f"report={a.out}")
    for k in missing:
        print("MISSING", repr(k))


if __name__ == "__main__":
    main()
