# -*- coding: utf-8 -*-
"""
政府電子採購網｜等標期標案蒐集器（桌面 UI）
==========================================
以 scraper.py 為核心的桌面程式（非網站）。
介面風格參考 Figma 常見的「左側設定、右側內容」工作區配置。

啟動：
    python app.py
"""

from __future__ import annotations

import threading
import webbrowser
from datetime import datetime
from tkinter import ttk, messagebox, filedialog
from typing import Dict, List, Optional

import customtkinter as ctk

import config_store
import scraper

# ---------- 視覺主題（偏 Figma 工作區：淺底、清楚層級）----------
ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")

APP_TITLE = "PCC 等標期標案蒐集器"
WINDOW_SIZE = "1280x780"
MIN_SIZE = (1024, 640)

# 表格欄位（顯示用）
TREE_COLUMNS = (
    "項次",
    "機關名稱",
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
    "機關名稱": 180,
    "標案案號": 140,
    "標案名稱": 280,
    "招標方式": 100,
    "採購性質": 80,
    "公告日期": 90,
    "截止投標": 90,
    "預算金額": 100,
}


class AgencyPanel(ctk.CTkFrame):
    """左側：機關清單管理。"""

    def __init__(self, master, on_change=None, **kwargs):
        super().__init__(master, **kwargs)
        self.on_change = on_change

        ctk.CTkLabel(
            self,
            text="蒐集機關",
            font=ctk.CTkFont(size=16, weight="bold"),
            anchor="w",
        ).pack(fill="x", padx=16, pady=(16, 4))

        ctk.CTkLabel(
            self,
            text="輸入關鍵字後按新增；建議用完整機關名稱。",
            font=ctk.CTkFont(size=12),
            text_color="#6B7280",
            anchor="w",
            wraplength=240,
        ).pack(fill="x", padx=16, pady=(0, 8))

        entry_row = ctk.CTkFrame(self, fg_color="transparent")
        entry_row.pack(fill="x", padx=16, pady=(0, 8))

        self.entry = ctk.CTkEntry(entry_row, placeholder_text="例如：經濟部水利署水利規劃分署")
        self.entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.entry.bind("<Return>", lambda _e: self.add_agency())

        ctk.CTkButton(entry_row, text="新增", width=64, command=self.add_agency).pack(side="right")

        self._agencies: List[str] = []

        # 機關清單（單欄）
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
            btn_row, text="移除選取", fg_color="#DC2626", hover_color="#B91C1C",
            command=self.remove_selected,
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))
        ctk.CTkButton(btn_row, text="儲存清單", command=self.save).pack(
            side="right", fill="x", expand=True, padx=(6, 0)
        )

        self.strict_var = ctk.BooleanVar(value=True)
        self.strict_chk = ctk.CTkCheckBox(
            self,
            text="嚴格比對機關名稱",
            variable=self.strict_var,
            command=self._notify,
        )
        self.strict_chk.pack(anchor="w", padx=16, pady=(4, 16))

    def set_agencies(self, agencies: List[str], strict: bool = True) -> None:
        self._agencies = list(agencies)
        self.strict_var.set(strict)
        self._refresh_tree()

    def get_agencies(self) -> List[str]:
        return list(self._agencies)

    def get_strict(self) -> bool:
        return bool(self.strict_var.get())

    def add_agency(self) -> None:
        name = self.entry.get().strip()
        if not name:
            return
        if name in self._agencies:
            messagebox.showinfo("提示", f"「{name}」已在清單中。")
            return
        self._agencies.append(name)
        self.entry.delete(0, "end")
        self._refresh_tree()
        self._notify()

    def remove_selected(self) -> None:
        sel = self.agency_tree.selection()
        if not sel:
            messagebox.showinfo("提示", "請先選取要移除的機關。")
            return
        item = sel[0]
        name = self.agency_tree.item(item, "values")[0]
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


class ResultPanel(ctk.CTkFrame):
    """右側：依機關彙整顯示等標期標案。"""

    def __init__(self, master, **kwargs):
        super().__init__(master, **kwargs)
        self._results: Dict[str, List[Dict[str, str]]] = {}
        self._row_urls: Dict[str, str] = {}  # tree item id -> url

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=16, pady=(16, 8))

        ctk.CTkLabel(
            header,
            text="等標期標案",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).pack(side="left")

        self.summary_label = ctk.CTkLabel(
            header,
            text="尚未查詢",
            text_color="#6B7280",
            font=ctk.CTkFont(size=12),
        )
        self.summary_label.pack(side="left", padx=(12, 0))

        self.export_btn = ctk.CTkButton(
            header, text="匯出目前機關 CSV", width=140, state="disabled",
            command=self.export_current,
        )
        self.export_btn.pack(side="right")

        # 機關分頁（Segmented）
        self.seg = ctk.CTkSegmentedButton(
            self,
            values=["（尚無資料）"],
            command=self._on_seg_change,
        )
        self.seg.pack(fill="x", padx=16, pady=(0, 8))
        self.seg.set("（尚無資料）")

        # 表格區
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
        tip.pack(fill="x", padx=16, pady=(0, 12))

    def set_results(self, results: Dict[str, List[Dict[str, str]]]) -> None:
        self._results = results or {}
        if not self._results:
            self.seg.configure(values=["（尚無資料）"])
            self.seg.set("（尚無資料）")
            self._clear_tree()
            self.summary_label.configure(text="查無資料")
            self.export_btn.configure(state="disabled")
            return

        keys = list(self._results.keys())
        # SegmentedButton 過長時截斷顯示，內部仍用完整 key 對應
        self._seg_map = {}
        display_values = []
        for k in keys:
            count = len(self._results[k])
            label = f"{k}（{count}）"
            if len(label) > 28:
                label = f"{k[:18]}…（{count}）"
            # 避免重複顯示文字衝突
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
        self.export_btn.configure(state="normal")
        self._show_agency(self._seg_map[display_values[0]])

    def _on_seg_change(self, value: str) -> None:
        agency = getattr(self, "_seg_map", {}).get(value)
        if agency:
            self._show_agency(agency)

    def current_agency(self) -> Optional[str]:
        value = self.seg.get()
        return getattr(self, "_seg_map", {}).get(value)

    def _clear_tree(self) -> None:
        self._row_urls.clear()
        for item in self.tree.get_children():
            self.tree.delete(item)

    def _show_agency(self, agency: str) -> None:
        self._clear_tree()
        rows = self._results.get(agency, [])
        for row in rows:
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

    def export_current(self) -> None:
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
        path = scraper.save_to_csv(rows, agency, directory=directory)
        if path:
            messagebox.showinfo("匯出完成", f"已儲存：\n{path}")


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry(WINDOW_SIZE)
        self.minsize(*MIN_SIZE)

        self._busy = False

        # 頂部列
        top = ctk.CTkFrame(self, corner_radius=0, fg_color="#111827", height=56)
        top.pack(fill="x")
        top.pack_propagate(False)

        ctk.CTkLabel(
            top,
            text="PCC 等標期標案蒐集器",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color="white",
        ).pack(side="left", padx=20)

        ctk.CTkLabel(
            top,
            text="政府電子採購網｜桌面版",
            font=ctk.CTkFont(size=12),
            text_color="#9CA3AF",
        ).pack(side="left")

        self.fetch_btn = ctk.CTkButton(
            top,
            text="開始蒐集",
            width=120,
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            command=self.start_fetch,
        )
        self.fetch_btn.pack(side="right", padx=20, pady=10)

        # 主體：左設定 / 右結果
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
            corner_radius=12,
            fg_color="#FFFFFF",
            border_width=1,
            border_color="#E5E7EB",
        )
        self.result_panel.pack(fill="both", expand=True)

        # 底部狀態列
        status_bar = ctk.CTkFrame(self, corner_radius=0, fg_color="#F3F4F6", height=36)
        status_bar.pack(fill="x", side="bottom")
        status_bar.pack_propagate(False)
        self.status_label = ctk.CTkLabel(
            status_bar,
            text="就緒｜資料來源：web.pcc.gov.tw",
            anchor="w",
            font=ctk.CTkFont(size=12),
            text_color="#4B5563",
        )
        self.status_label.pack(fill="x", padx=16)

        self.progress = ctk.CTkProgressBar(status_bar, width=160, height=8)
        self.progress.pack(side="right", padx=16)
        self.progress.set(0)

        # 載入設定
        cfg = config_store.load_config()
        self.agency_panel.set_agencies(cfg["agencies"], cfg["strict_match"])

    def set_status(self, text: str) -> None:
        self.status_label.configure(text=text)

    def start_fetch(self) -> None:
        if self._busy:
            return

        agencies = self.agency_panel.get_agencies()
        if not agencies:
            messagebox.showwarning("尚未設定機關", "請先在左側新增至少一個機關。")
            return

        # 自動儲存目前清單
        config_store.save_config(
            {
                "agencies": agencies,
                "strict_match": self.agency_panel.get_strict(),
            }
        )

        self._busy = True
        self.fetch_btn.configure(state="disabled", text="蒐集中…")
        self.progress.configure(mode="indeterminate")
        self.progress.start()
        self.set_status("正在連線政府電子採購網…")

        strict = self.agency_panel.get_strict()

        def worker():
            try:
                results = scraper.query_multiple_agencies(
                    agencies,
                    strict=strict,
                    progress=lambda msg: self.after(0, lambda m=msg: self.set_status(m)),
                )
                self.after(0, lambda: self._on_fetch_done(results, None))
            except Exception as e:
                self.after(0, lambda: self._on_fetch_done({}, e))

        threading.Thread(target=worker, daemon=True).start()

    def _on_fetch_done(self, results: Dict[str, List[Dict[str, str]]], error: Optional[Exception]) -> None:
        self.progress.stop()
        self.progress.configure(mode="determinate")
        self.progress.set(1 if not error else 0)
        self._busy = False
        self.fetch_btn.configure(state="normal", text="開始蒐集")

        if error:
            self.set_status(f"失敗：{error}")
            messagebox.showerror("蒐集失敗", str(error))
            return

        self.result_panel.set_results(results)
        total = sum(len(v) for v in results.values())
        self.set_status(f"完成｜共 {total} 筆等標期標案")


def main() -> None:
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
