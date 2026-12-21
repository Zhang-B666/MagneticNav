from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
from typing import Any

import yaml


PROJECT_ROOT = Path(os.environ.get("GUIDE_MAP_PROJECT_ROOT", str(Path(__file__).resolve().parents[2]))).absolute()


def _runtime_root() -> Path:
    """Return the relocatable ASCII project path used by native dependencies."""
    return PROJECT_ROOT


def load_config(path: str | Path) -> dict[str, Any]:
    config_path = Path(path)
    if not config_path.is_absolute():
        config_path = (PROJECT_ROOT / config_path).resolve()
    with config_path.open("r", encoding="utf-8") as stream:
        config = yaml.safe_load(stream)
    config["_config_path"] = str(config_path)
    config["_project_root"] = str(PROJECT_ROOT)
    config["_runtime_root"] = str(_runtime_root())
    return config


def clone_config(config: dict[str, Any]) -> dict[str, Any]:
    return deepcopy(config)


def resolve_project_path(config: dict[str, Any], value: str | Path) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    return Path(config.get("_project_root", PROJECT_ROOT)) / path
