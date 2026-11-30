#!/usr/bin/env python3
"""Local CLI installer and manager for Windows x64 and macOS arm64."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from common import (
    CONFIG_FILE,
    configured_version,
    EXEC_DIR,
    detect_platform,
    ensure_executable,
    extract_asset,
    fetch_bytes,
    load_config,
    log,
    sha256_file,
    verify_checksum,
)


META_FILENAME = ".cli-meta.json"


def platform_dir(plat: str) -> Path:
    return EXEC_DIR / plat


def platform_bin_dir(plat: str) -> Path:
    return platform_dir(plat) / "bin"


def tool_install_dir(plat: str, tool_id: str) -> Path:
    return platform_dir(plat) / tool_id


def read_installed_meta(plat: str, tool_id: str) -> Optional[Dict[str, Any]]:
    meta_file = tool_install_dir(plat, tool_id) / META_FILENAME
    if not meta_file.is_file():
        return None
    try:
        return json.loads(meta_file.read_text(encoding="utf-8"))
    except Exception:
        return None


def write_shim(plat: str, tool_id: str, target_bin: Path) -> Path:
    """Create a shim in cli-exec/<platform>/bin/ pointing to the tool executable."""
    bin_dir = platform_bin_dir(plat)
    bin_dir.mkdir(parents=True, exist_ok=True)
    rel_target = os.path.relpath(target_bin, bin_dir)

    if plat.startswith("windows"):
        shim_path = bin_dir / f"{tool_id}.cmd"
        win_rel = rel_target.replace("/", "\\")
        interpreter = f'"{sys.executable}" ' if target_bin.suffix == '.py' else ''
        content = f'@echo off\n{interpreter}"%~dp0{win_rel}" %*\n'
        shim_path.write_text(content, encoding="utf-8")
        return shim_path

    shim_path = bin_dir / tool_id
    if shim_path.is_symlink() or shim_path.exists():
        shim_path.unlink()
    shim_path.symlink_to(Path(rel_target))
    return shim_path


def _stage_npm_package(stage_dir: Path, package: str, version: str, bin_rel: str) -> Path:
    stage_dir.mkdir(parents=True, exist_ok=True)
    npm_cmd = shutil.which("npm.cmd" if sys.platform.startswith("win") else "npm")
    if not npm_cmd:
        raise RuntimeError(f"Installing {package} requires Node.js and npm on PATH")
    pkg_spec = f"{package}@{version}"
    log("NPM", f"Installing {pkg_spec} into isolated directory")
    subprocess.run(
        [
            npm_cmd,
            "install",
            "--prefix",
            str(stage_dir),
            "--no-fund",
            "--no-audit",
            pkg_spec,
        ],
        check=True,
    )
    bin_path = stage_dir / Path(bin_rel)
    if not bin_path.exists():
        raise FileNotFoundError(f"Expected npm binary '{bin_rel}' not found after installing {pkg_spec}")
    return bin_path


def _stage_pypi_package(stage_dir: Path, package: str, version: str, bin_rel: str) -> Path:
    stage_dir.mkdir(parents=True, exist_ok=True)
    pkg_spec = f"{package}=={version}"
    log("PYPI", f"Installing {pkg_spec} into a private package directory")
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
         "--target", str(stage_dir / "packages"), pkg_spec],
        check=True,
    )
    bin_path = stage_dir / Path(bin_rel)
    # pip's console scripts embed the install-time interpreter path. Resolve the
    # official entry point relative to this launcher after staging instead.
    bin_path.write_text(
        '#!/usr/bin/env python3\nimport sys\nfrom pathlib import Path\n'
        'from importlib.metadata import distribution\n'
        'sys.path.insert(0, str(Path(__file__).resolve().parent / "packages"))\n'
        f'entry, = distribution({package!r}).entry_points.select(group="console_scripts", name={bin_path.stem!r})\n'
        'sys.exit(entry.load()())\n', encoding="utf-8"
    )
    return bin_path


def install_or_update_tool(
    tool_id: str,
    tool_spec: Dict[str, Any],
    plat: str,
    force: bool = False,
) -> bool:
    """Download/install, verify, and shim one CLI tool for the current platform."""
    target_version = configured_version(tool_spec, plat)
    assets = tool_spec.get("assets") or {}
    asset_spec = assets.get(plat)
    if not asset_spec:
        log("SKIP", f"{tool_id}: no asset configured for {plat}")
        return False

    installed = read_installed_meta(plat, tool_id)
    if installed and installed.get("version") == target_version and not force:
        exe_rel = installed.get("bin_rel")
        exe_path = tool_install_dir(plat, tool_id) / exe_rel if exe_rel else None
        if exe_path and exe_path.exists():
            write_shim(plat, tool_id, exe_path)
            log("OK", f"{tool_id} {target_version} is already installed")
            return True

    asset_type = str(asset_spec.get("type", "archive")).strip()
    bin_rel = str(asset_spec["bin"]).format(version=target_version)

    platform_dir(plat).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=platform_dir(plat), prefix=f".{tool_id}-") as tmp_root:
        tmp_path = Path(tmp_root)
        stage_dir = tmp_path / "extracted"

        if asset_type == "npm":
            package = str(asset_spec["package"])
            extracted_bin = _stage_npm_package(stage_dir, package, target_version, bin_rel)
            source_ref = f"npm:{package}@{target_version}"
            digest = ""
        elif asset_type == "pypi":
            package = str(asset_spec["package"])
            extracted_bin = _stage_pypi_package(stage_dir, package, target_version, bin_rel)
            source_ref = f"pypi:{package}=={target_version}"
            digest = ""
        else:
            url = str(asset_spec["url"]).format(version=target_version)
            checksum_url = asset_spec.get("checksum_url")
            if checksum_url:
                checksum_url = str(checksum_url).format(version=target_version)

            filename = url.split("?")[0].rstrip("/").split("/")[-1]
            log("DOWNLOAD", f"{tool_id} {target_version} <- {url}")
            archive_path = tmp_path / filename
            archive_path.write_bytes(fetch_bytes(url))

            if checksum_url:
                verify_checksum(archive_path, checksum_url)
                log("VERIFY", f"{tool_id}: SHA-256 verified against upstream checksums")

            extracted_bin = extract_asset(archive_path, stage_dir, bin_rel)
            source_ref = url
            digest = sha256_file(archive_path)

        ensure_executable(extracted_bin)
        actual_bin_rel = extracted_bin.relative_to(stage_dir).as_posix()

        meta = {
            "id": tool_id,
            "name": tool_spec.get("name", tool_id),
            "version": target_version,
            "platform": plat,
            "type": asset_type,
            "source": source_ref,
            "sha256": digest,
            "bin_rel": actual_bin_rel,
        }
        (stage_dir / META_FILENAME).write_text(
            json.dumps(meta, indent=2) + "\n", encoding="utf-8"
        )

        dest_dir = tool_install_dir(plat, tool_id)
        backup_dir = platform_dir(plat) / f".{tool_id}.prev"
        if backup_dir.exists():
            shutil.rmtree(backup_dir)

        dest_dir.parent.mkdir(parents=True, exist_ok=True)
        if dest_dir.exists():
            dest_dir.rename(backup_dir)

        try:
            shutil.move(str(stage_dir), str(dest_dir))
        except Exception:
            if backup_dir.exists() and not dest_dir.exists():
                backup_dir.rename(dest_dir)
            raise

        final_bin = dest_dir / Path(actual_bin_rel)
        ensure_executable(final_bin)
        shim = write_shim(plat, tool_id, final_bin)
        log("INSTALLED", f"{tool_id} {target_version} -> {shim}")
        return True


def setup_path(plat: str) -> None:
    """Ensure cli-exec/<platform>/bin exists and register it in the user's PATH."""
    bin_dir = platform_bin_dir(plat).resolve()
    bin_dir.mkdir(parents=True, exist_ok=True)

    cli_script = Path(__file__).resolve()
    if plat.startswith("windows"):
        wrapper = bin_dir / "cli.cmd"
        wrapper.write_text(f'@echo off\r\npy "{cli_script}" %*\r\n', encoding="utf-8")
        _add_windows_user_path(str(bin_dir))
    else:
        wrapper = bin_dir / "cli"
        wrapper.write_text(
            f'#!/usr/bin/env sh\nexec python3 "{cli_script}" "$@"\n', encoding="utf-8"
        )
        ensure_executable(wrapper)
        _add_macos_user_path(bin_dir)


def _add_windows_user_path(bin_dir_str: str) -> None:
    import winreg  # type: ignore

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE
    ) as key:
        try:
            current_path, reg_type = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            current_path, reg_type = "", winreg.REG_EXPAND_SZ

        entries = [p.strip() for p in current_path.split(";") if p.strip()]
        norm_target = os.path.normcase(os.path.normpath(bin_dir_str))
        if any(os.path.normcase(os.path.normpath(p)) == norm_target for p in entries):
            log("PATH", f"Already in Windows user PATH: {bin_dir_str}")
            return

        new_entries = [bin_dir_str] + entries
        winreg.SetValueEx(key, "Path", 0, reg_type, ";".join(new_entries))
        log("PATH", f"Added to Windows user PATH (restart terminal to take effect): {bin_dir_str}")


def _add_macos_user_path(bin_dir: Path) -> None:
    zshrc = Path.home() / ".zshrc"
    export_line = f'export PATH="{bin_dir}:$PATH"'
    marker = "# cli-manager path"

    existing = zshrc.read_text(encoding="utf-8") if zshrc.is_file() else ""
    if str(bin_dir) in existing:
        log("PATH", f"Already configured in {zshrc}: {bin_dir}")
        return

    block = f"\n{marker}\n{export_line}\n"
    with zshrc.open("a", encoding="utf-8") as fh:
        fh.write(block)
    log("PATH", f"Appended PATH entry to {zshrc} (run `source ~/.zshrc` or restart terminal)")


def cmd_list(config: Dict[str, Any], plat: str, as_json: bool = False) -> int:
    tools = config["tools"]
    rows: List[Dict[str, Any]] = []
    for tool_id, spec in tools.items():
        meta = read_installed_meta(plat, tool_id)
        rows.append(
            {
                "id": tool_id,
                "name": spec.get("name", tool_id),
                "configured_version": configured_version(spec, plat),
                "installed_version": meta.get("version") if meta else None,
                "official": spec.get("official", ""),
            }
        )

    if as_json:
        print(json.dumps({"platform": plat, "tools": rows}, indent=2))
        return 0

    print(f"Platform: {plat}\n")
    print(f"{'TOOL':<12} {'CONFIGURED':<14} {'INSTALLED':<14} {'OFFICIAL URL'}")
    print("-" * 76)
    for r in rows:
        inst = r["installed_version"] or "-"
        print(f"{r['id']:<12} {r['configured_version']:<14} {inst:<14} {r['official']}")
    return 0


def cmd_doctor(config: Dict[str, Any], plat: str, as_json: bool = False) -> int:
    bin_dir = platform_bin_dir(plat).resolve()
    path_entries = [
        os.path.normcase(os.path.normpath(p))
        for p in os.environ.get("PATH", "").split(os.pathsep)
        if p.strip()
    ]
    bin_in_path = os.path.normcase(os.path.normpath(str(bin_dir))) in path_entries

    report_tools: List[Dict[str, Any]] = []
    for tool_id, spec in config["tools"].items():
        meta = read_installed_meta(plat, tool_id)
        resolved = shutil.which(tool_id)
        expected_shim = bin_dir / (f"{tool_id}.cmd" if plat.startswith("windows") else tool_id)
        shadows = (
            resolved is not None
            and expected_shim.exists()
            and os.path.normcase(os.path.normpath(resolved))
            != os.path.normcase(os.path.normpath(str(expected_shim)))
        )
        report_tools.append(
            {
                "id": tool_id,
                "configured_version": configured_version(spec, plat),
                "installed_version": meta.get("version") if meta else None,
                "shim_exists": expected_shim.exists(),
                "which": resolved,
                "shadowed_by_other_path": shadows,
            }
        )

    payload = {
        "platform": plat,
        "bin_dir": str(bin_dir),
        "bin_dir_in_current_path": bin_in_path,
        "tools": report_tools,
    }

    if as_json:
        print(json.dumps(payload, indent=2))
        return 0

    log("DOCTOR", f"Platform: {plat}")
    log("DOCTOR", f"Shim directory: {bin_dir} (in current PATH: {bin_in_path})")
    for item in report_tools:
        status = item["installed_version"] or "not installed"
        note = ""
        if item["shadowed_by_other_path"]:
            note = f" [WARN: shadowed by {item['which']}]"
        elif item["which"]:
            note = f" -> {item['which']}"
        print(f"  - {item['id']:<10} configured={item['configured_version']:<12} installed={status:<14}{note}")
    return 0


def resolve_target_tools(
    config: Dict[str, Any], names: List[str], include_all: bool
) -> List[str]:
    tools = config["tools"]
    if include_all or not names or names == ["all"]:
        return list(tools.keys())
    unknown = [n for n in names if n not in tools]
    if unknown:
        raise ValueError(f"Unknown tool(s) in cli-config.yaml: {', '.join(unknown)}")
    return names


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cli",
        description="Unified CLI manager for Windows x64 and macOS arm64.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_setup = sub.add_parser("setup-path", help="Create bin directory and add it to user PATH")
    p_setup.add_argument("--platform", help="Override detected platform")

    p_install = sub.add_parser("install", help="Install configured version of CLI tool(s)")
    p_install.add_argument("tools", nargs="*", help="Tool IDs to install (or omit / 'all' for all)")
    p_install.add_argument("--all", action="store_true", help="Install all configured tools")
    p_install.add_argument("--force", action="store_true", help="Reinstall even if version matches")
    p_install.add_argument("--platform", help="Override detected platform")

    p_update = sub.add_parser("update", help="Update CLI tool(s) to the version in cli-config.yaml")
    p_update.add_argument("tools", nargs="*", help="Tool IDs to update (or omit / 'all' for all)")
    p_update.add_argument("--all", action="store_true", help="Update all configured tools")
    p_update.add_argument("--force", action="store_true", help="Force re-download even if version matches")
    p_update.add_argument("--platform", help="Override detected platform")

    p_list = sub.add_parser("list", help="List configured and installed CLI versions")
    p_list.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    p_list.add_argument("--platform", help="Override detected platform")

    p_doctor = sub.add_parser("doctor", help="Check PATH, shims, and version alignment")
    p_doctor.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    p_doctor.add_argument("--platform", help="Override detected platform")

    args = parser.parse_args(argv)
    plat = args.platform or detect_platform()
    config = load_config(CONFIG_FILE)

    if args.command == "setup-path":
        setup_path(plat)
        return 0

    if args.command == "list":
        return cmd_list(config, plat, as_json=args.json)

    if args.command == "doctor":
        return cmd_doctor(config, plat, as_json=args.json)

    if args.command in ("install", "update"):
        targets = resolve_target_tools(config, args.tools, args.all)
        for tool_id in targets:
            install_or_update_tool(
                tool_id=tool_id,
                tool_spec=config["tools"][tool_id],
                plat=plat,
                force=args.force,
            )
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
