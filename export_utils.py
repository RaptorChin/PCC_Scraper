# -*- coding: utf-8 -*-
"""
匯出與郵件輔助功能：CSV / Excel / Outlook / Gmail
"""

from __future__ import annotations

import html
import os
import re
import subprocess
import tempfile
import urllib.parse
import webbrowser
from datetime import datetime
from email.header import Header
from email.message import EmailMessage
from pathlib import Path
from typing import Dict, List, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

import scraper

DISPLAY_COLUMNS = [
    "項次",
    "機關名稱",
    "單位名稱",
    "標案案號",
    "標案名稱",
    "招標方式",
    "採購性質",
    "公告日期",
    "截止投標",
    "預算金額",
]


def _safe_sheet_name(name: str, used: set) -> str:
    """Excel 工作表名稱限制：最多 31 字元，不可含特殊字元。"""
    cleaned = re.sub(r'[:\\/?*\[\]]', "_", name).strip() or "工作表"
    cleaned = cleaned[:31]
    base = cleaned
    i = 2
    while cleaned in used:
        suffix = f"_{i}"
        cleaned = base[: 31 - len(suffix)] + suffix
        i += 1
    used.add(cleaned)
    return cleaned


def save_all_to_excel(
    results: Dict[str, List[Dict[str, str]]],
    filepath: str,
) -> str:
    """將所有機關成果寫入同一個 Excel（每個機關一個工作表）。"""
    wb = Workbook()
    default = wb.active
    wb.remove(default)

    used_names: set = set()
    header_font = Font(bold=True)
    for agency, rows in results.items():
        ws = wb.create_sheet(title=_safe_sheet_name(agency, used_names))
        for col_idx, col in enumerate(DISPLAY_COLUMNS, start=1):
            cell = ws.cell(row=1, column=col_idx, value=col)
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")

        for row_idx, row in enumerate(rows, start=2):
            for col_idx, col in enumerate(DISPLAY_COLUMNS, start=1):
                ws.cell(row=row_idx, column=col_idx, value=row.get(col, ""))

        for col_idx, col in enumerate(DISPLAY_COLUMNS, start=1):
            width = max(10, min(40, len(col) * 2 + 4))
            ws.column_dimensions[ws.cell(row=1, column=col_idx).column_letter].width = width

        if not rows:
            ws.cell(row=2, column=1, value="（此機關目前無等標期標案）")

    if not wb.sheetnames:
        wb.create_sheet("無資料")

    wb.save(filepath)
    return filepath


def _rows_to_html_table(results: Dict[str, List[Dict[str, str]]]) -> str:
    """將搜尋結果轉成 HTML 表格字串。"""
    parts = [
        "<html><body>",
        (
            "<p>政府電子採購網｜等標期標案彙整"
            f"（產生時間：{datetime.now().strftime('%Y-%m-%d %H:%M')}）</p>"
        ),
    ]
    for agency, rows in results.items():
        parts.append(f"<h3>{html.escape(agency)}（{len(rows)} 筆）</h3>")
        parts.append(
            "<table border='1' cellpadding='4' cellspacing='0' "
            "style='border-collapse:collapse;font-size:12px;'>"
        )
        parts.append(
            "<tr>" + "".join(f"<th>{html.escape(c)}</th>" for c in DISPLAY_COLUMNS) + "</tr>"
        )
        for row in rows:
            parts.append(
                "<tr>"
                + "".join(
                    f"<td>{html.escape(str(row.get(c, '')))}</td>" for c in DISPLAY_COLUMNS
                )
                + "</tr>"
            )
        if not rows:
            parts.append(f"<tr><td colspan='{len(DISPLAY_COLUMNS)}'>（無資料）</td></tr>")
        parts.append("</table><br>")
    parts.append("</body></html>")
    return "\n".join(parts)


def _rows_to_plain_text(results: Dict[str, List[Dict[str, str]]], max_chars: int = 1800) -> str:
    """純文字表格（供 Gmail URL 使用，有長度上限）。"""
    lines = [
        "政府電子採購網｜等標期標案彙整",
        f"產生時間：{datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "",
    ]
    for agency, rows in results.items():
        lines.append(f"【{agency}】共 {len(rows)} 筆")
        for row in rows[:30]:
            lines.append(
                f"- {row.get('標案案號', '')}｜{row.get('標案名稱', '')}｜"
                f"截止:{row.get('截止投標', '')}｜預算:{row.get('預算金額', '')}"
            )
        if len(rows) > 30:
            lines.append(f"  …其餘 {len(rows) - 30} 筆請見附件或完整報表")
        lines.append("")
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max_chars - 20] + "\n…（內容過長已截斷）"
    return text


def _find_new_outlook_exe() -> Optional[str]:
    """尋找 Windows「新版 Outlook」(Outlook for Windows) 執行檔。"""
    local = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        Path(local) / "Microsoft" / "WindowsApps" / "olk.exe",
        Path(local)
        / "Microsoft"
        / "WindowsApps"
        / "Microsoft.OutlookForWindows_8wekyb3d8bbwe"
        / "olk.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "WindowsApps"
        / "Microsoft.OutlookForWindows_8wekyb3d8bbwe"
        / "olk.exe",
    ]
    for path in candidates:
        try:
            if path.is_file():
                return str(path)
        except OSError:
            continue

    try:
        result = subprocess.run(
            ["where", "olk"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        lines = (result.stdout or "").strip().splitlines()
        if lines and Path(lines[0]).is_file():
            return lines[0]
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _write_eml(subject: str, html_body: str) -> Path:
    """
    產生未寄出草稿 .eml（X-Unsent: 1）。
    Outlook 會以「撰寫」模式開啟，而非唯讀訊息閱讀器。
    使用單一 text/html 本體，相容性較 multipart 更高。
    """
    # Subject 以 RFC2047 編碼，避免中文亂碼
    subj = Header(subject, "utf-8").encode()
    # 確保 html_body 是完整文件
    body = html_body.strip()
    if not body.lower().startswith("<html"):
        body = f"<html><body>{body}</body></html>"

    # 手動組裝：X-Unsent 必須在最前面，Outlook 才會進草稿撰寫
    lines = [
        "X-Unsent: 1",
        "MIME-Version: 1.0",
        f"Subject: {subj}",
        "To: ",
        "Content-Type: text/html; charset=utf-8",
        "Content-Transfer-Encoding: 8bit",
        "",
        body,
    ]
    raw = "\r\n".join(lines).encode("utf-8")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    tmp = Path(tempfile.gettempdir()) / f"pcc_mail_{stamp}.eml"
    tmp.write_bytes(raw)
    return tmp


def _set_clipboard_html(html_fragment: str, plain_fallback: str = "") -> None:
    """
    將 HTML 表格放入 Windows 剪貼簿（CF_HTML），
    以便在 Gmail 內文 Ctrl+V 貼成真正的表格。
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterClipboardFormatW.restype = wintypes.UINT

    CF_UNICODETEXT = 13
    html_fmt = user32.RegisterClipboardFormatW("HTML Format")
    if not html_fmt:
        raise OSError("RegisterClipboardFormat 失敗")

    fragment = html_fragment
    prefix_tmpl = (
        "Version:0.9\r\n"
        "StartHTML:{:010d}\r\n"
        "EndHTML:{:010d}\r\n"
        "StartFragment:{:010d}\r\n"
        "EndFragment:{:010d}\r\n"
    )
    html_doc = (
        "<html><body><!--StartFragment-->"
        f"{fragment}"
        "<!--EndFragment--></body></html>"
    )
    dummy = prefix_tmpl.format(0, 0, 0, 0)
    start_html = len(dummy)
    start_fragment = (
        start_html + html_doc.index("<!--StartFragment-->") + len("<!--StartFragment-->")
    )
    end_fragment = start_html + html_doc.index("<!--EndFragment-->")
    end_html = start_html + len(html_doc)
    header = prefix_tmpl.format(start_html, end_html, start_fragment, end_fragment)
    html_bytes = (header + html_doc).encode("utf-8")

    plain = plain_fallback or "（請貼上 HTML 表格）"
    plain_bytes = plain.encode("utf-16-le") + b"\x00\x00"

    GMEM_MOVEABLE = 0x0002

    def _alloc_copy(data: bytes):
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data) + 1)
        if not handle:
            raise OSError("GlobalAlloc 失敗")
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            kernel32.GlobalFree(handle)
            raise OSError("GlobalLock 失敗")
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            kernel32.GlobalUnlock(handle)
        return handle

    if not user32.OpenClipboard(None):
        raise OSError("無法開啟剪貼簿")
    try:
        user32.EmptyClipboard()
        user32.SetClipboardData(html_fmt, _alloc_copy(html_bytes))
        user32.SetClipboardData(CF_UNICODETEXT, _alloc_copy(plain_bytes))
    finally:
        user32.CloseClipboard()


def _rows_to_markdown_table(results: Dict[str, List[Dict[str, str]]], max_chars: int = 7000) -> str:
    """產生 Markdown／純文字表格（Gmail URL body 後備）。"""
    lines = [
        f"政府電子採購網｜等標期標案彙整（{datetime.now().strftime('%Y-%m-%d %H:%M')}）",
        "",
    ]
    cols = DISPLAY_COLUMNS
    for agency, rows in results.items():
        lines.append(f"【{agency}】共 {len(rows)} 筆")
        header = " | ".join(cols)
        sep = " | ".join("---" for _ in cols)
        lines.append(header)
        lines.append(sep)
        for row in rows:
            lines.append(" | ".join(str(row.get(c, "")).replace("|", "/") for c in cols))
        lines.append("")

    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max_chars - 30] + "\n…（內容過長已截斷，完整表格請 Ctrl+V 貼上）"
    return text


def send_via_outlook(results: Dict[str, List[Dict[str, str]]]) -> str:
    """
    開啟「可編輯、可寄出」的郵件撰寫視窗（非唯讀閱讀器）。
    優先：新版 Outlook + X-Unsent 草稿 .eml
    後備：系統預設郵件程式開啟同一草稿檔
    """
    subject = f"等標期標案彙整_{datetime.now().strftime('%Y%m%d')}"
    html_body = _rows_to_html_table(results)
    eml_path = _write_eml(subject, html_body)

    new_outlook = _find_new_outlook_exe()
    errors: List[str] = []

    if new_outlook:
        try:
            subprocess.Popen([new_outlook, str(eml_path)], shell=False)
            return str(eml_path)
        except OSError as e:
            errors.append(f"olk.exe：{e}")

    # 以系統關聯開啟（X-Unsent:1 → Outlook 會進撰寫模式）
    try:
        os.startfile(str(eml_path))  # type: ignore[attr-defined]
        return str(eml_path)
    except OSError as e:
        errors.append(f"startfile：{e}")

    detail = "；".join(errors) if errors else "未知錯誤"
    raise RuntimeError(
        "無法開啟 Outlook 撰寫視窗。\n"
        "請確認已安裝 Outlook，並可開啟 .eml 郵件檔。\n"
        f"詳細：{detail}\n"
        f"已產生草稿檔：{eml_path}"
    )


def _send_keys_ctrl_v() -> None:
    """以 Win32 keybd_event 模擬 Ctrl+V。"""
    import ctypes

    user32 = ctypes.windll.user32
    VK_CONTROL = 0x11
    VK_V = 0x56
    KEYEVENTF_KEYUP = 0x0002

    user32.keybd_event(VK_CONTROL, 0, 0, 0)
    user32.keybd_event(VK_V, 0, 0, 0)
    user32.keybd_event(VK_V, 0, KEYEVENTF_KEYUP, 0)
    user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)


def _send_key_tab(times: int = 1) -> None:
    """模擬 Tab 鍵，用於把焦點移到 Gmail 內文。"""
    import ctypes
    import time as _time

    user32 = ctypes.windll.user32
    VK_TAB = 0x09
    KEYEVENTF_KEYUP = 0x0002
    for _ in range(max(1, times)):
        user32.keybd_event(VK_TAB, 0, 0, 0)
        user32.keybd_event(VK_TAB, 0, KEYEVENTF_KEYUP, 0)
        _time.sleep(0.15)


def auto_paste_gmail_body(*, wait_sec: float = 4.5, tabs: int = 2) -> None:
    """
    等待 Gmail 撰寫頁載入後，自動把焦點移到內文並 Ctrl+V。
    注意：請在背景執行緒呼叫，避免卡住 UI。
    """
    import time as _time

    _time.sleep(max(1.0, wait_sec))
    # 撰寫頁焦點通常在「收件者」→ Tab 到主旨 → 再 Tab 到內文
    _send_key_tab(tabs)
    _time.sleep(0.25)
    _send_keys_ctrl_v()


def send_via_gmail(results: Dict[str, List[Dict[str, str]]]) -> tuple[str, bool]:
    """
    開啟 Gmail 撰寫視窗，並把 HTML 表格放入剪貼簿。

    注意：Gmail 網址若夾帶過長 body 會變成黑畫面，
    因此 URL 只放簡短提示；完整表格靠剪貼簿 + 自動 Ctrl+V。

    回傳：(html備份路徑, 剪貼簿是否成功)
    自動貼上請另外呼叫 auto_paste_gmail_body()（建議背景執行）。
    """
    subject = f"等標期標案彙整_{datetime.now().strftime('%Y%m%d')}"
    html_content = _rows_to_html_table(results)
    table_only = html_content
    if "<body>" in html_content:
        table_only = html_content.split("<body>", 1)[1].rsplit("</body>", 1)[0]

    md_table = _rows_to_markdown_table(results)
    try:
        _set_clipboard_html(table_only, plain_fallback=md_table)
        clipboard_ok = True
    except OSError:
        clipboard_ok = False

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    tmp = Path(tempfile.gettempdir()) / f"pcc_tenders_{stamp}.html"
    tmp.write_text(html_content, encoding="utf-8")

    # URL 保持極短，避免黑畫面；內文留白給自動貼上
    params = urllib.parse.urlencode(
        {
            "view": "cm",
            "fs": "1",
            "tf": "1",
            "su": subject,
        }
    )
    url = f"https://mail.google.com/mail/?{params}"
    webbrowser.open(url)
    return str(tmp), clipboard_ok


def export_current_csv(
    results: Dict[str, List[Dict[str, str]]],
    agency: str,
    directory: str,
) -> Optional[str]:
    rows = results.get(agency, [])
    if not rows:
        return None
    return scraper.save_to_csv(rows, agency, directory=directory)
