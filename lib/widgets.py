"""Reusable tkinter/ttk widgets for the booking GUI (log, status bar, seat grid)."""

import math
import tkinter as tk
from tkinter import ttk
from typing import Dict, List, Optional

from ttkbootstrap.constants import *

from . import __version__
from .api_client import SeatInfo

APP_THEME = "flatly"
PALETTE = {
    "background": "#F5F7FA",
    "surface": "#FFFFFF",
    "text": "#1F2937",
    "muted": "#667085",
    "border": "#D9E0E8",
    "primary": "#356AE6",
    "primary_active": "#2858C7",
    "success": "#21875A",
    "warning": "#B26A16",
    "danger": "#C74652",
}


class LogPanel(ttk.Frame):
    """Scrollable log text area."""

    def __init__(self, master, **kwargs) -> None:
        super().__init__(master, **kwargs)
        txt_frame = ttk.Frame(self)
        txt_frame.pack(side=TOP, fill=BOTH, expand=True)
        self.log_text = tk.Text(txt_frame, wrap=tk.WORD, state=tk.DISABLED,
                                font=("Microsoft YaHei UI", 9),
                                bg="#F8FAFC", fg="#344054",
                                insertbackground=PALETTE["primary"],
                                selectbackground="#DCE7FF",
                                relief=tk.FLAT, borderwidth=0,
                                highlightthickness=1, highlightbackground=PALETTE["border"],
                                padx=10, pady=8,
                                spacing1=1, spacing3=2)
        self.log_text.tag_configure("success", foreground=PALETTE["success"])
        self.log_text.tag_configure("error", foreground=PALETTE["danger"])
        self.log_text.tag_configure("warning", foreground=PALETTE["warning"])
        self.log_text.tag_configure("muted", foreground=PALETTE["muted"])
        scrollbar = ttk.Scrollbar(txt_frame, orient=VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        self.log_text.pack(side=LEFT, fill=BOTH, expand=True)
        scrollbar.pack(side=RIGHT, fill=Y)

    def append(self, msg: str) -> None:
        self.log_text.configure(state=tk.NORMAL)
        lowered = msg.lower()
        if any(word in lowered for word in ("失败", "错误", "异常", "过期")):
            tag = "error"
        elif any(word in lowered for word in ("成功", "已保存", "已加载", "获取到")):
            tag = "success"
        elif any(word in lowered for word in ("等待", "正在", "请先", "提示")):
            tag = "warning"
        else:
            tag = "muted"
        self.log_text.insert(tk.END, msg + "\n", tag)
        line_count = int(self.log_text.index("end-1c").split(".")[0])
        if line_count > 400:
            self.log_text.delete("1.0", f"{line_count - 350}.0")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def clear(self) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=tk.DISABLED)


class StatusBar(ttk.Frame):
    """Bottom status bar."""

    def __init__(self, master, **kwargs) -> None:
        super().__init__(master, **kwargs)
        self.violation_label = ttk.Label(self, text="违约额度  --", style="StatusMuted.TLabel")
        self.step_label = ttk.Label(self, text="●  就绪", style="StatusActive.TLabel")
        self.status_label = ttk.Label(self, text="", foreground=PALETTE["text"])
        self.by_label = ttk.Label(
            self, text=f"数图预约 · V{__version__} · by nicola", style="StatusMuted.TLabel"
        )
        self.violation_label.pack(side=LEFT, padx=(14, 0), pady=7)
        self.step_label.pack(side=LEFT, padx=(22, 0), pady=7)
        self.status_label.pack(side=RIGHT, padx=(0, 14), pady=7)
        self.by_label.pack(side=RIGHT, padx=(0, 12), pady=7)

    def set_violations(self, remain: int, total: int) -> None:
        self.violation_label.config(text=f"违约额度  {remain}/{total}")

    def set_step(self, step: str) -> None:
        self.step_label.config(text=f"●  {step}")

    def set_status(self, msg: str, color: str = PALETTE["text"]) -> None:
        self.status_label.config(text=msg, foreground=color)


class SeatGrid(ttk.Frame):
    """Displays seats as coloured buttons in a grid.

    Uses dynamic column count and optional vertical scrolling so that
    even very large seat inventories remain readable without going fullscreen.
    """

    # Thresholds
    MIN_COLS = 5
    MAX_COLS = 30
    TARGET_BTN_PX = 90          # desired button cell width including padding
    SCROLL_MIN_SEATS = 25       # enable scroll when visible seats exceed this
    SCROLL_MAX_ROWS = 18        # enable scroll if rows would exceed this

    def __init__(self, master, **kwargs) -> None:
        super().__init__(master, **kwargs)
        self._buttons: List[ttk.Button] = []
        self._selected_idx: int = -1
        self._seats: List[SeatInfo] = []
        self._visible_seats: List[SeatInfo] = []
        self._original_styles: Dict[int, str] = {}

        self._grid_frame: ttk.Frame = ttk.Frame(self)
        self._grid_frame.pack(fill=BOTH, expand=True, padx=2, pady=3)
        self._scroll_canvas: Optional[tk.Canvas] = None
        self._scroll_frame: Optional[ttk.Frame] = None
        self._empty_label: Optional[ttk.Label] = None

    # -- helpers ----------------------------------------------------------

    def _compute_cols(self, num_seats: int) -> int:
        """Return the number of columns for *num_seats* visible seats."""
        # Start with a width-based estimate
        avail = self.winfo_width()
        if avail < 100:                       # widget not mapped yet
            avail = 900                        # reasonable default
        cols = max(self.MIN_COLS, avail // self.TARGET_BTN_PX)
        cols = min(cols, self.MAX_COLS)

        # If the resulting row count would be huge, force more columns
        rows = math.ceil(num_seats / cols) if cols else num_seats
        if rows > self.SCROLL_MAX_ROWS:
            cols = max(cols, math.ceil(num_seats / self.SCROLL_MAX_ROWS))
        cols = min(cols, self.MAX_COLS)
        return cols

    def _needs_scroll(self, num_seats: int, cols: int) -> bool:
        rows = math.ceil(num_seats / cols) if cols else 0
        return num_seats > self.SCROLL_MIN_SEATS or rows > self.SCROLL_MAX_ROWS

    def _destroy_grid_container(self) -> None:
        """Remove the old grid / scroll container so we can rebuild."""
        if self._scroll_canvas is not None:
            # Destroy the scrollbar+canvas parent frame together so the
            # scrollbar's yview command doesn't fire on a dead canvas.
            if self._scroll_canvas.winfo_exists():
                outer = self._scroll_canvas.master
                # Unbind events to avoid late callbacks
                self._scroll_canvas.unbind("<Configure>")
                outer.destroy()
            self._scroll_canvas = None
        if hasattr(self, '_scroll_frame') and self._scroll_frame is not None:
            self._scroll_frame = None  # already destroyed with outer
        if hasattr(self, '_grid_frame') and self._grid_frame is not None:
            self._grid_frame.destroy()
        if hasattr(self, '_grid_window_id'):
            del self._grid_window_id
        self._grid_frame = ttk.Frame(self)

    def _on_grid_configure(self, _event) -> None:
        """Callback: update canvas scrollregion when inner frame changes size."""
        if self._scroll_canvas is not None:
            self._scroll_canvas.configure(scrollregion=self._scroll_canvas.bbox("all"))

    def _rebuild_container(self) -> None:
        """Clean up stale scroll/inner containers when toggling modes."""
        # Remove any scroll frame children from self
        for child in self._grid_frame.winfo_children():
            child.destroy()
        self._grid_frame.destroy()
        self._grid_frame = ttk.Frame(self)
        self._grid_frame.pack(fill=BOTH, expand=True, padx=5, pady=3)
        self._scroll_canvas = None
        self._scroll_frame = None
        if hasattr(self, '_grid_window_id'):
            del self._grid_window_id

    # -- public API -------------------------------------------------------

    def set_seats(
        self,
        seats: List[SeatInfo],
        show_only_available: bool = True,
        empty_message: Optional[str] = None,
    ) -> None:
        self._seats = seats
        filtered = seats if not show_only_available else [s for s in seats if s.is_available]
        # Sort by numeric portion of seat number, then lexicographically
        def _sort_key(s: SeatInfo) -> tuple:
            num = s.SEAT_NUM
            # Try parsing as int first so "002" < "010"
            try:
                return (0, int(num), "")
            except ValueError:
                return (1, 0, num)
        self._visible_seats = sorted(filtered, key=_sort_key)
        self._selected_idx = -1
        self._buttons = []
        self._original_styles = {}

        num = len(self._visible_seats)
        if num == 0:
            self._destroy_grid_container()
            self._grid_frame.pack(fill=BOTH, expand=True, padx=2, pady=3)
            message = empty_message or (
                "当前条件下没有可用座位" if seats else "选择分区、日期和时段后显示座位"
            )
            self._empty_label = ttk.Label(
                self._grid_frame, text=f"◌\n{message}", style="Empty.TLabel", justify=CENTER
            )
            self._empty_label.pack(expand=True, pady=30)
            self.event_generate("<<SeatSelected>>", when="tail")
            return

        cols = self._compute_cols(num)
        do_scroll = self._needs_scroll(num, cols)

        self._destroy_grid_container()

        if do_scroll:
            # Build a scrollable container
            outer = ttk.Frame(self)
            outer.pack(fill=BOTH, expand=True, padx=5, pady=3)

            self._scroll_canvas = tk.Canvas(
                outer, highlightthickness=0, background=PALETTE["background"]
            )
            vsb = ttk.Scrollbar(outer, orient=VERTICAL, command=self._scroll_canvas.yview)
            inner = ttk.Frame(self._scroll_canvas)
            self._scroll_frame = inner

            self._scroll_canvas.configure(yscrollcommand=vsb.set)
            self._scroll_canvas.pack(side=LEFT, fill=BOTH, expand=True)
            vsb.pack(side=RIGHT, fill=Y)

            # Store the canvas window ID separately from _grid_frame
            self._grid_window_id = self._scroll_canvas.create_window((0, 0), window=inner, anchor="nw")
            # Make inner frame fill the canvas width when the window resizes
            self._scroll_canvas.bind("<Configure>",
                                     lambda _e: self._scroll_canvas.itemconfig(self._grid_window_id, width=max(1, _e.width)))
            # Update scroll region whenever the inner grid changes size
            inner.bind("<Configure>",
                       lambda _e: self._scroll_canvas.config(scrollregion=self._scroll_canvas.bbox("all")))

            # Mouse-wheel scrolling support
            def _on_mousewheel(event):
                if self._scroll_canvas is not None:
                    self._scroll_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

            def _enter_scroll(_e):
                if self._scroll_canvas is not None:
                    self._scroll_canvas.bind_all("<MouseWheel>", _on_mousewheel)

            def _leave_scroll(_e):
                if self._scroll_canvas is not None:
                    self._scroll_canvas.unbind_all("<MouseWheel>")

            self._scroll_canvas.bind("<Enter>", _enter_scroll)
            self._scroll_canvas.bind("<Leave>", _leave_scroll)

            self._grid_frame = inner
        else:
            self._grid_frame.pack(fill=BOTH, expand=True, padx=5, pady=3)

        # --- populate buttons -----------------------------------------------
        for idx, seat in enumerate(self._visible_seats):
            row, col = divmod(idx, cols)
            if seat.IS_APPLIED == "0":
                color = "green"
            elif seat.IS_APPLIED == "3":
                color = "orange"
            else:
                color = "red"

            style_name = ("Green.TButton" if color == "green"
                          else "Danger.TButton" if color == "red"
                          else "Warning.TButton")
            btn = ttk.Button(self._grid_frame, text=seat.SEAT_NUM, style=style_name,
                             command=lambda s=seat, i=idx: self._on_select(s, i),
                             state=tk.NORMAL if seat.is_available else tk.DISABLED)
            btn.grid(row=row, column=col, padx=3, pady=3, sticky=NSEW, ipady=3)
            self._buttons.append(btn)
            self._original_styles[idx] = style_name

        for c in range(cols):
            self._grid_frame.columnconfigure(c, weight=1)
        # Rows get equal weight too so they stretch vertically
        total_rows = math.ceil(num / cols)
        for r in range(total_rows):
            self._grid_frame.rowconfigure(r, weight=1)

    def _on_select(self, seat: SeatInfo, btn_idx: int) -> None:
        if 0 <= self._selected_idx < len(self._buttons):
            prev_style = self._original_styles.get(self._selected_idx, "Toolbutton")
            self._buttons[self._selected_idx].config(style=prev_style)
        self._selected_idx = btn_idx
        self._buttons[btn_idx].config(style="Selected.TButton")
        # Notify parent so multi-day button state updates
        self.event_generate("<<SeatSelected>>", when="tail")

    @property
    def selected_seat(self) -> Optional[SeatInfo]:
        if self._selected_idx >= 0 and self._selected_idx < len(self._visible_seats):
            return self._visible_seats[self._selected_idx]
        return None

    @property
    def available_seats_count(self) -> int:
        return sum(1 for s in self._seats if s.is_available)
