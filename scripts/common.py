"""Shared utilities for cli-manager: config loading, platform detection, and downloads."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = ROOT / "cli-config.yaml"
EXEC_DIR = ROOT / "cli-exec"
SITE_DIR = ROOT / "site"
SITE_DATA_FILE = SITE_DIR / "data.json"

SUPPORTED_PLATFORMS = ("windows-x64", "macos-arm64")
USER_AGENT = "cli-manager/1.0"


def log(tag: str, message: str) -> None:
    print(f"[{tag}] {message}")


def detect_platform() -> str:
    """Detect current OS and architecture (`windows-x64` or `macos-arm64`)."""
    sys_name = sys.platform
    machine = platform.machine().lower()

    if sys_name.startswith("win"):
        if machine in ("amd64", "x86_64"):
            return "windows-x64"
        raise RuntimeError(f"Unsupported Windows architecture: {machine}")

    if sys_name == "darwin":
        if machine in ("arm64", "aarch64"):
            return "macos-arm64"
        raise RuntimeError(f"Unsupported macOS architecture: {machine} (expected arm64)")

    raise RuntimeError(f"Unsupported operating system: {sys_name}")


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        inner = value[1:-1]
        if value[0] == '"':
            inner = inner.replace("\\\\", "\\")
        return inner
    return value


def _split_kv(line: str) -> Optional[Tuple[str, str]]:
    for idx, ch in enumerate(line):
        if ch == ":" and (idx + 1 == len(line) or line[idx + 1] == " "):
            return line[:idx].strip(), line[idx + 1 :].strip()
    return None


def _parse_yaml_fallback(text: str) -> Dict[str, Any]:
    """Minimal indentation-based YAML mapping parser for cli-config.yaml."""
    root: Dict[str, Any] = {}
    stack: list[Tuple[int, Dict[str, Any]]] = [(-1, root)]

    for raw_line in text.splitlines():
        stripped_comment = raw_line.split(" #", 1)[0]
        if stripped_comment.lstrip().startswith("#"):
            continue
        line = stripped_comment.rstrip()
        if not line.strip():
            continue

        indent = len(line) - len(line.lstrip(" "))
        kv = _split_kv(line.strip())
        if kv is None:
            raise ValueError(f"Invalid YAML line: {raw_line}")
        key, val = kv

        while len(stack) > 1 and stack[-1][0] >= indent:
            stack.pop()

        parent = stack[-1][1]
        if val == "":
            child: Dict[str, Any] = {}
            parent[key] = child
            stack.append((indent, child))
        else:
            parsed_val: Any = _unquote(val)
            if isinstance(parsed_val, str) and parsed_val.isdigit():
                parsed_val = int(parsed_val)
            parent[key] = parsed_val

    return root


def load_config(config_path: Path = CONFIG_FILE) -> Dict[str, Any]:
    """Load cli-config.yaml using PyYAML when installed, or built-in fallback."""
    if not config_path.is_file():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    raw_text = config_path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(raw_text)
    except ImportError:
        data = _parse_yaml_fallback(raw_text)

    if not isinstance(data, dict) or "tools" not in data or not isinstance(data["tools"], dict):
        raise ValueError(f"Invalid config structure in {config_path}")
    return data


def configured_version(spec: Dict[str, Any], plat: str) -> str:
    asset = spec.get("assets", {}).get(plat)
    if asset is None:
        return ""
    return str(asset.get("version", spec["version"])).strip()


def fetch_bytes(url: str, headers: Optional[Dict[str, str]] = None, timeout: int = 60) -> bytes:
    """Download bytes from a URL using environment HTTP(S) proxies when set."""
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)

    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_text(url: str, headers: Optional[Dict[str, str]] = None, timeout: int = 30) -> str:
    return fetch_bytes(url, headers=headers, timeout=timeout).decode("utf-8", errors="replace")


def fetch_json(url: str, headers: Optional[Dict[str, str]] = None, timeout: int = 30) -> Any:
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    return json.loads(fetch_text(url, headers=req_headers, timeout=timeout))


def _github_headers() -> Dict[str, str]:
    headers: Dict[str, str] = {"Accept": "application/vnd.github+json"}
    gh_token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if gh_token:
        headers["Authorization"] = f"Bearer {gh_token}"
    return headers


def query_latest_version(tool_id: str, tool_spec: Dict[str, Any]) -> str:
    """Query the upstream latest stable version for a tool definition."""
    source = tool_spec.get("source") or {}
    src_type = source.get("type")

    if src_type == "github-release":
        repo = source["repo"]
        data = fetch_json(
            f"https://api.github.com/repos/{repo}/releases/latest",
            headers=_github_headers(),
        )
        tag = str(data.get("tag_name", "")).strip()
        return tag.lstrip("v")

    if src_type == "github-tags":
        repo = source["repo"]
        data = fetch_json(
            f"https://api.github.com/repos/{repo}/tags?per_page=10",
            headers=_github_headers(),
        )
        if not isinstance(data, list) or not data:
            raise ValueError(f"No tags returned for {repo}")
        tag = str(data[0].get("name", "")).strip()
        return tag.lstrip("v")

    if src_type == "npm":
        package = source["package"]
        data = fetch_json(f"https://registry.npmjs.org/{package}/latest")
        return str(data.get("version", "")).strip().lstrip("v")

    if src_type == "pypi":
        package = source["package"]
        data = fetch_json(f"https://pypi.org/pypi/{package}/json")
        return str(data.get("info", {}).get("version", "")).strip().lstrip("v")

    if src_type == "text-url":
        url = source["url"]
        text = fetch_text(url).strip()
        pattern = source.get("regex") or r"(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)"
        match = re.search(pattern, text)
        if not match:
            raise ValueError(f"Could not parse version for {tool_id} from {url}")
        return match.group(1)

    raise ValueError(f"Unsupported source.type '{src_type}' for tool '{tool_id}'")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_checksum(archive_path: Path, checksum_url: str) -> bool:
    """Verify archive SHA-256 against an upstream checksum file."""
    text = fetch_text(checksum_url)
    actual = sha256_file(archive_path).lower()
    filename = archive_path.name

    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) == 1 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            expected = parts[0].lower()
            if actual != expected:
                raise ValueError(f"Checksum mismatch for {filename}: expected {expected}, got {actual}")
            return True
        if len(parts) >= 2 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            candidate_name = parts[-1].lstrip("*./")
            if Path(candidate_name).name == filename:
                expected = parts[0].lower()
                if actual != expected:
                    raise ValueError(f"Checksum mismatch for {filename}: expected {expected}, got {actual}")
                return True

    raise ValueError(f"No matching SHA-256 entry found for {filename} in {checksum_url}")


def extract_asset(archive_path: Path, dest_dir: Path, bin_rel_path: str) -> Path:
    """Extract archive/installer (or copy single binary) into dest_dir and return the executable path."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    lower_name = archive_path.name.lower()

    if lower_name.endswith(".zip"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            zf.extractall(dest_dir)
    elif lower_name.endswith((".tar.gz", ".tgz")):
        with tarfile.open(archive_path, "r:gz") as tf:
            tf.extractall(dest_dir, filter="data")
    elif lower_name.endswith(".msi"):
        subprocess.run(
            ["msiexec", "/a", str(archive_path), "/qn", f"TARGETDIR={dest_dir}"],
            check=True,
        )
    elif lower_name.endswith(".pkg"):
        expanded_dir = dest_dir / "expanded"
        subprocess.run(
            ["pkgutil", "--expand-full", str(archive_path), str(expanded_dir)],
            check=True,
        )
    else:
        target_bin = dest_dir / Path(bin_rel_path).name
        shutil.copy2(archive_path, target_bin)
        return target_bin

    bin_path = dest_dir / Path(bin_rel_path)
    if not bin_path.is_file():
        exe_name = Path(bin_rel_path).name
        matches = [path for path in dest_dir.rglob(exe_name) if path.is_file()]
        if len(matches) != 1:
            raise FileNotFoundError(f"Cannot uniquely locate '{bin_rel_path}' in {archive_path.name}")
        bin_path = matches[0]

    return bin_path


def ensure_executable(path: Path) -> None:
    if not sys.platform.startswith("win"):
        mode = path.stat().st_mode
        path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
