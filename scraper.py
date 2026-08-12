# -*- coding: utf-8 -*-
"""
政府電子採購網（三代）標案爬蟲核心模組
======================================
功能：依「指定機關名稱」查詢「等標期內」的招標公告。

可被桌面 UI（app.py）匯入，也可單獨以命令列執行。

官網入口：https://web.pcc.gov.tw/pis/
招標查詢：https://web.pcc.gov.tw/prkms/tender/common/basic/indexTenderBasic
"""

from __future__ import annotations

import csv
import re
import time
from datetime import datetime
from typing import Callable, Dict, List, Optional
from urllib.parse import urljoin

import requests
import urllib3
from bs4 import BeautifulSoup

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# True：結果必須「包含」設定的機關名稱（避免關鍵字過寬）
STRICT_AGENCY_MATCH = True

# 每次查詢間隔（秒）
REQUEST_INTERVAL_SEC = 3

PAGE_SIZE = 100
MAX_PAGES = 20

BASE_URL = "https://web.pcc.gov.tw"
INDEX_URL = f"{BASE_URL}/prkms/tender/common/basic/indexTenderBasic"
SEARCH_URL = f"{BASE_URL}/prkms/tender/common/basic/readTenderBasic"
PAGE_PARAM = "d-49738-p"

CSV_HEADERS = [
    "項次",
    "機關名稱",
    "標案案號",
    "標案名稱",
    "傳輸次數",
    "招標方式",
    "採購性質",
    "公告日期",
    "截止投標",
    "預算金額",
    "詳情網址",
]

ProgressCallback = Optional[Callable[[str], None]]


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clean_text(text: str) -> str:
    return " ".join((text or "").replace("\xa0", " ").replace("　", " ").split()).strip()


def _extract_tender_name(cell) -> str:
    """標案名稱優先從檢視連結 title / pageCode2Img 取得。"""
    for link in cell.find_all("a", href=True):
        title = link.get("title") or ""
        if "標案名稱" in title:
            name = title.split("標案名稱", 1)[-1].lstrip(" :：").strip()
            if name:
                return name

    script_text = " ".join(s.get_text() for s in cell.find_all("script"))
    m = re.search(r'pageCode2Img\(\s*"((?:\\.|[^"\\])*)"\s*\)', script_text)
    if m:
        return m.group(1).replace(r"\"", '"').replace(r"\\", "\\")

    return _clean_text(cell.get_text(" ", strip=True))


def _extract_case_no(cell) -> str:
    raw = cell.get_text("\n", strip=True)
    first_line = raw.split("\n", 1)[0] if raw else ""
    first_line = re.sub(r"\s*\(更正公告\)\s*", "", first_line)
    return _clean_text(first_line)


def build_payload(agency_name: str, page: int = 1) -> Dict[str, str]:
    """組出三代招標查詢表單參數（等標期內）。"""
    payload: Dict[str, str] = {
        "pageSize": str(PAGE_SIZE),
        "firstSearch": "true",
        "searchType": "basic",
        "isBinding": "N",
        "isLogIn": "N",
        "orgName": agency_name,
        "orgId": "",
        "tenderName": "",
        "tenderId": "",
        "tenderType": "TENDER_DECLARATION",
        "tenderWay": "TENDER_WAY_ALL_DECLARATION",
        "dateType": "isSpdt",
        "radProctrgCate": "",
        "policyAdvocacy": "",
    }
    if page > 1:
        payload[PAGE_PARAM] = str(page)
    return payload


def parse_result_rows(html: str) -> List[Dict[str, str]]:
    """解析查詢結果表 table#tpam。"""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.select_one("table#tpam")
    if not table:
        return []

    rows: List[Dict[str, str]] = []
    for tr in table.select("tr"):
        tds = tr.find_all("td")
        if len(tds) < 10:
            continue

        detail_link = ""
        view_a = tds[9].find("a", href=True)
        if view_a:
            detail_link = urljoin(BASE_URL, view_a["href"])

        tender_name = ""
        if view_a and view_a.get("title"):
            title = view_a.get("title", "")
            if "標案名稱" in title:
                tender_name = title.split("標案名稱", 1)[-1].lstrip(" :：").strip()
        if not tender_name:
            tender_name = _extract_tender_name(tds[2])

        rows.append(
            {
                "項次": _clean_text(tds[0].get_text()),
                "機關名稱": _clean_text(tds[1].get_text()),
                "標案案號": _extract_case_no(tds[2]),
                "標案名稱": tender_name,
                "傳輸次數": _clean_text(tds[3].get_text()),
                "招標方式": _clean_text(tds[4].get_text()),
                "採購性質": _clean_text(tds[5].get_text()),
                "公告日期": _clean_text(tds[6].get_text()),
                "截止投標": _clean_text(tds[7].get_text()),
                "預算金額": _clean_text(tds[8].get_text()),
                "詳情網址": detail_link,
            }
        )
    return rows


def parse_total_count(html: str) -> Optional[int]:
    m = re.search(r"共有\s*<span[^>]*>\s*(\d+)\s*</span>\s*筆資料", html)
    if m:
        return int(m.group(1))
    m = re.search(r"共有\s*(\d+)\s*筆資料", html)
    return int(m.group(1)) if m else None


def filter_by_agency(
    rows: List[Dict[str, str]],
    agency_name: str,
    *,
    strict: bool = STRICT_AGENCY_MATCH,
) -> List[Dict[str, str]]:
    """二次過濾：機關名稱需包含設定關鍵字。"""
    if not strict:
        return rows
    keyword = agency_name.strip()
    return [r for r in rows if keyword in r.get("機關名稱", "")]


def query_agency_tenders(
    agency_name: str,
    *,
    strict: bool = STRICT_AGENCY_MATCH,
    progress: ProgressCallback = None,
) -> List[Dict[str, str]]:
    """
    查詢單一機關「等標期內」招標公告，回傳結構化清單。
    供 UI 與 CLI 共用；不會寫檔。
    """
    agency_name = agency_name.strip()
    if not agency_name:
        return []

    def log(msg: str) -> None:
        if progress:
            progress(msg)

    log(f"[{_now()}] 查詢「{agency_name}」等標期內招標公告…")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Referer": INDEX_URL,
    }

    all_rows: List[Dict[str, str]] = []

    with requests.Session() as session:
        index_resp = session.get(INDEX_URL, headers=headers, verify=False, timeout=30)
        index_resp.raise_for_status()

        total_count: Optional[int] = None

        for page in range(1, MAX_PAGES + 1):
            payload = build_payload(agency_name, page=page)
            resp = session.post(
                SEARCH_URL,
                headers=headers,
                data=payload,
                verify=False,
                timeout=60,
            )
            resp.raise_for_status()
            html = resp.content.decode("utf-8", errors="replace")

            if total_count is None:
                total_count = parse_total_count(html)
                if total_count is not None:
                    log(f"官網共 {total_count} 筆（關鍵字：{agency_name}）")

            page_rows = parse_result_rows(html)
            if not page_rows:
                break

            all_rows.extend(page_rows)
            log(f"已擷取第 {page} 頁：{len(page_rows)} 筆")

            if total_count is not None and len(all_rows) >= total_count:
                break
            if len(page_rows) < PAGE_SIZE:
                break

            time.sleep(1)

    filtered = filter_by_agency(all_rows, agency_name, strict=strict)
    if strict and len(filtered) != len(all_rows):
        log(f"嚴格比對後保留 {len(filtered)} 筆")

    for idx, row in enumerate(filtered, start=1):
        row["項次"] = str(idx)

    log(f"「{agency_name}」完成：{len(filtered)} 筆")
    return filtered


def query_multiple_agencies(
    agencies: List[str],
    *,
    strict: bool = STRICT_AGENCY_MATCH,
    interval_sec: float = REQUEST_INTERVAL_SEC,
    progress: ProgressCallback = None,
) -> Dict[str, List[Dict[str, str]]]:
    """
    依序查詢多個機關，回傳 {機關名稱: 標案列表}。
    """
    results: Dict[str, List[Dict[str, str]]] = {}
    cleaned = [a.strip() for a in agencies if a and a.strip()]

    for i, agency in enumerate(cleaned):
        results[agency] = query_agency_tenders(
            agency,
            strict=strict,
            progress=progress,
        )
        if i < len(cleaned) - 1:
            time.sleep(interval_sec)

    return results


def save_to_csv(rows: List[Dict[str, str]], agency_name: str, directory: str = ".") -> Optional[str]:
    """將標案清單寫入 CSV，成功回傳檔名。"""
    if not rows:
        return None

    date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = re.sub(r'[\\/:*?"<>|]', "_", agency_name)
    filename = f"{directory.rstrip('/\\\\')}/{safe_name}_等標期標案_{date_str}.csv"

    with open(filename, "w", newline="", encoding="utf-8-sig") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=CSV_HEADERS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in CSV_HEADERS})

    return filename


def fetch_pcc_data(agency_name: str) -> None:
    """相容舊介面：查詢並輸出 CSV（命令列用）。"""
    try:
        rows = query_agency_tenders(agency_name, progress=print)
        if not rows:
            print(
                f"目前沒有符合「{agency_name}」且在等標期內的招標案件。"
                f"（可能該機關此刻無進行中標案，或關鍵字需再調整）\n"
            )
            return
        filename = save_to_csv(rows, agency_name)
        print(f"完成！已將 {len(rows)} 筆標案存入「{filename}」")
        print("-" * 40)
    except requests.RequestException as e:
        print(f"網路請求失敗：{e}\n")
    except Exception as e:
        print(f"抓取過程發生錯誤：{e}\n")


if __name__ == "__main__":
    import schedule

    # 命令列模式：預設機關（建議改由 UI / agencies.json 管理）
    target_agencies = ["經濟部水利署水利規劃分署"]

    def job() -> None:
        print("===" * 15)
        print(f"[{_now()}] 開始批次查詢，共 {len(target_agencies)} 個機關")
        for agency in target_agencies:
            fetch_pcc_data(agency)
            time.sleep(REQUEST_INTERVAL_SEC)

    print("=== 啟動政府電子採購網（等標期）爬蟲（命令列）===")
    print("提示：桌面介面請執行  python app.py")
    job()

    schedule.every().day.at("10:00").do(job)
    schedule.every().day.at("15:00").do(job)
    print("=== 進入自動排程待命（Ctrl+C 結束）===")
    while True:
        schedule.run_pending()
        time.sleep(30)
