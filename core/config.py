"""Configuration loading and binary auto-discovery for ai-quota-meter.

All personal paths, subscription notes, and custom portrait directories live ONLY in
the user's local private config file (never committed to Git).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any


DEFAULT_CONFIG: dict[str, Any] = {
    "refresh_interval_seconds": 180,
    "cache_ttl_seconds": 60,
    "agy_bin": "",
    "codex_bin": "",
    "ollama_base_url": "http://127.0.0.1:11434",
    "ollama_target_model": "",
    "codex_cache_path": "",
    "budget_json_path": "",
    "portraits_dir": "",
    "enable_cloud_probes": True,
    "auto_start_desktop_widget": False,
    "subscriptions": [],
}


def default_user_config_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return base / "ai-quota-meter" / "config.json"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "ai-quota-meter" / "config.json"


def _candidate_config_paths(explicit_path: str | Path | None = None) -> list[Path]:
    paths: list[Path] = []
    if explicit_path:
        paths.append(Path(explicit_path))
    env_path = os.environ.get("AI_QUOTA_METER_CONFIG", "").strip()
    if env_path:
        paths.append(Path(env_path))
    paths.append(default_user_config_path())
    paths.append(Path(__file__).resolve().parent.parent / "config.json")
    return paths


def load_config(explicit_path: str | Path | None = None) -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    cfg["config_source"] = None
    for path in _candidate_config_paths(explicit_path):
        try:
            if path.is_file():
                raw = json.loads(path.read_text("utf-8-sig"))
                if isinstance(raw, dict):
                    cfg.update(raw)
                    cfg["config_source"] = str(path)
                    break
        except (OSError, ValueError):
            continue

    # Environment variable overrides (useful inside plugin manifests or CI)
    if os.environ.get("AGY_BIN"):
        cfg["agy_bin"] = os.environ["AGY_BIN"].strip()
    if os.environ.get("CODEX_BIN"):
        cfg["codex_bin"] = os.environ["CODEX_BIN"].strip()
    if os.environ.get("OLLAMA_HOST"):
        host = os.environ["OLLAMA_HOST"].strip()
        if host and not host.startswith(("http://", "https://")):
            host = "http://" + host
        cfg["ollama_base_url"] = host.rstrip("/")
    if os.environ.get("AI_QUOTA_METER_LOCAL_ONLY", "").strip() in ("1", "true", "yes"):
        cfg["enable_cloud_probes"] = False
    if os.environ.get("AI_QUOTA_METER_AUTO_START_WIDGET", "").strip() in ("1", "true", "yes"):
        cfg["auto_start_desktop_widget"] = True

    cfg["refresh_interval_seconds"] = max(30, int(cfg.get("refresh_interval_seconds") or 180))
    cfg["cache_ttl_seconds"] = max(15, int(cfg.get("cache_ttl_seconds") or 60))
    return cfg


def find_agy_bin(cfg: dict[str, Any]) -> Path | None:
    configured = str(cfg.get("agy_bin") or "").strip()
    if configured:
        p = Path(configured).expanduser()
        if p.is_file():
            return p
    found = shutil.which("agy")
    if found:
        return Path(found)
    candidates: list[Path] = [
        Path.home() / ".local" / "bin" / ("agy.exe" if sys.platform == "win32" else "agy"),
        Path.home() / ".antigravity" / "bin" / ("agy.exe" if sys.platform == "win32" else "agy"),
    ]
    if sys.platform == "win32":
        local_app = Path(os.environ.get("LOCALAPPDATA") or "")
        candidates.extend([
            local_app / "AntigravityCLI" / "bin" / "agy.exe",
            Path("C:/AntigravityCLI/bin/agy.exe"),
            Path("D:/AntigravityCLI/bin/agy.exe"),
        ])
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def find_codex_bin(cfg: dict[str, Any]) -> Path | None:
    configured = str(cfg.get("codex_bin") or "").strip()
    if configured:
        p = Path(configured).expanduser()
        if p.is_file():
            return p
    found = shutil.which("codex")
    if found:
        return Path(found)
    if sys.platform == "win32":
        local_root = Path(os.environ.get("LOCALAPPDATA") or "") / "OpenAI" / "Codex" / "bin"
        if local_root.is_dir():
            bins = [p for p in local_root.glob("*/codex.exe") if p.is_file() and not p.is_symlink()]
            if bins:
                bins.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                return bins[0]
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", "(Get-AppxPackage OpenAI.Codex).InstallLocation"],
                capture_output=True,
                text=True,
                timeout=4,
                creationflags=flags,
            )
            install_loc = proc.stdout.strip()
            if install_loc:
                cand = Path(install_loc) / "app" / "resources" / "codex.exe"
                if cand.is_file():
                    return cand
        except (OSError, subprocess.SubprocessError):
            pass
    return None
