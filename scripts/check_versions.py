#!/usr/bin/env python3
"""Check upstream latest versions for all tools in cli-config.yaml and write site/data.json."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import sys
from typing import Any, Dict, List

from common import CONFIG_FILE, SITE_DATA_FILE, configured_version, load_config, log, query_latest_version


def parse_semver_tuple(ver: str) -> tuple:
    parts = []
    for token in ver.lstrip("v").split("."):
        num = ""
        for ch in token:
            if ch.isdigit():
                num += ch
            else:
                break
        parts.append(int(num) if num else 0)
    return tuple(parts)


def is_update_available(current_ver: str, latest_ver: str) -> bool:
    if not latest_ver or latest_ver == "unknown":
        return False
    if current_ver.lstrip("v") == latest_ver.lstrip("v"):
        return False
    try:
        return parse_semver_tuple(latest_ver) > parse_semver_tuple(current_ver)
    except Exception:
        return current_ver != latest_ver


def main() -> int:
    config = load_config(CONFIG_FILE)
    tools_cfg: Dict[str, Any] = config["tools"]

    existing_by_id: Dict[str, Dict[str, Any]] = {}
    if SITE_DATA_FILE.is_file():
        try:
            prev = json.loads(SITE_DATA_FILE.read_text(encoding="utf-8"))
            for item in prev.get("tools", []):
                if isinstance(item, dict) and "id" in item:
                    existing_by_id[item["id"]] = item
        except Exception:
            pass

    results: List[Dict[str, Any]] = []
    for tool_id, spec in tools_cfg.items():
        current_version = str(spec.get("version", "")).strip()
        official_url = str(spec.get("official", "")).strip()
        platforms = list((spec.get("assets") or {}).keys())

        try:
            latest_version = query_latest_version(tool_id, spec)
            log("CHECK", f"{tool_id}: current={current_version}, latest={latest_version}")
            error_msg = None
        except Exception as exc:
            fallback = existing_by_id.get(tool_id, {}).get("latestVersion", current_version)
            latest_version = fallback
            error_msg = str(exc)
            log("WARN", f"{tool_id}: failed to query latest ({exc}); keeping {latest_version}")

        versions = {plat: configured_version(spec, plat) for plat in platforms}
        update_available = any(is_update_available(ver, latest_version) for ver in versions.values())
        entry: Dict[str, Any] = {
            "id": tool_id,
            "name": spec.get("name", tool_id),
            "currentVersion": current_version,
            "currentVersions": versions,
            "latestVersion": latest_version,
            "updateAvailable": update_available,
            "officialUrl": official_url,
            "platforms": platforms,
        }
        if error_msg:
            entry["checkError"] = error_msg
        results.append(entry)

    payload = {
        "checkedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tools": results,
    }

    SITE_DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    SITE_DATA_FILE.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    log("WRITE", f"Updated {SITE_DATA_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
