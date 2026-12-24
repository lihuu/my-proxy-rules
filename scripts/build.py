#!/usr/bin/env python3
"""Compile decoupled JSON rule sources and upstream lists into client rule sets.

Outputs:
  - dist/shadowrocket/<name>.list  Pure 2-column (TYPE,VALUE), no outbound name.
                                   Suitable for Shadowrocket and compatible apps.
  - dist/quanx/<name>.list         3-column (qx_type, value, policy_placeholder)
                                   for Quantumult X (override with force-policy=...)
                                   or downstream parsing (e.g., DAE local builder).

No timestamps are written into generated headers so CI only commits real rule diffs.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CUSTOM_DIR = ROOT / "sources" / "custom"
UPSTREAM_FILE = ROOT / "sources" / "upstream.json"
DIST_SR = ROOT / "dist" / "shadowrocket"
DIST_QX = ROOT / "dist" / "quanx"

TYPE_ALIASES = {
    "DOMAIN": "DOMAIN",
    "HOST": "DOMAIN",
    "DOMAIN-SUFFIX": "DOMAIN-SUFFIX",
    "HOST-SUFFIX": "DOMAIN-SUFFIX",
    "DOMAIN-KEYWORD": "DOMAIN-KEYWORD",
    "HOST-KEYWORD": "DOMAIN-KEYWORD",
    "DOMAIN-WILDCARD": "DOMAIN-WILDCARD",
    "HOST-WILDCARD": "DOMAIN-WILDCARD",
    "IP-CIDR": "IP-CIDR",
    "IP-CIDR6": "IP-CIDR6",
    "IP6-CIDR": "IP-CIDR6",
    "GEOIP": "GEOIP",
    "GEOSITE": "GEOSITE",
}

DOMAIN_TYPES = {"DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "DOMAIN-WILDCARD", "GEOSITE"}

QX_TYPE_MAP = {
    "DOMAIN": "host",
    "DOMAIN-SUFFIX": "host-suffix",
    "DOMAIN-KEYWORD": "host-keyword",
    "DOMAIN-WILDCARD": "host-wildcard",
    "IP-CIDR": "ip-cidr",
    "IP-CIDR6": "ip6-cidr",
    "GEOIP": "geoip",
}

KNOWN_MODIFIERS = {
    "no-resolve",
    "force-remote-dns",
    "pre-matching",
    "extended-matching",
    "via-interface",
    "no-alert",
}

COMMENT_PREFIXES = ("#", ";", "//")


def normalize_rule(raw: str) -> tuple[str, str] | None:
    """Normalize a single rule line to (TYPE, value) in Shadowrocket 2-column form."""
    line = raw.strip()
    if not line or line.startswith(COMMENT_PREFIXES):
        return None

    parts = [p.strip() for p in line.split(",")]
    if len(parts) < 2:
        return None

    rtype = TYPE_ALIASES.get(parts[0].upper())
    if not rtype:
        return None

    value = parts[1]
    if not value or value.lower() in KNOWN_MODIFIERS:
        return None

    if rtype in DOMAIN_TYPES:
        value = value.lower()
    elif rtype == "GEOIP":
        value = value.upper()

    return (rtype, value)


def normalize_lines(lines: list[str]) -> tuple[list[tuple[str, str]], int]:
    """Normalize, preserve order, and deduplicate rule lines."""
    seen: set[tuple[str, str]] = set()
    result: list[tuple[str, str]] = []
    skipped = 0

    for raw in lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith(COMMENT_PREFIXES):
            continue
        item = normalize_rule(stripped)
        if item is None:
            skipped += 1
            continue
        if item not in seen:
            seen.add(item)
            result.append(item)

    return result, skipped


def default_qx_policy(name: str) -> str:
    if name in {"direct", "geosite-cn", "geoip-cn"}:
        return "direct"
    if name == "reject":
        return "reject"
    return "proxy"


def write_outputs(
    name: str,
    rules: list[tuple[str, str]],
    source_label: str,
    description: str = "",
    qx_policy: str | None = None,
) -> tuple[int, int]:
    """Write Shadowrocket and QuanX rule lists. Returns (sr_count, qx_count)."""
    DIST_SR.mkdir(parents=True, exist_ok=True)
    DIST_QX.mkdir(parents=True, exist_ok=True)

    sr_header = [
        f"# name: {name}",
        f"# source: {source_label}",
    ]
    if description:
        sr_header.append(f"# desc: {description}")
    sr_header.append(f"# rules: {len(rules)}")
    sr_body = [f"{rtype},{value}" for rtype, value in rules]
    (DIST_SR / f"{name}.list").write_text(
        "\n".join(sr_header + [""] + sr_body) + "\n",
        encoding="utf-8",
    )

    resolved_policy = qx_policy or default_qx_policy(name)
    qx_body: list[str] = []
    for rtype, value in rules:
        qx_type = QX_TYPE_MAP.get(rtype)
        if not qx_type:
            continue
        qx_body.append(f"{qx_type}, {value}, {resolved_policy}")

    qx_header = [
        f"# name: {name}",
        f"# source: {source_label}",
        f"# note: default policy '{resolved_policy}'; override via force-policy in Quantumult X",
    ]
    if description:
        qx_header.append(f"# desc: {description}")
    qx_header.append(f"# rules: {len(qx_body)}")
    (DIST_QX / f"{name}.list").write_text(
        "\n".join(qx_header + [""] + qx_body) + "\n",
        encoding="utf-8",
    )

    return len(sr_body), len(qx_body)


def fetch_url(url: str, timeout: int, retries: int, proxy: str | None) -> list[str]:
    """Fetch text lines from URL with retries. Supports HTTP(S) and SOCKS proxies."""
    last_err: Exception | None = None
    use_curl = bool(proxy and proxy.lower().startswith("socks"))

    for attempt in range(1, retries + 1):
        try:
            if use_curl:
                cmd = [
                    "curl",
                    "-fsSL",
                    "--max-time",
                    str(timeout),
                    "--proxy",
                    proxy or "",
                    url,
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
                return proc.stdout.splitlines()

            req = urllib.request.Request(
                url,
                headers={"User-Agent": "my-proxy-rules-builder/1.0"},
            )
            if proxy:
                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler({"http": proxy, "https": proxy})
                )
                with opener.open(req, timeout=timeout) as resp:
                    text = resp.read().decode("utf-8", errors="replace")
            else:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    text = resp.read().decode("utf-8", errors="replace")
            return text.splitlines()
        except (urllib.error.URLError, subprocess.CalledProcessError, TimeoutError, OSError) as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(min(2 * attempt, 5))

    raise RuntimeError(f"failed to fetch {url} after {retries} attempts: {last_err}")


def build_custom() -> list[tuple[str, int, int, int, str]]:
    """Build all sources/custom/*.json files."""
    if not CUSTOM_DIR.is_dir():
        raise FileNotFoundError(f"custom source directory not found: {CUSTOM_DIR}")

    stats: list[tuple[str, int, int, int, str]] = []
    for path in sorted(CUSTOM_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        name = str(data.get("name") or path.stem).strip()
        description = str(data.get("description") or "").strip()
        raw_rules = data.get("rules")
        if not isinstance(raw_rules, list):
            raise ValueError(f"{path}: 'rules' must be a JSON array")

        rules, skipped = normalize_lines([str(r) for r in raw_rules])
        if not rules:
            raise ValueError(f"{path}: produced 0 valid rules")

        sr_count, qx_count = write_outputs(
            name=name,
            rules=rules,
            source_label=f"sources/custom/{path.name}",
            description=description,
        )
        stats.append((name, sr_count, qx_count, skipped, "custom"))

    return stats


def build_upstream(
    skip_geodata: bool,
    timeout: int,
    retries: int,
    proxy: str | None,
    strict: bool,
) -> tuple[list[tuple[str, int, int, int, str]], list[str]]:
    """Fetch and build upstream rule_sets and optional geodata."""
    if not UPSTREAM_FILE.is_file():
        return [], [f"missing upstream config: {UPSTREAM_FILE}"]

    cfg = json.loads(UPSTREAM_FILE.read_text(encoding="utf-8"))
    targets: list[tuple[str, str, str, str | None]] = []

    for entry in cfg.get("rule_sets", []):
        if not entry.get("enabled", True):
            continue
        name = str(entry["name"]).strip()
        url = str(entry["url"]).strip()
        tag = str(entry.get("tag") or name)
        policy = str(entry["default_policy"]).strip() if entry.get("default_policy") else None
        targets.append((name, url, f"upstream:{tag}", policy))

    if not skip_geodata:
        geodata = cfg.get("geodata") or {}
        if geodata.get("geosite_cn_url"):
            targets.append(("geosite-cn", str(geodata["geosite_cn_url"]).strip(), "geodata:geosite-cn", "direct"))
        if geodata.get("geoip_cn_url"):
            targets.append(("geoip-cn", str(geodata["geoip_cn_url"]).strip(), "geodata:geoip-cn", "direct"))

    stats: list[tuple[str, int, int, int, str]] = []
    errors: list[str] = []

    for name, url, kind, qx_policy in targets:
        try:
            lines = fetch_url(url, timeout=timeout, retries=retries, proxy=proxy)
            rules, skipped = normalize_lines(lines)
            if not rules:
                raise RuntimeError(f"upstream {name} returned 0 supported rules")
            sr_count, qx_count = write_outputs(
                name=name,
                rules=rules,
                source_label=url,
                qx_policy=qx_policy,
            )
            stats.append((name, sr_count, qx_count, skipped, kind))
        except Exception as exc:
            has_stale = (DIST_SR / f"{name}.list").is_file() and (DIST_QX / f"{name}.list").is_file()
            if has_stale and not strict:
                print(f"[WARN] {name}: {exc} (kept existing dist/ files)", file=sys.stderr)
                stats.append((name, -1, -1, 0, f"{kind} (stale)"))
            else:
                msg = f"{name}: {exc}"
                print(f"[ERROR] {msg}", file=sys.stderr)
                errors.append(msg)

    return stats, errors


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build Shadowrocket/DAE/Android and Quantumult X rule sets from JSON sources."
    )
    parser.add_argument(
        "--custom-only",
        "--offline",
        dest="custom_only",
        action="store_true",
        help="Build only sources/custom/*.json without fetching upstream URLs.",
    )
    parser.add_argument(
        "--skip-geodata",
        action="store_true",
        help="Fetch upstream rule_sets but skip geosite-cn / geoip-cn.",
    )
    parser.add_argument(
        "--proxy",
        default=os.environ.get("RULES_BUILD_PROXY") or os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy"),
        help="Optional proxy URL (HTTP/HTTPS or socks5h://...).",
    )
    parser.add_argument("--timeout", type=int, default=30, help="Per-request timeout in seconds (default: 30).")
    parser.add_argument("--retries", type=int, default=3, help="Fetch retry attempts (default: 3).")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Fail instead of keeping stale dist/ files if an upstream fetch fails.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    all_stats: list[tuple[str, int, int, int, str]] = []
    errors: list[str] = []

    all_stats.extend(build_custom())

    if not args.custom_only:
        up_stats, up_errors = build_upstream(
            skip_geodata=args.skip_geodata,
            timeout=args.timeout,
            retries=args.retries,
            proxy=args.proxy,
            strict=args.strict,
        )
        all_stats.extend(up_stats)
        errors.extend(up_errors)

    print(f"{'NAME':<16} {'SR':>8} {'QUANX':>8} {'SKIPPED':>8}  SOURCE")
    print("-" * 70)
    for name, sr_c, qx_c, skipped, kind in all_stats:
        sr_s = "stale" if sr_c < 0 else str(sr_c)
        qx_s = "stale" if qx_c < 0 else str(qx_c)
        print(f"{name:<16} {sr_s:>8} {qx_s:>8} {skipped:>8}  {kind}")

    if errors:
        print(f"\nBuild finished with {len(errors)} error(s).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
