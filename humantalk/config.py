"""Where HumanTalk keeps its settings and downloads.

``humantalk install`` records the chosen backend here, so ``humantalk polish`` needs no flags afterwards.
Command-line flags always override the saved settings.
"""
import json
import os
from pathlib import Path


def config_path() -> Path:
    if os.environ.get("HUMANTALK_CONFIG"):
        return Path(os.environ["HUMANTALK_CONFIG"]).expanduser()
    if os.name == "nt" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "humantalk" / "config.json"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "humantalk" / "config.json"


def cache_dir() -> Path:
    """llama-server logs, the llama.cpp build fetched by the installer, and GGUFs downloaded for Ollama."""
    return Path(os.environ.get("HUMANTALK_CACHE") or Path.home() / ".cache" / "humantalk").expanduser()


def load() -> dict:
    try:
        return json.loads(config_path().read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def save(cfg: dict) -> Path:
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p
