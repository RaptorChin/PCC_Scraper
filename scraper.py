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
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urljoin, urlparse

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
ORG_INDEX_URL = f"{BASE_URL}/prkms/tender/common/orgName/indexTenderOrgName"
ORG_SEARCH_URL = f"{BASE_URL}/prkms/tender/common/orgName/search"
DETAIL_URL = f"{BASE_URL}/tps/QueryTender/query/searchTenderDetail"
PAGE_PARAM = "d-49738-p"

CSV_HEADERS = [
    "項次",
    "機關名稱",
    "單位名稱",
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

ProgressCallback = Optional[Callable[[str, Optional[float]], None]]


def _emit_progress(
    callback: ProgressCallback,
    message: str,
    percent: Optional[float] = None,
) -> None:
    """回報進度；percent 為 0–100，相容僅接受訊息的旧 callback。"""
    if not callback:
        return
    try:
        callback(message, percent)
    except TypeError:
        callback(message)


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


def parse_org_fields_from_detail(html: str) -> Dict[str, str]:
    """從標案詳情頁「機關資料」區塊擷取機關名稱、單位名稱。"""
    fields = {"機關名稱": "", "單位名稱": ""}
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", summary="機關資料")
    if table:
        for tr in table.find_all("tr"):
            cells = tr.find_all("td")
            # 一般列：標籤 + 值；或含「機關資料」列標題共 3 格
            if len(cells) == 2:
                label = _clean_text(cells[0].get_text())
                value = _clean_text(cells[1].get_text())
            elif len(cells) >= 3:
                label = _clean_text(cells[1].get_text())
                value = _clean_text(cells[2].get_text())
            else:
                continue
            if label in fields and value:
                fields[label] = value

    # 後備：正則直接抓（避免表格結構變動）
    if not fields["單位名稱"]:
        m = re.search(
            r"單位名稱</td>\s*<td[^>]*>\s*([^<]+)",
            html,
            flags=re.IGNORECASE,
        )
        if m:
            fields["單位名稱"] = _clean_text(m.group(1))
    if not fields["機關名稱"]:
        m = re.search(
            r"機關名稱</td>\s*<td[^>]*>\s*([^<]+)",
            html,
            flags=re.IGNORECASE,
        )
        if m:
            fields["機關名稱"] = _clean_text(m.group(1))
    return fields


def _detail_url_from_selector(url: str) -> str:
    """
    將 /prkms/urlSelector/common/tpam?pk=xxx
    轉成直接的詳情頁，減少中繼轉址失敗。
    """
    if not url:
        return url
    if "searchTenderDetail" in url:
        return url
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    pk = (qs.get("pk") or qs.get("pkPmsMain") or [""])[0]
    if pk:
        return f"{DETAIL_URL}?pkPmsMain={pk}"
    return url


def _fetch_unit_fields(
    url: str,
    headers: Dict[str, str],
) -> Tuple[str, Dict[str, str]]:
    """單筆詳情頁抓取（供執行緒池呼叫）。"""
    detail_url = _detail_url_from_selector(url)
    empty = {"機關名稱": "", "單位名稱": ""}
    try:
        with requests.Session() as session:
            session.headers.update(headers)
            # 先暖身首頁 Cookie，再抓詳情
            session.get(INDEX_URL, verify=False, timeout=20)
            resp = session.get(
                detail_url,
                verify=False,
                timeout=30,
                allow_redirects=True,
            )
            resp.raise_for_status()
            html = resp.content.decode("utf-8", errors="replace")
            fields = parse_org_fields_from_detail(html)
            # 若直連失敗再試原始 urlSelector
            if not fields.get("單位名稱") and detail_url != url:
                resp2 = session.get(url, verify=False, timeout=30, allow_redirects=True)
                resp2.raise_for_status()
                fields = parse_org_fields_from_detail(
                    resp2.content.decode("utf-8", errors="replace")
                )
            return url, fields
    except requests.RequestException:
        return url, empty


def enrich_rows_with_unit_name(
    session: requests.Session,
    rows: List[Dict[str, str]],
    headers: Dict[str, str],
    *,
    progress: ProgressCallback = None,
    local_start: float = 0.0,
    local_end: float = 1.0,
) -> List[Dict[str, str]]:
    """
    依詳情網址補上「單位名稱」（同一網址只請求一次，並行抓取）。
    local_start / local_end：此步驟在整體進度中的比例區間（0–1）。
    """
    if not rows:
        return rows

    unique_urls = list(
        dict.fromkeys(r.get("詳情網址", "") for r in rows if r.get("詳情網址"))
    )
    total = len(unique_urls)
    cache: Dict[str, Dict[str, str]] = {}

    if total == 0:
        return rows

    done = 0
    # 並行抓取細節頁（上限 4），加速且較不易被單一連線卡住
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_fetch_unit_fields, u, headers) for u in unique_urls]
        for fut in as_completed(futures):
            url, fields = fut.result()
            cache[url] = fields
            done += 1
            local_pct = local_start + done / total * (local_end - local_start)
            unit_preview = fields.get("單位名稱") or "（無）"
            _emit_progress(
                progress,
                f"讀取單位名稱（{done}/{total}）… {unit_preview}",
                local_pct * 100,
            )

    for row in rows:
        info = cache.get(row.get("詳情網址", ""), {})
        unit = (info.get("單位名稱") or "").strip()
        # 若詳情頁單位名稱空白，後備填入機關名稱，避免欄位全空
        row["單位名稱"] = unit or row.get("機關名稱", "")

    return rows


def search_org_names(keyword: str, progress: ProgressCallback = None) -> List[Dict[str, str]]:
    """
    查詢採購網「機關名稱」關鍵字，回傳 [{機關代碼, 機關名稱}, ...]。
    """
    keyword = (keyword or "").strip()
    if not keyword:
        return []

    _emit_progress(progress, f"正在查詢機關「{keyword}」…", None)

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Referer": ORG_INDEX_URL,
    }

    with requests.Session() as session:
        session.get(ORG_INDEX_URL, headers=headers, verify=False, timeout=30)
        resp = session.post(
            ORG_SEARCH_URL,
            headers=headers,
            data={"keyWord": keyword},
            verify=False,
            timeout=30,
        )
        resp.raise_for_status()
        html = resp.content.decode("utf-8", errors="replace")

    soup = BeautifulSoup(html, "html.parser")
    results: List[Dict[str, str]] = []
    for tr in soup.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) < 2:
            continue
        org_id = _clean_text(tds[0].get_text())
        org_name = _clean_text(tds[1].get_text())
        # 過濾表頭與導覽列雜訊
        if not org_id or not org_name:
            continue
        if org_id in ("機關代碼", "查詢"):
            continue
        if "查詢出" in org_id or "筆機關" in org_id:
            continue
        # 機關代碼型態大致為數字點號或字母開頭
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9.]*$", org_id):
            continue
        results.append({"機關代碼": org_id, "機關名稱": org_name})

    _emit_progress(progress, f"找到 {len(results)} 個機關", None)
    return results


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
                "單位名稱": "",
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
    agency_index: int = 0,
    agency_total: int = 1,
) -> List[Dict[str, str]]:
    """
    查詢單一機關「等標期內」招標公告，回傳結構化清單。
    供 UI 與 CLI 共用；不會寫檔。
    """
    agency_name = agency_name.strip()
    if not agency_name:
        return []

    def report(msg: str, local_pct: float) -> None:
        overall = ((agency_index + local_pct) / max(agency_total, 1)) * 100
        _emit_progress(progress, msg, overall)

    report(f"[{_now()}] 查詢「{agency_name}」等標期內招標公告…", 0.0)

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Referer": INDEX_URL,
    }

    all_rows: List[Dict[str, str]] = []
    filtered: List[Dict[str, str]] = []

    with requests.Session() as session:
        index_resp = session.get(INDEX_URL, headers=headers, verify=False, timeout=30)
        index_resp.raise_for_status()
        report("已連線，正在查詢標案列表…", 0.05)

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
                    report(f"官網共 {total_count} 筆（關鍵字：{agency_name}）", 0.1)

            page_rows = parse_result_rows(html)
            if not page_rows:
                break

            all_rows.extend(page_rows)

            if total_count and total_count > 0:
                page_pct = 0.1 + min(0.55, len(all_rows) / total_count * 0.55)
            else:
                page_pct = 0.1 + min(0.55, page / MAX_PAGES * 0.55)
            report(f"已擷取第 {page} 頁：{len(page_rows)} 筆", page_pct)

            if total_count is not None and len(all_rows) >= total_count:
                break
            if len(page_rows) < PAGE_SIZE:
                break

            time.sleep(1)

        filtered = filter_by_agency(all_rows, agency_name, strict=strict)
        if strict and len(filtered) != len(all_rows):
            report(f"嚴格比對後保留 {len(filtered)} 筆", 0.68)

        if filtered:
            def enrich_progress(msg: str, pct: Optional[float]) -> None:
                if pct is None:
                    report(msg, 0.7)
                else:
                    report(msg, 0.7 + (pct / 100) * 0.28)

            enrich_rows_with_unit_name(
                session,
                filtered,
                headers,
                progress=enrich_progress,
                local_start=0.0,
                local_end=1.0,
            )

    for idx, row in enumerate(filtered, start=1):
        row["項次"] = str(idx)

    report(f"「{agency_name}」完成：{len(filtered)} 筆", 1.0)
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

    total = len(cleaned)
    for i, agency in enumerate(cleaned):
        results[agency] = query_agency_tenders(
            agency,
            strict=strict,
            progress=progress,
            agency_index=i,
            agency_total=total,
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
        rows = query_agency_tenders(
            agency_name,
            progress=lambda msg, pct=None: print(msg if pct is None else f"{msg} ({pct:.0f}%)"),
        )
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
