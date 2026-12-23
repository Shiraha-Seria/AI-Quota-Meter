"""Standalone cross-platform desktop quota widget for ai-quota-meter.

Reuses `core/` read-only collectors. Ships zero third-party artwork: renders clean
vector badges by default, and optionally loads user-supplied local PNGs from
`portraits_dir` configured in the user's private `config.json`.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import queue
import sys
import threading
import time
import tkinter as tk

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.collectors import QuotaCache


BG = "#141B29"
CARD = "#1D283B"
CARD_ALT = "#24324A"
INK = "#F3F6FC"
DIM = "#9FB2CC"
LINE = "#334155"
ACCENT = "#77E1C1"
GEM = "#E8B7F5"
GPT = "#8FE3CC"
OLL = "#9FC2FF"
AMBER = "#FFCE80"
ALERT = "#FFA19A"


def _pct_text(val) -> str:
    if isinstance(val, (int, float)):
        return f"{val:g}%"
    return "--"


def _pct_color(val, default_color: str) -> str:
    if not isinstance(val, (int, float)):
        return DIM
    if val <= 10:
        return ALERT
    if val <= 25:
        return AMBER
    return default_color


class DesktopMeter:
    def __init__(self, root: tk.Tk, config_path: str | None = None) -> None:
        self.root = root
        self.cache = QuotaCache(explicit_config_path=config_path)
        self.payload: dict | None = None
        self.busy = False
        self.pinned = True
        self.compact = False
        self.tab = "quota"  # "quota" | "subs"
        self.inbox: queue.SimpleQueue = queue.SimpleQueue()
        self.drag_origin: tuple[int, int, int, int] | None = None
        self.next_refresh = 0.0

        root.title("AI Quota Meter")
        root.configure(bg=LINE)
        root.attributes("-topmost", True)
        root.resizable(False, False)

        self.frame = tk.Frame(root, bg=BG, padx=12, pady=10)
        self.frame.pack(fill="both", expand=True, padx=1, pady=1)

        self._build_ui()
        self.refresh_async(force=False)
        self._tick()

    def _build_ui(self) -> None:
        top = tk.Frame(self.frame, bg=BG)
        top.pack(fill="x", pady=(0, 8))
        tk.Label(top, text="AI Quota Meter", bg=BG, fg=INK, font=("Segoe UI", 11, "bold")).pack(side="left")

        btns = tk.Frame(top, bg=BG)
        btns.pack(side="right")
        self.tab_btn = self._btn(btns, "订阅", self.toggle_tab)
        self.pin_btn = self._btn(btns, "置顶", self.toggle_pin, ACCENT)
        self.ref_btn = self._btn(btns, "刷新", lambda: self.refresh_async(force=True))
        self.min_btn = self._btn(btns, "−", self.toggle_compact)

        self.body = tk.Frame(self.frame, bg=BG)
        self.body.pack(fill="both", expand=True)

        self.footer = tk.Label(self.frame, text="正在读取本地额度…", bg=BG, fg=DIM, font=("Segoe UI", 8), anchor="w")
        self.footer.pack(fill="x", pady=(8, 0))

    def _btn(self, parent: tk.Widget, text: str, cmd, fg: str = INK) -> tk.Button:
        b = tk.Button(
            parent,
            text=text,
            command=cmd,
            bg=CARD,
            fg=fg,
            activebackground=CARD_ALT,
            activeforeground=INK,
            relief="flat",
            bd=0,
            padx=7,
            pady=2,
            cursor="hand2",
            font=("Segoe UI", 8, "bold"),
        )
        b.pack(side="left", padx=(4, 0))
        return b

    def toggle_pin(self) -> None:
        self.pinned = not self.pinned
        self.root.attributes("-topmost", self.pinned)
        self.pin_btn.configure(text="置顶" if self.pinned else "浮动", fg=ACCENT if self.pinned else DIM)

    def toggle_compact(self) -> None:
        self.compact = not self.compact
        self.min_btn.configure(text="＋" if self.compact else "−")
        self._render()

    def toggle_tab(self) -> None:
        self.tab = "subs" if self.tab == "quota" else "quota"
        self.tab_btn.configure(text="额度" if self.tab == "subs" else "订阅", fg=ACCENT if self.tab == "subs" else INK)
        self._render()

    def refresh_async(self, *, force: bool = False) -> None:
        if self.busy:
            return
        self.busy = True
        self.ref_btn.configure(state="disabled", text="…")
        self.footer.configure(text="正在读取只读额度接口…")

        def worker() -> None:
            try:
                data = self.cache.get_app_payload(force=force)
                self.inbox.put(("ok", data))
            except Exception as exc:
                self.inbox.put(("err", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _tick(self) -> None:
        try:
            while True:
                kind, val = self.inbox.get_nowait()
                self.busy = False
                self.ref_btn.configure(state="normal", text="刷新")
                if kind == "ok":
                    self.payload = val
                    interval = int(val.get("refresh_interval_seconds") or 180)
                    self.next_refresh = time.monotonic() + interval
                    self._render()
                else:
                    self.footer.configure(text=f"读取失败: {val[:48]}")
                    self.next_refresh = time.monotonic() + 60
        except queue.Empty:
            pass

        if not self.busy and self.next_refresh and time.monotonic() >= self.next_refresh:
            self.refresh_async(force=True)
        self.root.after(300, self._tick)

    def _render(self) -> None:
        for child in self.body.winfo_children():
            child.destroy()

        data = self.payload or {}
        providers = data.get("providers", {})
        gem = providers.get("gemini", {})
        cdx = providers.get("codex", {})
        oll = providers.get("ollama", {})

        if self.tab == "subs" and not self.compact:
            subs = data.get("subscriptions") or []
            if not subs:
                tk.Label(
                    self.body,
                    text="未配置本地订阅参考。\n可在用户 config.json 的 subscriptions 中填写。",
                    bg=CARD,
                    fg=DIM,
                    justify="left",
                    padx=10,
                    pady=12,
                    font=("Segoe UI", 9),
                ).pack(fill="x")
            else:
                for sub in subs:
                    card = tk.Frame(self.body, bg=CARD, padx=10, pady=8)
                    card.pack(fill="x", pady=(0, 6))
                    color = GEM if sub.get("provider") == "gemini" else GPT if sub.get("provider") == "codex" else OLL
                    tk.Label(card, text=sub.get("name", "Subscription"), bg=CARD, fg=color, font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x")
                    dates = " ~ ".join(x for x in (sub.get("start_date"), sub.get("renew_date")) if x)
                    if dates:
                        tk.Label(card, text=f"周期: {dates}", bg=CARD, fg=DIM, font=("Segoe UI", 8), anchor="w").pack(fill="x")
                    amt = sub.get("billing_amount")
                    cur = sub.get("billing_currency") or ""
                    cycle = "年" if sub.get("billing_cycle") == "annual" else "月"
                    price_line = f"{cur} {amt:,.0f}/{cycle}" if isinstance(amt, (int, float)) else "--"
                    if isinstance(sub.get("estimate_cny"), (int, float)):
                        price_line += f"  ≈ ¥{sub['estimate_cny']:,.0f}"
                    if isinstance(sub.get("monthly_estimate_cny"), (int, float)) and sub.get("billing_cycle") == "annual":
                        price_line += f" (月均≈¥{sub['monthly_estimate_cny']:,.0f})"
                    tk.Label(card, text=price_line, bg=CARD, fg=INK, font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x")
            self.footer.configure(text=f"仅本机展示 · 更新于 {data.get('collected_at', '--')}")
            return

        row = tk.Frame(self.body, bg=BG)
        row.pack(fill="x")

        cards = [
            ("Gemini", _pct_text(gem.get("effective_remaining_percent")), _pct_color(gem.get("effective_remaining_percent"), GEM), gem),
            ("Codex", _pct_text(cdx.get("effective_remaining_percent")), _pct_color(cdx.get("effective_remaining_percent"), GPT), cdx),
            ("Ollama", f"{oll.get('model_count', 0)} 模型" if oll.get("ready") else "离线", OLL if oll.get("ready") else DIM, oll),
        ]
        for idx, (title, val_txt, color, info) in enumerate(cards):
            box = tk.Frame(row, bg=CARD, padx=10, pady=8, width=108)
            box.pack(side="left", fill="both", expand=True, padx=(0 if idx == 0 else 6, 0))
            tk.Label(box, text=title, bg=CARD, fg=DIM, font=("Segoe UI", 8, "bold")).pack(anchor="w")
            tk.Label(box, text=val_txt, bg=CARD, fg=color, font=("Segoe UI", 14, "bold")).pack(anchor="w", pady=(2, 0))
            if not self.compact:
                wins = info.get("windows") or {}
                if wins:
                    w_pct = _pct_text((wins.get("weekly") or {}).get("remaining_percent"))
                    h_pct = _pct_text((wins.get("5h") or {}).get("remaining_percent"))
                    tk.Label(box, text=f"周 {w_pct} · 5h {h_pct}", bg=CARD, fg=DIM, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 0))
                    reset = (wins.get("weekly") or {}).get("resets_local") or (wins.get("5h") or {}).get("resets_local") or "--"
                    tk.Label(box, text=f"重置 {reset}", bg=CARD, fg=DIM, font=("Segoe UI", 7)).pack(anchor="w")
                else:
                    sub_txt = "本机就绪" if info.get("ready") else (info.get("error") or info.get("status") or "--")
                    tk.Label(box, text=str(sub_txt)[:16], bg=CARD, fg=DIM, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 0))

        self.footer.configure(text=f"只读本地采集 · 更新于 {data.get('collected_at', '--')}")


def _acquire_singleton_lock():
    """Prevent duplicate desktop widget instances when launched by Startup + MCP hosts."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel32.CreateMutexW(None, False, "Local\\AIQuotaMeter.DesktopWidget.v1")
        if handle and kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        return handle
    except Exception:
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description="ai-quota-meter standalone desktop widget")
    parser.add_argument("--config", default=None, help="Optional path to local config.json")
    args = parser.parse_args()
    lock_handle = _acquire_singleton_lock()
    if lock_handle is False:
        return
    try:
        root = tk.Tk()
        DesktopMeter(root, config_path=args.config)
        root.mainloop()
    finally:
        if lock_handle and sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.kernel32.CloseHandle(lock_handle)
            except Exception:
                pass


if __name__ == "__main__":
    main()
