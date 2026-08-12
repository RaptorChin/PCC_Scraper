# -*- coding: utf-8 -*-
"""
機關清單設定檔讀寫。
預設路徑：與程式同目錄的 agencies.json
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

CONFIG_PATH = Path(__file__).resolve().parent / "agencies.json"

DEFAULT_CONFIG: Dict[str, Any] = {
    "agencies": [
        "經濟部水利署水利規劃分署",
        "經濟部水利署",
    ],
    "strict_match": True,
}


def load_config(path: Path = CONFIG_PATH) -> Dict[str, Any]:
    """讀取設定；檔案不存在時寫入預設值。"""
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


def save_config(config: Dict[str, Any], path: Path = CONFIG_PATH) -> None:
    """儲存設定到 JSON。"""
    payload = {
        "agencies": list(config.get("agencies") or []),
        "strict_match": bool(config.get("strict_match", True)),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def get_agencies(path: Path = CONFIG_PATH) -> List[str]:
    return load_config(path)["agencies"]
