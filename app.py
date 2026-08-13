# -*- coding: utf-8 -*-
"""
政府電子採購網｜等標期標案蒐集器（桌面 UI）
==========================================
以 scraper.py 為核心的桌面程式（非網站）。

啟動：
    python app.py
"""

from __future__ import annotations

import threading
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Dict, List, Optional

import customtkinter as ctk

import config_store
import export_utils
import scraper

ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")

APP_TITLE = "「政府電子採購網」等標期標案蒐集程式"
WINDOW_SIZE = "1280x820"
MIN_SIZE = (1100, 700)

TREE_COLUMNS = (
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
)

COL_WIDTHS = {
    "項次": 50,
    "機關名稱": 150,
    "單位名稱": 120,
    "標案案號": 120,
    "標案名稱": 240,
    "招標方式": 90,
    "採購性質": 70,
    "公告日期": 85,
    "截止投標": 85,
    "預算金額": 90,
}


class AgencySearchDialog(ctk.CTkToplevel):
    """另開視窗：查詢採購網機關名稱並加入清單。"""

    def __init__(self, master, on_select: Callable[[str], None]):
        super().__init__(master)
        self.on_select = on_select
        self.title("查詢機關名稱")
        self.geometry("640x480")
        self.minsize(520, 400)
        self.transient(master)
        self.grab_set()

        ctk.CTkLabel(
            self,
            text="輸入關鍵字搜尋採購網機關（可加入左側清單）",
            font=ctk.CTkFont(size=14, weight="bold"),
            anchor="w",
        ).pack(fill="x", padx=16, pady=(16, 8))

        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(0, 8))

        self.entry = ctk.CTkEntry(row, placeholder_text="例如：水利規劃、公路局、臺北市政府")
        self.entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.entry.bind("<Return>", lambda _e: self.do_search())

        self.search_btn = ctk.CTkButton(row, text="查詢", width=80, command=self.do_search)
        self.search_btn.pack(side="right")

        self.status = ctk.CTkLabel(self, text="請輸入關鍵字後按查詢", text_color="#6B7280", anchor="w")
        self.status.pack(fill="x", padx=16, pady=(0, 6))

        table_frame = ctk.CTkFrame(self, fg_color="transparent")
        table_frame.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        self.tree = ttk.Treeview(
            table_frame,
            columns=("機關代碼", "機關名稱"),
            show="headings",
            selectmode="browse",
        )
        self.tree.heading("機關代碼", text="機關代碼")
        self.tree.heading("機關名稱", text="機關名稱")
        self.tree.column("機關代碼", width=120, anchor="w")
        self.tree.column("機關名稱", width=420, anchor="w")
        vsb = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda _e: self.add_selected())

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(0, 16))
        ctk.CTkButton(btn_row, text="加入清單", command=self.add_selected).pack(side="left")
        ctk.CTkButton(
            btn_row, text="關閉", fg_color="#6B7280", hover_color="#4B5563", command=self.destroy
        ).pack(side="right")

        self.after(100, self.entry.focus_set)

    def do_search(self) -> None:
        keyword = self.entry.get().strip()
        if not keyword:
            messagebox.showinfo("提示", "請先輸入機關關鍵字。", parent=self)
            return

        self.search_btn.configure(state="disabled", text="查詢中…")
        self.status.configure(text=f"正在查詢「{keyword}」…")

        def worker():
            try:
                rows = scraper.search_org_names(keyword)
                self.after(0, lambda: self._on_done(rows, None))
            except Exception as e:
                self.after(0, lambda: self._on_done([], e))

        threading.Thread(target=worker, daemon=True).start()

    def _on_done(self, rows: List[Dict[str, str]], error: Optional[Exception]) -> None:
        self.search_btn.configure(state="normal", text="查詢")
        for item in self.tree.get_children():
            self.tree.delete(item)

        if error:
            self.status.configure(text=f"查詢失敗：{error}")
            messagebox.showerror("查詢失敗", str(error), parent=self)
            return

        for row in rows:
            self.tree.insert("", "end", values=(row["機關代碼"], row["機關名稱"]))
        self.status.configure(text=f"共找到 {len(rows)} 個機關｜雙擊或按「加入清單」")

    def add_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("提示", "請先選取一個機關。", parent=self)
            return
        name = self.tree.item(sel[0], "values")[1]
        self.on_select(name)
        messagebox.showinfo("已加入", f"已將「{name}」加入搜尋清單。", parent=self)


class AgencyPanel(ctk.CTkFrame):
    """左側：機關清單管理。"""

    def __init__(self, master, on_change=None, **kwargs):
        super().__init__(master, **kwargs)
        self.on_change = on_change
        self._agencies: List[str] = []

        ctk.CTkLabel(
            self,
            text="設定搜尋機關清單",
            font=ctk.CTkFont(size=16, weight="bold"),
            anchor="w",
        ).pack(fill="x", padx=16, pady=(16, 4))

        ctk.CTkLabel(
            self,
            text="可手動輸入新增，或按「查詢機關」開啟搜尋視窗。",
            font=ctk.CTkFont(size=12),
            text_color="#6B7280",
            anchor="w",
            wraplength=240,
        ).pack(fill="x", padx=16, pady=(0, 8))

        ctk.CTkButton(
            self,
            text="查詢機關名稱…",
            height=32,
            fg_color="#0F766E",
            hover_color="#0D9488",
            command=self.open_search_dialog,
        ).pack(fill="x", padx=16, pady=(0, 10))

        entry_row = ctk.CTkFrame(self, fg_color="transparent")
        entry_row.pack(fill="x", padx=16, pady=(0, 8))

        self.entry = ctk.CTkEntry(entry_row, placeholder_text="例如：經濟部水利署水利規劃分署")
        self.entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.entry.bind("<Return>", lambda _e: self.add_agency())
        ctk.CTkButton(entry_row, text="新增", width=64, command=self.add_agency).pack(side="right")

        self.agency_tree = ttk.Treeview(
            self,
            columns=("agency",),
            show="headings",
            selectmode="browse",
            height=14,
        )
        self.agency_tree.heading("agency", text="機關名稱")
        self.agency_tree.column("agency", width=220, anchor="w")
        self.agency_tree.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(0, 8))
        ctk.CTkButton(
            btn_row,
            text="移除選取",
            fg_color="#DC2626",
            hover_color="#B91C1C",
            command=self.remove_selected,
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))
        ctk.CTkButton(btn_row, text="儲存清單", command=self.save).pack(
            side="right", fill="x", expand=True, padx=(6, 0)
        )

        self.strict_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            self,
            text="嚴格比對機關名稱",
            variable=self.strict_var,
            command=self._notify,
        ).pack(anchor="w", padx=16, pady=(4, 16))

    def open_search_dialog(self) -> None:
        AgencySearchDialog(self.winfo_toplevel(), on_select=self.add_agency_name)

    def set_agencies(self, agencies: List[str], strict: bool = True) -> None:
        self._agencies = list(agencies)
        self.strict_var.set(strict)
        self._refresh_tree()

    def get_agencies(self) -> List[str]:
        return list(self._agencies)

    def get_strict(self) -> bool:
        return bool(self.strict_var.get())

    def add_agency(self) -> None:
        self.add_agency_name(self.entry.get().strip())
        self.entry.delete(0, "end")

    def add_agency_name(self, name: str) -> None:
        name = (name or "").strip()
        if not name:
            return
        if name in self._agencies:
            messagebox.showinfo("提示", f"「{name}」已在清單中。")
            return
        self._agencies.append(name)
        self._refresh_tree()
        self._notify()

    def remove_selected(self) -> None:
        sel = self.agency_tree.selection()
        if not sel:
            messagebox.showinfo("提示", "請先選取要移除的機關。")
            return
        name = self.agency_tree.item(sel[0], "values")[0]
        self._agencies = [a for a in self._agencies if a != name]
        self._refresh_tree()
        self._notify()

    def save(self) -> None:
        config_store.save_config(
            {"agencies": self._agencies, "strict_match": self.get_strict()}
        )
        messagebox.showinfo("已儲存", "機關清單已寫入 agencies.json。")

    def _refresh_tree(self) -> None:
        for item in self.agency_tree.get_children():
            self.agency_tree.delete(item)
        for name in self._agencies:
            self.agency_tree.insert("", "end", values=(name,))

    def _notify(self) -> None:
        if self.on_change:
            self.on_change()


class HoverTooltip:
    """滑鼠移入時顯示浮動說明。"""

    def __init__(self, widget, text: str, delay_ms: int = 350):
        self.widget = widget
        self.text = text
        self.delay_ms = delay_ms
        self._tip: Optional[ctk.CTkToplevel] = None
        self._after_id = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None) -> None:
        self._cancel()
        self._after_id = self.widget.after(self.delay_ms, self._show)

    def _cancel(self) -> None:
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _show(self) -> None:
        if self._tip is not None:
            return
        try:
            x = self.widget.winfo_rootx() + 8
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        except Exception:
            return

        tip = ctk.CTkToplevel(self.widget)
        tip.withdraw()
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        label = ctk.CTkLabel(
            tip,
            text=self.text,
            font=ctk.CTkFont(size=12),
            text_color="#F9FAFB",
            fg_color="#111827",
            corner_radius=6,
            padx=10,
            pady=6,
            justify="left",
        )
        label.pack()
        tip.update_idletasks()
        tip.geometry(f"+{x}+{y}")
        tip.deiconify()
        self._tip = tip

    def _hide(self, _event=None) -> None:
        self._cancel()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except Exception:
                pass
            self._tip = None


class SquareExportButton(ctk.CTkFrame):
    """縮小的圖示按鈕；說明改以浮動 tooltip 顯示。"""

    def __init__(self, master, icon: str, tooltip: str, command=None, **kwargs):
        super().__init__(master, fg_color="transparent", width=40, height=40, **kwargs)
        self.pack_propagate(False)
        self.btn = ctk.CTkButton(
            self,
            text=icon,
            width=36,
            height=36,
            corner_radius=8,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=command,
            state="disabled",
        )
        self.btn.place(relx=0.5, rely=0.5, anchor="center")
        HoverTooltip(self.btn, tooltip)

    def set_enabled(self, enabled: bool) -> None:
        self.btn.configure(state="normal" if enabled else "disabled")


class ResultPanel(ctk.CTkFrame):
    """右側：依機關彙整顯示等標期標案。"""

    def __init__(self, master, on_run=None, on_quit=None, **kwargs):
        super().__init__(master, **kwargs)
        self.on_run = on_run
        self.on_quit = on_quit
        self._results: Dict[str, List[Dict[str, str]]] = {}
        self._row_urls: Dict[str, str] = {}
        self._seg_map: Dict[str, str] = {}

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=16, pady=(16, 8))

        left_head = ctk.CTkFrame(header, fg_color="transparent")
        left_head.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            left_head,
            text="尚在等標期內的標案",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).pack(side="left")
        self.summary_label = ctk.CTkLabel(
            left_head,
            text="尚未查詢",
            text_color="#6B7280",
            font=ctk.CTkFont(size=12),
        )
        self.summary_label.pack(side="left", padx=(12, 0))

        # 右上：縮小圖示按鈕（滑鼠懸停顯示說明）
        export_box = ctk.CTkFrame(header, fg_color="transparent")
        export_box.pack(side="right")

        self.btn_csv = SquareExportButton(
            export_box,
            "📄",
            "匯出目前機關 CSV",
            command=self.export_current_csv,
        )
        self.btn_csv.pack(side="left", padx=3)

        self.btn_xlsx = SquareExportButton(
            export_box,
            "📊",
            "匯出所有搜尋成果為一個 Excel（各機關分工作表）",
            command=self.export_all_excel,
        )
        self.btn_xlsx.pack(side="left", padx=3)

        self.btn_outlook = SquareExportButton(
            export_box,
            "📧",
            "整理成表格，以新版 Outlook 寄出",
            command=self.email_outlook,
        )
        self.btn_outlook.pack(side="left", padx=3)

        self.btn_gmail = SquareExportButton(
            export_box,
            "🅖",
            "整理成表格，以 Gmail 寄出",
            command=self.email_gmail,
        )
        self.btn_gmail.pack(side="left", padx=3)

        self._export_btns = [self.btn_csv, self.btn_xlsx, self.btn_outlook, self.btn_gmail]

        self.seg = ctk.CTkSegmentedButton(
            self,
            values=["（尚無資料）"],
            command=self._on_seg_change,
        )
        self.seg.pack(fill="x", padx=16, pady=(0, 8))
        self.seg.set("（尚無資料）")

        table_frame = ctk.CTkFrame(self, fg_color="transparent")
        table_frame.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        style = ttk.Style()
        style.configure("Result.Treeview", rowheight=28, font=("Microsoft JhengHei UI", 10))
        style.configure("Result.Treeview.Heading", font=("Microsoft JhengHei UI", 10, "bold"))

        self.tree = ttk.Treeview(
            table_frame,
            columns=TREE_COLUMNS,
            show="headings",
            style="Result.Treeview",
        )
        for col in TREE_COLUMNS:
            self.tree.heading(col, text=col)
            self.tree.column(col, width=COL_WIDTHS.get(col, 100), anchor="w")

        vsb = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(table_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        table_frame.grid_rowconfigure(0, weight=1)
        table_frame.grid_columnconfigure(0, weight=1)
        self.tree.bind("<Double-1>", self._open_detail)

        tip = ctk.CTkLabel(
            self,
            text="提示：雙擊列可開啟標案詳情網頁",
            text_color="#9CA3AF",
            font=ctk.CTkFont(size=11),
            anchor="w",
        )
        tip.pack(fill="x", padx=16, pady=(0, 4))

        # 成果列表下方右側：執行 / 結束
        action_row = ctk.CTkFrame(self, fg_color="transparent")
        action_row.pack(fill="x", padx=16, pady=(4, 14))

        self.quit_btn = ctk.CTkButton(
            action_row,
            text="結束",
            width=140,
            height=40,
            fg_color="#DC2626",
            hover_color="#B91C1C",
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._click_quit,
        )
        self.quit_btn.pack(side="right")

        self.run_btn = ctk.CTkButton(
            action_row,
            text="執行",
            width=140,
            height=40,
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._click_run,
        )
        self.run_btn.pack(side="right", padx=(0, 12))

    def _click_run(self) -> None:
        if self.on_run:
            self.on_run()

    def _click_quit(self) -> None:
        if self.on_quit:
            self.on_quit()

    def set_run_busy(self, busy: bool) -> None:
        if busy:
            self.run_btn.configure(state="disabled", text="執行中…")
        else:
            self.run_btn.configure(state="normal", text="執行")

    def _set_export_enabled(self, enabled: bool) -> None:
        for b in self._export_btns:
            b.set_enabled(enabled)

    def set_results(self, results: Dict[str, List[Dict[str, str]]]) -> None:
        self._results = results or {}
        if not self._results:
            self.seg.configure(values=["（尚無資料）"])
            self.seg.set("（尚無資料）")
            self._clear_tree()
            self.summary_label.configure(text="查無資料")
            self._set_export_enabled(False)
            return

        keys = list(self._results.keys())
        self._seg_map = {}
        display_values = []
        for k in keys:
            count = len(self._results[k])
            label = f"{k}（{count}）"
            if len(label) > 28:
                label = f"{k[:18]}…（{count}）"
            while label in self._seg_map:
                label = label + " "
            self._seg_map[label] = k
            display_values.append(label)

        self.seg.configure(values=display_values)
        self.seg.set(display_values[0])
        total = sum(len(v) for v in self._results.values())
        self.summary_label.configure(
            text=f"共 {len(keys)} 個機關、{total} 筆標案｜更新於 {datetime.now().strftime('%H:%M:%S')}"
        )
        self._set_export_enabled(True)
        self._show_agency(self._seg_map[display_values[0]])

    def _on_seg_change(self, value: str) -> None:
        agency = self._seg_map.get(value)
        if agency:
            self._show_agency(agency)

    def current_agency(self) -> Optional[str]:
        return self._seg_map.get(self.seg.get())

    def _clear_tree(self) -> None:
        self._row_urls.clear()
        for item in self.tree.get_children():
            self.tree.delete(item)

    def _show_agency(self, agency: str) -> None:
        self._clear_tree()
        for row in self._results.get(agency, []):
            values = tuple(row.get(c, "") for c in TREE_COLUMNS)
            item_id = self.tree.insert("", "end", values=values)
            url = row.get("詳情網址") or ""
            if url:
                self._row_urls[item_id] = url

    def _open_detail(self, _event=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        url = self._row_urls.get(sel[0])
        if url:
            webbrowser.open(url)

    def _require_results(self) -> bool:
        if not self._results:
            messagebox.showinfo("提示", "目前沒有可匯出的搜尋成果，請先按「執行」。")
            return False
        return True

    def export_current_csv(self) -> None:
        if not self._require_results():
            return
        agency = self.current_agency()
        if not agency:
            return
        rows = self._results.get(agency, [])
        if not rows:
            messagebox.showinfo("提示", "此機關目前沒有可匯出的標案。")
            return
        directory = filedialog.askdirectory(title="選擇 CSV 儲存資料夾")
        if not directory:
            return
        path = export_utils.export_current_csv(self._results, agency, directory)
        if path:
            messagebox.showinfo("匯出完成", f"已儲存：\n{path}")

    def export_all_excel(self) -> None:
        if not self._require_results():
            return
        default_name = f"等標期標案彙整_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        filepath = filedialog.asksaveasfilename(
            title="儲存 Excel",
            defaultextension=".xlsx",
            initialfile=default_name,
            filetypes=[("Excel 活頁簿", "*.xlsx")],
        )
        if not filepath:
            return
        try:
            export_utils.save_all_to_excel(self._results, filepath)
            messagebox.showinfo("匯出完成", f"已儲存：\n{filepath}\n（各機關分屬不同工作表）")
        except Exception as e:
            messagebox.showerror("匯出失敗", str(e))

    def email_outlook(self) -> None:
        if not self._require_results():
            return
        try:
            path = export_utils.send_via_outlook(self._results)
            messagebox.showinfo(
                "已開啟郵件撰寫",
                "已以「未寄出草稿」開啟，可直接編輯收件者並寄出。\n"
                f"草稿檔：\n{path}",
            )
        except Exception as e:
            messagebox.showerror("Outlook 寄出失敗", str(e))

    def email_gmail(self) -> None:
        if not self._require_results():
            return
        try:
            tmp, clipboard_ok = export_utils.send_via_gmail(self._results)
        except Exception as e:
            messagebox.showerror("Gmail 寄出失敗", str(e))
            return

        if not clipboard_ok:
            messagebox.showinfo(
                "已開啟 Gmail",
                "已開啟 Gmail，但剪貼簿複製失敗，無法自動貼上。\n"
                f"請改開啟備份 HTML 手動複製：\n{tmp}",
            )
            return

        top = self.winfo_toplevel()
        if hasattr(top, "set_status"):
            top.set_status("Gmail 載入中，請勿切換視窗，即將自動貼上表格…")

        def worker():
            try:
                # 等待瀏覽器分頁載入並取得焦點後再貼上
                export_utils.auto_paste_gmail_body(wait_sec=5.0, tabs=2)
                msg = (
                    "已自動貼上表格到 Gmail 內文。\n\n"
                    "若未出現，請點一下內文再按 Ctrl+V。\n\n"
                    f"備份檔：\n{tmp}"
                )
            except Exception as e:
                msg = (
                    f"自動貼上失敗：{e}\n"
                    "請手動在內文按 Ctrl+V。\n\n"
                    f"備份檔：\n{tmp}"
                )

            def done():
                if hasattr(top, "set_status"):
                    top.set_status("就緒｜資料來源：web.pcc.gov.tw")
                messagebox.showinfo("Gmail", msg)

            self.after(0, done)

        threading.Thread(target=worker, daemon=True).start()


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry(WINDOW_SIZE)
        self.minsize(*MIN_SIZE)
        self._busy = False

        # 頂部列（僅標題）
        top = ctk.CTkFrame(self, corner_radius=0, fg_color="#111827", height=56)
        top.pack(fill="x")
        top.pack_propagate(False)
        ctk.CTkLabel(
            top,
            text="「政府電子採購網」等標期標案蒐集程式",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color="white",
        ).pack(side="left", padx=20)

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=12, pady=12)

        self.agency_panel = AgencyPanel(
            body,
            width=300,
            corner_radius=12,
            fg_color="#F9FAFB",
            border_width=1,
            border_color="#E5E7EB",
        )
        self.agency_panel.pack(side="left", fill="y", padx=(0, 12))
        self.agency_panel.pack_propagate(False)

        right = ctk.CTkFrame(body, fg_color="transparent")
        right.pack(side="left", fill="both", expand=True)

        self.result_panel = ResultPanel(
            right,
            on_run=self.start_fetch,
            on_quit=self.quit_app,
            corner_radius=12,
            fg_color="#FFFFFF",
            border_width=1,
            border_color="#E5E7EB",
        )
        self.result_panel.pack(fill="both", expand=True)

        # 底部狀態列：百分比僅在執行時顯示
        self.status_bar = ctk.CTkFrame(self, corner_radius=0, fg_color="#F3F4F6", height=40)
        self.status_bar.pack(fill="x", side="bottom")
        self.status_bar.pack_propagate(False)

        self.status_label = ctk.CTkLabel(
            self.status_bar,
            text="就緒｜資料來源：web.pcc.gov.tw",
            anchor="w",
            font=ctk.CTkFont(size=12),
            text_color="#374151",
        )
        self.status_label.pack(fill="x", padx=16, pady=8)

        self.progress_row = ctk.CTkFrame(self.status_bar, fg_color="transparent")
        # 預設不顯示進度列
        self.progress = ctk.CTkProgressBar(self.progress_row, height=10)
        self.progress.pack(side="left", fill="x", expand=True)
        self.progress.set(0)
        self.percent_label = ctk.CTkLabel(
            self.progress_row,
            text="0%",
            width=44,
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#2563EB",
        )
        self.percent_label.pack(side="right", padx=(10, 0))

        cfg = config_store.load_config()
        self.agency_panel.set_agencies(cfg["agencies"], cfg["strict_match"])

    def _show_progress_ui(self, show: bool) -> None:
        if show:
            self.status_bar.configure(height=64)
            self.status_label.pack_forget()
            self.status_label.pack(fill="x", padx=16, pady=(8, 4))
            self.progress_row.pack(fill="x", padx=16, pady=(0, 10))
        else:
            self.progress_row.pack_forget()
            self.status_label.pack_forget()
            self.status_bar.configure(height=40)
            self.status_label.pack(fill="x", padx=16, pady=8)

    def set_status(self, text: str, percent: Optional[float] = None) -> None:
        self.status_label.configure(text=text)
        if percent is not None and self._busy:
            clamped = max(0.0, min(100.0, percent))
            self.progress.set(clamped / 100.0)
            self.percent_label.configure(text=f"{int(round(clamped))}%")

    def quit_app(self) -> None:
        if self._busy:
            if not messagebox.askyesno("結束程式", "正在執行蒐集，確定要結束嗎？"):
                return
        self.destroy()

    def start_fetch(self) -> None:
        if self._busy:
            return

        agencies = self.agency_panel.get_agencies()
        if not agencies:
            messagebox.showwarning("尚未設定機關", "請先在左側新增至少一個機關。")
            return

        config_store.save_config(
            {
                "agencies": agencies,
                "strict_match": self.agency_panel.get_strict(),
            }
        )

        self._busy = True
        self.result_panel.set_run_busy(True)
        self._show_progress_ui(True)
        self.set_status("正在連線政府電子採購網…", 0)

        strict = self.agency_panel.get_strict()

        def worker():
            try:
                def on_progress(msg: str, percent: Optional[float] = None) -> None:
                    self.after(0, lambda m=msg, p=percent: self.set_status(m, p))

                results = scraper.query_multiple_agencies(
                    agencies,
                    strict=strict,
                    progress=on_progress,
                )
                self.after(0, lambda: self._on_fetch_done(results, None))
            except Exception as e:
                self.after(0, lambda: self._on_fetch_done({}, e))

        threading.Thread(target=worker, daemon=True).start()

    def _on_fetch_done(
        self,
        results: Dict[str, List[Dict[str, str]]],
        error: Optional[Exception],
    ) -> None:
        self._busy = False
        self.result_panel.set_run_busy(False)

        if error:
            self.set_status(f"失敗：{error}", 0)
            self._show_progress_ui(False)
            messagebox.showerror("執行失敗", str(error))
            return

        self.result_panel.set_results(results)
        total = sum(len(v) for v in results.values())
        self.set_status(f"完成｜共 {total} 筆等標期標案", 100)
        # 短暫顯示 100% 後收起進度列
        self.after(800, lambda: self._show_progress_ui(False))


def main() -> None:
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
