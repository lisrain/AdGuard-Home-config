#!/usr/bin/env python3
"""
同步 liuzq2002/shiyi 补充规则，生成 upstream/shiyi.txt（不入库）。

设计原则
--------
1. custom/user-rules.txt 只放手工录入的规则，脚本绝不修改它
2. shiyi 的两份规则合并去重后落盘到 upstream/shiyi.txt（.gitignore 已忽略）
3. 与手工规则重复的条目从 shiyi.txt 剔除 —— 手工规则优先
4. git 历史中被人工删除的规则不再由 shiyi 带回（误杀保护）
5. 报告父子域冲突，提示用 $denyallow 挖洞

用法
----
    python scripts/sync_shiyi.py                 # 生成 upstream/shiyi.txt + 报告
    python scripts/sync_shiyi.py --dry-run       # 只出报告，不写文件
    python scripts/sync_shiyi.py --source-dir .  # 用本地 shiyi-*.txt
    python scripts/sync_shiyi.py --include-protected  # 忽略误杀保护
"""

import argparse
import re
import subprocess
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

SCRIPT_DIR = Path(__file__).parent
PROJECT_DIR = SCRIPT_DIR.parent
CUSTOM_DIR = PROJECT_DIR / "custom"
UPSTREAM_DIR = PROJECT_DIR / "upstream"
OUTPUT_DIR = PROJECT_DIR / "output"

SHIYI_OUT = UPSTREAM_DIR / "shiyi.txt"
REPORT_PATH = OUTPUT_DIR / "shiyi-report.txt"
MANUAL_FILE = CUSTOM_DIR / "user-rules.txt"

SHIYI_BASE = "https://raw.githubusercontent.com/liuzq2002/shiyi/main"
SHIYI_FILES = {
    "block": f"{SHIYI_BASE}/shiyi-block.txt",
    "allow": f"{SHIYI_BASE}/shiyi-allow.txt",
}

KEY_RE = re.compile(r"^(@@)?\|\|([^/^$*]+)\^(\$.+)?$")
BARE_RE = re.compile(r"^(@@)?([a-z0-9.-]+\.[a-z]{2,})(\^?)(\$.+)?$", re.I)
ANCHOR_RE = re.compile(r"^@@\|https?://([^|^$]+)\^?(\$.+)?$")

BULK_THRESHOLD = 10  # 单次提交删除条数超过此值视为重构，不计入误杀保护

# 只有提交说明明确表达了"误杀 / 移除 / 放行"等裁决意图，才把其中的删除
# 视为人工判断。纯粹的重构、更新、补充类提交里顺手删掉的规则不算；
# revert/撤销 是回滚操作，也不代表用户否决了该规则。
DECISION_HINTS = ("误杀", "误拦截", "误拦", "放行", "移除", "删除")

# 已被重新裁决、不再算作"人工否决"的提交（按 sha 前缀匹配）。
# 例如 2ed3485 当时以"失效"为由删了 dns.m.sm.cn，但现在需要用
# 它配合 @@||m.sm.cn^$important,denyallow=dns.m.sm.cn 拦神马广告。
OVERRULED_COMMITS = ("2ed3485",)


# ---------------------------------------------------------------- 规则规范化

def canon(line: str):
    """修成 AdGuard 可识别的规范写法；注释/空行返回 None。"""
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
    """标准域名规则返回 (是否放行, 域名)；通配符/正则用原文作键。"""
    m = KEY_RE.match(rule)
    if not m:
        return ("raw", rule)
    return (bool(m.group(1)), m.group(2).lower().rstrip("."))


def is_block(key):
    return key[0] is False


def is_allow(key):
    return key[0] is True


def parent_domains(domain: str):
    parts = domain.split(".")
    for i in range(1, len(parts)):
        yield ".".join(parts[i:])


# ---------------------------------------------------------------- 读取

def download(url: str, path: Path) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "adguard-home-config-sync"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            path.write_bytes(resp.read())
        return True
    except Exception as e:
        print(f"  [WARN] 下载失败 {url}: {e}")
        return False


def load_shiyi(source_dir: Path | None, no_download: bool):
    """返回 {kind: [(canon规则, 原始注释行)]}，保持 shiyi 原始分组注释。"""
    UPSTREAM_DIR.mkdir(exist_ok=True)
    result = {}
    for kind, url in SHIYI_FILES.items():
        if source_dir:
            path = source_dir / f"shiyi-{kind}.txt"
        else:
            path = UPSTREAM_DIR / f"shiyi-{kind}.txt"
            if not no_download and not download(url, path) and not path.exists():
                raise SystemExit(f"无法获取 shiyi-{kind}.txt，且本地无缓存喵")
        if not path.exists():
            raise SystemExit(f"找不到 {path} 喵")

        items = []      # [(canon规则 | None, 原行)]
        for line in path.read_text(encoding="utf-8").splitlines():
            c = canon(line)
            if c:
                items.append((c, c))
            elif line.strip().startswith("#"):
                items.append((None, line.rstrip()))
        result[kind] = items
        n = sum(1 for c, _ in items if c)
        print(f"  shiyi-{kind}: {n} 条  ({path.name})")
    return result


def load_manual() -> dict:
    """读取 custom/ 下全部手工规则（key -> 规则）。"""
    entries = {}
    for path in sorted(CUSTOM_DIR.glob("*.txt")):
        for line in path.read_text(encoding="utf-8").splitlines():
            c = canon(line)
            if c:
                entries.setdefault(rule_key(c), c)
    return entries


# ---------------------------------------------------------------- 误杀保护

def collect_git_protected(recovered_keys: set) -> dict:
    """git 历史里被本人账号删除、且至今未恢复的规则。

    只统计本仓库主要维护者的提交：CI 机器人（github-actions[bot]）
    写入的自动同步改动不代表人工裁决，一律忽略。
    """
    if not MANUAL_FILE.exists():
        return {}
    try:
        log = subprocess.run(
            ["git", "-C", str(PROJECT_DIR), "log", "-p",
             "--format=COMMIT%x00%h%x00%an%x00%ae%x00%s", "--", str(MANUAL_FILE)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
        ).stdout
    except Exception as e:
        print(f"  [WARN] 读取 git 历史失败，跳过误杀保护: {e}")
        return {}

    commits = []        # [(说明, 作者, [(key, 规则)])]
    for line in log.splitlines():
        if line.startswith("COMMIT\x00"):
            _, sha, an, ae, subject = (line.split("\x00") + [""] * 5)[:5]
            commits.append((f"{sha} {subject}", an, ae, []))
            continue
        if not line.startswith("-") or line.startswith("---"):
            continue
        c = canon(line[1:])
        if not c:
            continue
        key = rule_key(c)
        if key == ("raw", c) or key in recovered_keys:
            continue
        if commits:
            commits[-1][3].append((key, c))

    protected, bulk, no_intent, bot, overruled = {}, 0, 0, 0, 0
    for name, an, ae, items in commits:
        if is_bot(an, ae):
            bot += 1
            continue
        if any(name.startswith(sha) for sha in OVERRULED_COMMITS):
            overruled += 1
            continue
        if len(items) > BULK_THRESHOLD:
            bulk += 1
            continue
        if not any(h in name for h in DECISION_HINTS):
            no_intent += 1
            continue
        for key, rule in items:
            protected.setdefault(key, (rule, name))

    if bot:
        print(f"  （忽略 {bot} 次机器人提交）")
    if overruled:
        print(f"  （忽略 {overruled} 次已被重新裁决的提交）")
    if bulk:
        print(f"  （忽略 {bulk} 次重构类批量删除）")
    if no_intent:
        print(f"  （忽略 {no_intent} 次无裁决意图的提交）")
    return protected


BOT_AUTHORS = ("github-actions[bot]", "dependabot[bot]", "renovate[bot]")


def is_bot(name: str, email: str) -> bool:
    return (
        name in BOT_AUTHORS
        or name.endswith("[bot]")
        or email.endswith("users.noreply.github.com") and "[bot]" in email
        or "bot@" in email.lower()
    )


# ---------------------------------------------------------------- 汇总

def split_into_sections(items):
    """把 [(canon|None, 原行)] 切成 [(注释行列表, [规则])]。

    shiyi 的约定是「一条注释描述它下方直到下一条注释的规则」。
    """
    sections = []
    comments, rules = [], []
    for rule, raw in items:
        if rule is None:
            if rules:
                sections.append((comments, rules))
                comments, rules = [], []
            comments.append(raw)
        else:
            rules.append(rule)
    if rules or comments:
        sections.append((comments, rules))
    return sections


def build(shiyi, manual, protected, include_protected):
    """生成 shiyi.txt 内容并收集报告信息。"""
    manual_keys = set(manual)
    dropped_dup = []        # 与手工规则重复
    dropped_protected = []  # 误杀保护
    conflicts = []          # 父子域冲突
    allowed_fix = []        # 手工放行会被 shiyi 拦截吞掉的情况

    manual_allows = {k[1] for k in manual if is_allow(k)}
    manual_blocks = {k[1] for k in manual if is_block(k)}

    seen = set()
    body = {"block": [], "allow": []}

    for kind in ("block", "allow"):
        for comments, rules in split_into_sections(shiyi[kind]):
            kept = []
            for rule in rules:
                key = rule_key(rule)
                if key in seen:
                    continue                  # shiyi 两份文件内部去重
                seen.add(key)

                if key in manual_keys:
                    dropped_dup.append((rule, manual[key]))
                    continue                  # 手工规则优先
                if key in protected and not include_protected:
                    dropped_protected.append((rule, protected[key][1]))
                    continue

                if is_block(key):
                    hit = next((p for p in parent_domains(key[1]) if p in manual_allows), None)
                    if hit:
                        conflicts.append((rule, f"@@||{hit}^$important"))
                elif is_allow(key) and "denyallow=" not in rule:
                    victims = [b for b in manual_blocks
                               if b != key[1] and b.endswith("." + key[1])]
                    if victims:
                        allowed_fix.append((rule, victims))

                kept.append(rule)

            if not kept:
                continue                      # 整段规则都被剔除，注释一并丢弃
            body[kind].extend(comments)
            body[kind].extend(kept)

    return body, dropped_dup, dropped_protected, conflicts, allowed_fix


def render(body, stats):
    date_str = datetime.now().strftime("%Y-%m-%d")
    lines = [
        "! Title: shiyi 补充集（GOODBYEADS 补充规则）",
        "! Homepage: https://github.com/liuzq2002/shiyi",
        "! Description: 由 scripts/sync_shiyi.py 自动生成，请勿手工编辑",
        f"! Updated: {date_str}",
        f"! 拦截 {stats['block']} 条 / 放行 {stats['allow']} 条"
        f"（已剔除与手工规则重复 {stats['dup']} 条、误杀保护 {stats['protected']} 条）",
        "!",
    ]
    lines.append("! ===================== 拦截规则 =====================")
    lines.extend(body["block"])
    lines.append("")
    lines.append("! ===================== 放行规则 =====================")
    lines.extend(body["allow"])

    # 折叠连续空行与注释后的空行
    out = []
    for line in lines:
        if line == "" and (not out or out[-1] == ""):
            continue
        out.append(line)
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"


def _is_rule(text) -> bool:
    return bool(text) and not str(text).startswith("#")


MAX_DETAIL = 10  # 每个分节最多列出的明细条数，避免 CI 日志刷屏


def write_report(shiyi, manual, body, dropped_dup, dropped_protected, conflicts, allowed_fix):
    date_str = datetime.now().strftime("%Y-%m-%d")
    block_rules = [x for x in body["block"] if _is_rule(x)]
    allow_rules = [x for x in body["allow"] if _is_rule(x)]

    out = [
        f"=== shiyi 同步报告（{date_str}）===",
        f"来源: {SHIYI_BASE}",
        f"输出: {SHIYI_OUT.relative_to(PROJECT_DIR)}（gitignore，不入库）",
        f"手工规则: {len(manual)} 条（custom/user-rules.txt，脚本不改动）",
        f"收录: 拦截 {len(block_rules)} 条 / 放行 {len(allow_rules)} 条",
        f"剔除: 与手工重复 {len(dropped_dup)} 条 / 误杀保护 {len(dropped_protected)} 条",
        "",
    ]

    def section(title, items, fmt=lambda x: f"  {x}"):
        """只列前 MAX_DETAIL 条，完整内容看 shiyi.txt。"""
        if not items:
            return
        out.append(f"[{title}] {len(items)} 条")
        for item in items[:MAX_DETAIL]:
            out.append(fmt(item))
        if len(items) > MAX_DETAIL:
            out.append(f"  … 其余 {len(items) - MAX_DETAIL} 条省略，见 {SHIYI_OUT.name}")
        out.append("")

    section("剔除：git 历史误杀保护", dropped_protected,
            lambda x: f"  {x[0]}    ← git {x[1]}")
    section("父子域冲突：shiyi 拦截会被手工放行吞掉", conflicts,
            lambda x: f"  {x[0]}    < 手工 {x[1]}")
    section("父子域冲突：shiyi 放行会吞掉手工拦截", allowed_fix,
            lambda x: f"  {x[0]}    > 手工 {', '.join(x[1])}")
    section("剔除：与手工规则重复（手工优先）", dropped_dup,
            lambda x: f"  {x[0]}    ↔ 手工已有一致条目")

    report = "\n".join(out).rstrip() + "\n"
    OUTPUT_DIR.mkdir(exist_ok=True)
    REPORT_PATH.write_text(report, encoding="utf-8")
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只生成报告，不写 upstream/shiyi.txt")
    ap.add_argument("--source-dir", type=Path, help="从本地目录读取 shiyi-block.txt / shiyi-allow.txt")
    ap.add_argument("--no-download", action="store_true", help="只用 upstream 缓存，不联网")
    ap.add_argument("--include-protected", action="store_true", help="忽略 git 误杀保护，强制收录")
    args = ap.parse_args()

    print("=== 读取 shiyi 规则 ===")
    shiyi = load_shiyi(args.source_dir, args.no_download)

    print("\n=== 读取手工规则 ===")
    manual = load_manual()
    print(f"  custom/ 手工规则: {len(manual)} 条")

    print("\n=== 提取 git 历史误杀保护 ===")
    protected = collect_git_protected(set(manual))
    print(f"  保护 {len(protected)} 条（人工删除且未恢复）")

    body, dropped_dup, dropped_protected, conflicts, allowed_fix = build(
        shiyi, manual, protected, args.include_protected
    )

    stats = {
        "block": sum(1 for x in body["block"] if _is_rule(x)),
        "allow": sum(1 for x in body["allow"] if _is_rule(x)),
        "dup": len(dropped_dup),
        "protected": len(dropped_protected),
    }

    report = write_report(shiyi, manual, body, dropped_dup, dropped_protected, conflicts, allowed_fix)
    print("\n" + report)

    if args.dry_run:
        print(f"预览完成，未写入。报告: {REPORT_PATH}")
        return

    UPSTREAM_DIR.mkdir(exist_ok=True)
    SHIYI_OUT.write_text(render(body, stats), encoding="utf-8")
    print(f"已生成: {SHIYI_OUT}")
    print(f"报告: {REPORT_PATH}")


if __name__ == "__main__":
    main()
