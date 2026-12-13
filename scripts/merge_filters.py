#!/usr/bin/env python3
"""
AdGuard Home 过滤规则合并脚本
从上游源下载、处理并合并过滤规则
"""

import json
import os
import platform
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

SCRIPT_DIR = Path(__file__).parent
PROJECT_DIR = SCRIPT_DIR.parent
UPSTREAM_DIR = PROJECT_DIR / "upstream"
OUTPUT_DIR = PROJECT_DIR / "output"

# 上游规则源
SOURCES = {
    "awavenue": "https://raw.githubusercontent.com/TG-Twilight/AWAvenue-Ads-Rule/main/AWAvenue-Ads-Rule.txt",
    "github_hosts": "https://raw.githubusercontent.com/ineo6/hosts/refs/heads/master/hosts",
    "fcm_hosts": "https://raw.githubusercontent.com/cagedbird043/fcm-hosts-next/refs/heads/main/fcm_ipv4.hosts",
    # "adblockdnslite": "https://raw.githubusercontent.com/217heidai/adblockfilters/main/rules/adblockdnslite.txt",
}

AWAVENUE_REPO = "TG-Twilight/AWAvenue-Ads-Rule"
AWAVENUE_FILE = "AWAvenue-Ads-Rule.txt"


def download_file(url: str, output_path: Path) -> bool:
    """下载文件 - 统一用 urllib，失败时保留已有缓存。"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "adguard-home-config-merge"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            output_path.write_bytes(resp.read())
        return True
    except Exception as e:
        if output_path.exists():
            print(f"  下载失败，沿用已有缓存: {url}")
        else:
            print(f"  下载失败: {url}")
        print(f"  错误: {e}")
        return False


def extract_domain(line: str) -> str:
    """提取规则中的域名用于去重比对"""
    line = line.strip()

    # 放行规则不参与去重
    if line.startswith("@@"):
        return None

    # Hosts 格式: 0.0.0.0 domain.com 或 127.0.0.1 domain.com
    if line.startswith("0.0.0.0 ") or line.startswith("127.0.0.1 "):
        parts = line.split()
        if len(parts) >= 2:
            return parts[1].lower()

    # Adblock 格式: ||domain.com^ 或 ||domain.com^$important
    if line.startswith("||") and "^" in line:
        domain = line[2:line.index("^")].lower()
        return domain

    # 兼容漏写 ^ 的写法: ||domain.com$important / ||domain.com^important
    m = re.match(r"^\|\|([^/^$*]+)(?:\$important|\^important)$", line)
    if m:
        return m.group(1).lower()

    return None


PRIORITY_PREFIX = "@@PRIORITY@@"


def rule_strength(line: str) -> int:
    """规则强度：带 $important 的优先，其次带 denyallow 的放行规则，
    最后是手工规则来源（custom）优先于上游与 shiyi 补充集。

    上游 AWAvenue 不含 $important，若单纯"保留第一条"，custom 里
    带 $important 的规则会被降级，因此去重时按强度择优。
    """
    return (
        4 if line.startswith(PRIORITY_PREFIX) else 0
    ) + (
        2 if "$important" in line or "^important" in line else 0
    ) + (1 if "denyallow=" in line else 0)


def fetch_recently_removed_domains() -> set:
    """通过 GitHub API 获取 AWAvenue 最新 commit 中被移除的域名"""
    try:
        commits_url = f"https://api.github.com/repos/{AWAVENUE_REPO}/commits?per_page=1"
        token = os.environ.get("GITHUB_TOKEN", "")
        auth_header = {"Accept": "application/vnd.github.v3+json"}
        if token:
            auth_header["Authorization"] = f"token {token}"

        if platform.system() == "Windows":
            headers_str = " ".join(f'"{k}"="{v}"' for k, v in auth_header.items())
            ps_cmd = f'(Invoke-WebRequest -Uri "{commits_url}" -UseBasicParsing -Headers @{{{headers_str}}}).Content'
            result = subprocess.run(["powershell", "-Command", ps_cmd], capture_output=True, text=True, timeout=15)
            commits = json.loads(result.stdout) if result.returncode == 0 else []
        else:
            req = urllib.request.Request(commits_url, headers=auth_header)
            with urllib.request.urlopen(req, timeout=15) as resp:
                commits = json.loads(resp.read().decode())

        if not commits:
            return set()

        sha = commits[0]["sha"]
        commit_url = f"https://api.github.com/repos/{AWAVENUE_REPO}/commits/{sha}"
        if platform.system() == "Windows":
            ps_cmd = f'(Invoke-WebRequest -Uri "{commit_url}" -UseBasicParsing -Headers @{{{headers_str}}}).Content'
            result = subprocess.run(["powershell", "-Command", ps_cmd], capture_output=True, text=True, timeout=15)
            commit_data = json.loads(result.stdout) if result.returncode == 0 else {}
        else:
            req = urllib.request.Request(commit_url, headers=auth_header)
            with urllib.request.urlopen(req, timeout=15) as resp:
                commit_data = json.loads(resp.read().decode())

        removed_domains = set()
        for file_info in commit_data.get("files", []):
            if file_info["filename"] != AWAVENUE_FILE:
                continue
            patch = file_info.get("patch", "")
            for line in patch.split("\n"):
                if line.startswith("-") and not line.startswith("---"):
                    domain = extract_domain(line[1:])
                    if domain:
                        removed_domains.add(domain)

        return removed_domains
    except Exception as e:
        print(f"  [WARN] Failed to fetch AWAvenue commit diff: {e}")
        return set()


def filter_removed_domains(input_path: Path, output_path: Path, excluded_domains: set,
                           protected_domains: set = frozenset()) -> int:
    """从合并结果中排除 AWAvenue 最新移除的域名。

    custom 目录下手工维护的域名不受影响，否则人工放行/拦截会被上游误删。
    """
    lines = input_path.read_text(encoding="utf-8").splitlines()
    filtered = []
    log_lines = []
    removed_count = 0

    for line in lines:
        domain = extract_domain(line)
        if domain and domain in excluded_domains and domain not in protected_domains:
            log_lines.append(f"[EXCLUDED] {line.strip()}")
            log_lines.append(f"  -> removed from AWAvenue in latest commit")
            removed_count += 1
        else:
            filtered.append(line)

    output_path.write_text("\n".join(filtered), encoding="utf-8")

    log_path = output_path.parent / "dedup-log.txt"
    with open(log_path, "a", encoding="utf-8") as f:
        if log_lines:
            content = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
            if content and not content.endswith("\n"):
                f.write("\n")
            f.write("\n".join(log_lines) + "\n")

    return removed_count


def merge_and_dedup(files: list, output_path: Path, priority_files: set = frozenset()) -> tuple:
    """合并并去重（兼容 hosts 和 adblock 语法，放行规则不去重）

    priority_files 中的规则来源（custom 手工规则）在同强度写法时优先胜出，
    保证手工规则不会被 shiyi 或上游覆盖。
    """
    all_lines = []
    for i, f in enumerate(files):
        content = f.read_text(encoding="utf-8")
        prefix = "@@PRIORITY@@" if f in priority_files else ""
        for line in content.splitlines():
            all_lines.append(prefix + line if prefix and line.strip() else line)
        if i < len(files) - 1:
            all_lines.extend([""] * 4)

    # 去重：基于域名去重，空行和放行规则保留
    seen = {}          # domain -> (位置, 规则)
    deduped = []
    log_lines = []

    for line in all_lines:
        if line == "":
            deduped.append(line)
            continue

        # 剥离来源标记后再做语法判断与输出
        stripped = line[len(PRIORITY_PREFIX):] if line.startswith(PRIORITY_PREFIX) else line
        domain = extract_domain(stripped)

        if not domain:
            deduped.append(stripped)
            continue

        if domain not in seen:
            seen[domain] = (len(deduped), stripped, line)
            deduped.append(stripped)
            continue

        pos, first, first_raw = seen[domain]
        # 同域时保留更强的写法（手工来源 > $important > $denyallow）
        if rule_strength(line) > rule_strength(first_raw):
            deduped[pos] = stripped
            seen[domain] = (pos, stripped, line)
            log_lines.append(f"[REPLACE] {first}")
            log_lines.append(f"  -> stronger: {stripped}")
        else:
            log_lines.append(f"[SKIP] {stripped}")
            log_lines.append(f"  -> same as: {first}")

    output_path.write_text("\n".join(deduped), encoding="utf-8")

    # Write dedup log
    log_path = output_path.parent / "dedup-log.txt"
    log_path.write_text("\n".join(log_lines), encoding="utf-8")

    return len(all_lines), len(deduped), len(log_lines)


def main():
    UPSTREAM_DIR.mkdir(exist_ok=True)
    OUTPUT_DIR.mkdir(exist_ok=True)

    print("=== Downloading upstream sources ===")

    files = {}
    for name, url in SOURCES.items():
        output_path = UPSTREAM_DIR / f"{name}.txt"
        print(f"  {name}...", end=" ")
        if download_file(url, output_path):
            print("OK")
            files[name] = output_path
        else:
            print("FAILED")

    print("\n=== Merging and deduplicating ===")

    merge_files = []
    if "awavenue" in files:
        merge_files.append(files["awavenue"])

    # Add github_hosts and fcm_hosts
    for name in ["github_hosts", "fcm_hosts"]:
        if name in files:
            merge_files.append(files[name])

    # shiyi 补充集（由 sync_shiyi.py 生成，不入库）
    shiyi_path = UPSTREAM_DIR / "shiyi.txt"
    if shiyi_path.exists():
        merge_files.append(shiyi_path)
        print(f"  + shiyi.txt")
    else:
        print("  ! upstream/shiyi.txt 不存在，先运行 scripts/sync_shiyi.py")

    # 手工规则放最后：同域去重时按强度择优，同强度保留先出现的，
    # 因此 custom 规则需要在 shiyi 之后仍能胜出 —— 由 rule_strength 保证。
    custom_files = []
    custom_dir = PROJECT_DIR / "custom"
    if custom_dir.exists():
        for f in sorted(custom_dir.glob("*.txt")):
            merge_files.append(f)
            custom_files.append(f)

    if merge_files:
        deduped_output = OUTPUT_DIR / "filters.txt"

        total, unique, skipped = merge_and_dedup(
            merge_files, deduped_output, priority_files=set(custom_files)
        )

        print(f"  Total: {total}")
        print(f"  Unique: {unique}")
        print(f"  Skipped: {skipped}")

        print("\n=== Checking AWAvenue removed domains ===")
        removed_domains = fetch_recently_removed_domains()
        if removed_domains:
            # custom 手工维护的域名豁免，避免上游删除连带误伤自己的规则
            protected = set()
            for f in custom_files:
                for line in f.read_text(encoding="utf-8").splitlines():
                    d = extract_domain(line)
                    if d:
                        protected.add(d)
            print(f"  Found {len(removed_domains)} removed domains in latest commit")
            print(f"  Protected {len(protected)} custom domains")
            excluded_count = filter_removed_domains(
                deduped_output, deduped_output, removed_domains, protected
            )
            print(f"  Excluded {excluded_count} domains from output")
        else:
            print("  No removed domains detected (or API unavailable)")

        print(f"\n=== Done ===")
        print(f"  filters.txt: {deduped_output}")
        print(f"  dedup-log.txt: {OUTPUT_DIR / 'dedup-log.txt'}")
    else:
        print("  No sources available")


if __name__ == "__main__":
    main()
