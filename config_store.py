# -*- coding: utf-8 -*-
"""
機關清單設定檔讀寫。
預設路徑：與程式（或 EXE）同目錄的 agencies.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List


def app_dir() -> Path:
    """取得可寫入的應用目錄（EXE 旁邊，或原始碼目錄）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


CONFIG_PATH = app_dir() / "agencies.json"

DEFAULT_CONFIG: Dict[str, Any] = {
    "agencies": [
        "經濟部水利署水利規劃分署",
        "經濟部水利署",
    ],
    "strict_match": True,
}


def load_config(path: Path | None = None) -> Dict[str, Any]:
    """讀取設定；檔案不存在時寫入預設值。"""
    path = path or (app_dir() / "agencies.json")
    if not path.exists():
        save_config(DEFAULT_CONFIG, path)
        return dict(DEFAULT_CONFIG)

    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    agencies = data.get("agencies") or []
    if not isinstance(agencies, list):
        agencies = []

    return {
        "agencies": [str(a).strip() for a in agencies if str(a).strip()],
        "strict_match": bool(data.get("strict_match", True)),
    }


def save_config(config: Dict[str, Any], path: Path | None = None) -> None:
    """儲存設定到 JSON。"""
    path = path or (app_dir() / "agencies.json")
    payload = {
        "agencies": list(config.get("agencies") or []),
        "strict_match": bool(config.get("strict_match", True)),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def get_agencies(path: Path | None = None) -> List[str]:
    return load_config(path)["agencies"]
