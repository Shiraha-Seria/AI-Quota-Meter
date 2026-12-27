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

from core.collectors import QuotaCache, _fmt_local_time, _parse_iso_timestamp
from core.subscriptions import CYCLES, PROVIDERS, SUGGESTIONS
from core.token_activity import draw_token_trend, route_text, token_text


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


def _reset_text(data, now):
    info = data.get("providers", {}).get("codex", {})
    if info.get("status") == "paused" or data.get("cloud_enabled") is False:
        return "已暂停"
    slots = info.get("banked")
    measured = int(_parse_iso_timestamp(info.get("updated_at")) or 0)
    if not slots or not measured:
        return "未报告"
    lifetime = min(900, max(150, data.get("refresh_interval_seconds", 180) + 60))
    if measured > now:
        return "时间无效 · 待更新"
    if now - measured > lifetime:
        return "读数过旧 · 待更新"
    count = f"{slots['count']} 次"
    expiry = slots["expiresAt"]
    if expiry is None:
        return count
    if expiry <= now:
        return "最近一槽已到期 · 待更新"
    local = _fmt_local_time(expiry)
    return count if local == "--" else f"{count} · 最早 {local} 到期"


class DesktopMeter:
    def __init__(self, root: tk.Tk, config_path: str | None = None) -> None:
        self.root = root
        self.cache = QuotaCache(explicit_config_path=config_path)
        self.payload: dict | None = None
        self.busy = False
        self.pinned = True
        self.compact = False
        self.editor = None
        self.tab = "quota"  # "quota" | "subs"
        self.inbox: queue.SimpleQueue = queue.SimpleQueue()
        self.drag_origin: tuple[int, int, int, int] | None = None
        self.next_refresh = 0.0
        self.reset_label = None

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
        if self.compact:
            self.compact = False
            self.min_btn.configure(text="−")
        self.tab = "subs" if self.tab == "quota" else "quota"
        self.tab_btn.configure(text="额度" if self.tab == "subs" else "订阅", fg=ACCENT if self.tab == "subs" else INK)
        self._render()

    def edit_plan(self, provider):
        from tkinter import ttk
        if self.editor and self.editor.winfo_exists():
            self.editor.lift()
            return
        data = self.payload or {}
        current = data.get("plan_labels", {}).get(provider, "")
        cycle = next((k for k, suffix in CYCLES.items() if suffix and current.endswith(suffix)), "")
        popup = self.editor = tk.Toplevel(self.root)
        popup.title(PROVIDERS[provider] + " · 订阅显示")
        popup.configure(bg=BG, padx=15, pady=13)
        popup.transient(self.root)
        popup.resizable(False, False)
        tk.Label(popup, text="套餐名称 · 可选择或直接输入", bg=BG, fg=INK).pack(anchor="w")
        field = ttk.Combobox(popup, values=SUGGESTIONS[provider], width=30)
        field.set(current.removesuffix(CYCLES[cycle]))
        field.pack(fill="x", pady=(4, 9))
        periods = {"不标注周期": "", "月付": "monthly", "年付": "annual"}
        period = ttk.Combobox(popup, values=list(periods), state="readonly")
        period.current(list(periods.values()).index(cycle))
        period.pack(fill="x")
        help_text = tk.Label(popup, text="仅修改本机标签，不会变更实际订阅。", bg=BG, fg=DIM)
        help_text.pack(anchor="w", pady=8)

        def save(auto=False):
            if self.busy:
                help_text.configure(text="正在更新额度，请稍候再保存。", fg=AMBER)
                return
            try:
                state = self.cache.set_app_plan(provider, "auto") if auto else self.cache.set_app_plan(
                    provider, "manual", field.get(), periods[period.get()])
            except (OSError, ValueError, RuntimeError):
                help_text.configure(text="未保存。请检查名称及配置文件权限。", fg=ALERT)
                return
            # A refresh may have finished while the editor stayed open.
            self.payload.update(state)
            popup.destroy()
            self._render()
            self.footer.configure(text=PROVIDERS[provider] + (" 已恢复自动识别" if auto else " 已保存在本机"))

        buttons = tk.Frame(popup, bg=BG)
        buttons.pack(fill="x")
        if data.get("plan_sources", {}).get(provider) == "manual":
            self._btn(buttons, "恢复自动", lambda: save(True))
        self._btn(buttons, "取消", popup.destroy)
        self._btn(buttons, "保存", save, ACCENT)
        popup.bind("<Escape>", lambda _: popup.destroy())
        field.bind("<Return>", lambda _: save())
        field.focus_set()

    def refresh_async(self, *, force: bool = False, direct: bool = False) -> None:
        if self.busy:
            return
        self.busy = True
        self.ref_btn.configure(state="disabled", text="…")
        self.footer.configure(text="正在读取只读额度接口…")

        def worker() -> None:
            try:
                data = self.cache.get_app_payload(force=force, direct=direct)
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
                    self.footer.configure(text="读取失败，保留上次显示")
                    self.next_refresh = time.monotonic() + 60
        except queue.Empty:
            pass

        if self.reset_label is not None:
            text = _reset_text(self.payload or {}, int(time.time()))
            if text != self.reset_label.cget("text"):
                self.reset_label.configure(text=text)
        if not self.busy and self.next_refresh and time.monotonic() >= self.next_refresh:
            self.refresh_async(force=False)
        self.root.after(300, self._tick)

    def _render(self) -> None:
        self.reset_label = None
        for child in self.body.winfo_children():
            child.destroy()

        data = self.payload or {}
        providers = data.get("providers", {})
        gem = providers.get("gemini", {})
        cdx = providers.get("codex", {})
        oll = providers.get("ollama", {})

        if self.tab == "subs" and not self.compact:
            subs = data.get("subscriptions") or []
            controls = tk.Frame(self.body, bg=BG)
            controls.pack(fill="x", pady=(0, 7))
            tk.Label(controls, text="订阅显示 · 手动优先", fg=INK, bg=BG).pack(side="left")
            tk.Button(controls, text="重新识别", command=lambda: self.refresh_async(force=True, direct=True),
                      bg=CARD, fg=ACCENT, relief="flat").pack(side="right")
            sources = {"manual":"手动", "provider":"自动", "reference":"本机参考", "unknown":"未报告"}
            for provider, title in PROVIDERS.items():
                line = tk.Frame(self.body, bg=CARD, padx=8, pady=5)
                line.pack(fill="x", pady=(0, 6))
                plan = (data.get("plan_labels") or {}).get(provider)
                source = (data.get("plan_sources") or {}).get(provider)
                tk.Label(line, text=title, bg=CARD, fg=GEM if provider == "gemini" else GPT,
                         font=("Segoe UI", 9, "bold")).pack(side="left")
                tk.Label(line, text=(plan or "未识别") + " · " + sources.get(source,"未报告"),
                         bg=CARD, fg=INK, wraplength=190).pack(side="left", padx=5)
                self._btn(line, "修改" if plan else "填写", lambda k=provider: self.edit_plan(k))
            if subs:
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
                    cycle = {"annual":"/年", "monthly":"/月"}.get(sub.get("billing_cycle"), "")
                    price_line = f"{cur} {amt:,.0f}{cycle}" if isinstance(amt, (int, float)) else "--"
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
            ("ChatGPT", _pct_text(cdx.get("effective_remaining_percent")), _pct_color(cdx.get("effective_remaining_percent"), GPT), cdx),
            ("Ollama", f"{oll.get('model_count', 0)} 模型" if oll.get("ready") else "离线", OLL if oll.get("ready") else DIM, oll),
        ]
        for idx, (title, val_txt, color, info) in enumerate(cards):
            box = tk.Frame(row, bg=CARD, padx=10, pady=8, width=108)
            box.pack(side="left", fill="both", expand=True, padx=(0 if idx == 0 else 6, 0))
            tk.Label(box, text=title, bg=CARD, fg=DIM, font=("Segoe UI", 8, "bold")).pack(anchor="w")
            tk.Label(box, text=val_txt, bg=CARD, fg=color, font=("Segoe UI", 14, "bold")).pack(anchor="w", pady=(2, 0))
            key = ("gemini", "codex", "ollama")[idx]
            label = (data.get("plan_labels") or {}).get(key)
            if key in PROVIDERS:
                sub = tk.Label(box, text=label or "填写套餐 ›", bg=CARD, fg=DIM, cursor="hand2",
                               font=("Segoe UI", 8), wraplength=124, justify="left")
                sub.pack(anchor="w")
                sub.bind("<Button-1>", lambda event, k=key: self.edit_plan(k))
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

        slots = tk.Frame(self.body, bg=CARD, padx=10, pady=2 if self.compact else 4)
        slots.pack(fill="x", pady=(4 if self.compact else 6, 0))
        tk.Label(slots, text="ChatGPT 可用重置槽", bg=CARD, fg=GPT, font=("Segoe UI", 8, "bold")).pack(side="left")
        self.reset_label = tk.Label(slots, text=_reset_text(data, int(time.time())), bg=CARD, fg=INK,
                                    font=("Segoe UI", 8), wraplength=205, justify="right")
        self.reset_label.pack(side="right", padx=(6, 0))

        activity = data.get("activity") or {}
        if activity:
            def value(key, unit):
                v = activity.get(key)
                return f"{v:g}{unit}" if isinstance(v, (int, float)) else "—"
            status = "  ·  ".join(("Codex 整轮 " + value("rate", " tok/s"), "缓存 " + value("cache", "%"),
                                  "上下文 " + value("context", "%")))
            tk.Label(self.body, text=status, bg=BG, fg=INK, font=("Segoe UI", 9)).pack(anchor="w", pady=(6,0))
            for line in ("GPT 实际路由   " + route_text(activity), token_text(activity.get("tokens"))):
                tk.Label(self.body, text=line, bg=BG, fg=GPT, font=("Segoe UI", 8), justify="left",
                         wraplength=352).pack(anchor="w", pady=(3, 0))
            if not self.compact:
                trend = tk.Canvas(self.body, width=336, height=23, bg=BG, highlightthickness=0)
                if draw_token_trend(trend, activity.get("tokens"), 86, 20, GPT, DIM):
                    trend.create_text(0, 12, text="近 28 日", font=("Segoe UI", 8), fill=DIM, anchor="w")
                    trend.pack(anchor="w", pady=(3, 0))
                else:
                    trend.destroy()
        self.footer.configure(text=f"本机采集 · 更新于 {data.get('collected_at', '--')}")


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
