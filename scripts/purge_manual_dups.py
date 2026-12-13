#!/usr/bin/env python3
"""
清理 custom/user-rules.txt 中与 shiyi 重叠的规则。

user-rules.txt 的定位是「纯手写规则」。凡是 shiyi 已收录的同域规则，
一律从 user-rules.txt 移出，由 scripts/sync_shiyi.py 生成的
upstream/shiyi.txt 承载，两者互不干扰。

被移出的规则若其注释段还有其他规则，注释保留；整段被清空则注释一并删除。

用法：
    python scripts/purge_manual_dups.py            # 预览
    python scripts/purge_manual_dups.py --apply    # 写入
"""

import argparse
import re
import sys
from pathlib import Path

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

SCRIPT_DIR = Path(__file__).parent
PROJECT_DIR = SCRIPT_DIR.parent
MANUAL_FILE = PROJECT_DIR / "custom" / "user-rules.txt"
SHIYI_FILES = [
    PROJECT_DIR / "upstream" / "shiyi-block.txt",
    PROJECT_DIR / "upstream" / "shiyi-allow.txt",
]

KEY_RE = re.compile(r"^(@@)?\|\|([^/^$*]+)\^(\$.+)?$")
BARE_RE = re.compile(r"^(@@)?([a-z0-9.-]+\.[a-z]{2,})(\^?)(\$.+)?$", re.I)
ANCHOR_RE = re.compile(r"^@@\|https?://([^|^$]+)\^?(\$.+)?$")


def canon(line: str):
    s = line.strip()
    if not s or s.startswith("#") or s.startswith("!"):
        return None
    s = re.sub(r"\s+#.*$", "", s)
    s = s.replace("^important", "^$important")
    s = re.sub(r"^(@@)?\|\|([^/^$*]+)\$important$", r"\1||\2^$important", s)
    s = ANCHOR_RE.sub(lambda m: f"@@||{m.group(1)}^" + (m.group(2) or ""), s)
    m = BARE_RE.match(s)
    if m and not s.startswith(("||", "|", "/")):
        s = f"{m.group(1) or ''}||{m.group(2)}^" + (m.group(4) or "")
    return s


def rule_key(rule: str):
    m = KEY_RE.match(rule)
    if not m:
        return ("raw", rule)
    return (bool(m.group(1)), m.group(2).lower().rstrip("."))


def load_shiyi_keys() -> set:
    keys = set()
    for path in SHIYI_FILES:
        if not path.exists():
            raise SystemExit(f"缺少 {path}，请先运行 scripts/sync_shiyi.py")
        for line in path.read_text(encoding="utf-8").splitlines():
            c = canon(line)
            if c:
                keys.add(rule_key(c))
    return keys


def split_sections(lines):
    """按「注释块 + 其后的规则块」切分。"""
    sections = []
    comments, rules = [], []
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if s.startswith("#") or s.startswith("!"):
            if rules:
                sections.append((comments, rules))
                comments, rules = [], []
            comments.append(line)
        else:
            rules.append(line)
    if rules or comments:
        sections.append((comments, rules))
    return sections


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="写入 user-rules.txt")
    args = ap.parse_args()

    shiyi_keys = load_shiyi_keys()
    print(f"shiyi 规则键: {len(shiyi_keys)}")

    lines = MANUAL_FILE.read_text(encoding="utf-8").splitlines()
    sections = split_sections(lines)

    kept_sections, purged = [], []
    for comments, rules in sections:
        kept = []
        for line in rules:
            c = canon(line)
            if c and rule_key(c) in shiyi_keys:
                purged.append(line.strip())
            else:
                kept.append(line)
        if kept:
            kept_sections.append((comments, kept))
        # 整段被清空 -> 注释一并丢弃

    total_before = sum(len(r) for _, r in sections)
    total_after = sum(len(r) for _, r in kept_sections)

    print(f"\n手工规则 {total_before} 条 -> {total_after} 条")
    print(f"与 shiyi 重叠（移出）: {len(purged)} 条")
    print(f"注释段 {len(sections)} -> {len(kept_sections)}")

    print("\n=== 清理后保留的手工规则 ===")
    for comments, rules in kept_sections:
        for c in comments:
            print(f"  {c.strip()}")
        for r in rules:
            print(f"    {r.strip()}")
        print()

    if not args.apply:
        print("预览完成。加 --apply 写入。")
        return

    out = []
    for comments, rules in kept_sections:
        out.extend(comments)
        out.extend(rules)
        out.append("")
    while out and not out[-1].strip():
        out.pop()
    MANUAL_FILE.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"已写入 {MANUAL_FILE}")


if __name__ == "__main__":
    main()
