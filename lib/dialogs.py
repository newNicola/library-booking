"""Standalone dialogs for the booking GUI (license key verification)."""

import queue
import threading
import tkinter as tk
from tkinter import ttk

import ttkbootstrap as ttkb
from ttkbootstrap.constants import *
from ttkbootstrap.dialogs import Messagebox

from .control_server import verify_key
from .gui import BookingApp
from .widgets import APP_THEME, PALETTE

MB = Messagebox


def _show_key_dialog():
    """Show key verification window. Returns the ttkb.Window on success, None on cancel."""
    root = ttkb.Window(themename=APP_THEME, title="密钥验证")
    root.resizable(False, False)

    # Center on screen
    w, h = 440, 260
    root.update_idletasks()
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    x = (sw - w) // 2
    y = (sh - h) // 2
    root.geometry(f"{w}x{h}+{x}+{y}")

    style = ttkb.Style()
    style.configure("KeyTitle.TLabel", font=("Microsoft YaHei UI", 16, "bold"))
    root.configure(background=PALETTE["background"])
    style.configure("TFrame", background=PALETTE["background"])
    style.configure("TLabel", background=PALETTE["background"], foreground=PALETTE["text"])
    style.configure("KeyHint.TLabel", font=("Microsoft YaHei UI", 9), foreground=PALETTE["muted"])
    style.configure("Key.TLabel", font=("Microsoft YaHei UI", 9))
    style.configure("Key.TButton", font=("Microsoft YaHei UI", 9), padding=(14, 7))

    frm = ttk.Frame(root, padding=(28, 22))
    frm.pack(fill=BOTH, expand=True)

    ttkb.Label(frm, text="欢迎使用数图预约", style="KeyTitle.TLabel").pack(anchor=W)
    ttkb.Label(frm, text="请输入授权密钥以验证使用权限",
               style="KeyHint.TLabel").pack(anchor=W, pady=(2, 16))

    key_var = tk.StringVar()
    entry = ttkb.Entry(frm, textvariable=key_var, show="•", font=("Microsoft YaHei UI", 10))
    entry.pack(fill=X, ipady=5)
    entry.focus_set()

    reveal_var = tk.BooleanVar(value=False)

    def _toggle_reveal() -> None:
        entry.config(show="" if reveal_var.get() else "•")

    ttk.Checkbutton(frm, text="显示密钥", variable=reveal_var,
                    command=_toggle_reveal).pack(anchor=W, pady=(7, 0))

    result = {"ok": False}
    verify_results: queue.Queue = queue.Queue()

    status_var = tk.StringVar(value="")
    ttkb.Label(frm, textvariable=status_var, style="KeyHint.TLabel").pack(anchor=W, pady=(5, 0))

    def _poll_result() -> None:
        try:
            ok, msg = verify_results.get_nowait()
        except queue.Empty:
            root.after(50, _poll_result)
            return
        button.config(state=tk.NORMAL)
        entry.config(state=tk.NORMAL)
        status_var.set("")
        if ok:
            result["ok"] = True
            root.quit()
        else:
            MB.show_error("验证失败", msg, parent=root)
            entry.delete(0, tk.END)
            entry.focus_set()

    def _submit():
        k = key_var.get().strip()
        if not k:
            return
        button.config(state=tk.DISABLED)
        entry.config(state=tk.DISABLED)
        status_var.set("正在验证…")
        threading.Thread(
            target=lambda: verify_results.put(verify_key(k)),
            daemon=True,
        ).start()

    def _on_enter(_e=None):
        _submit()

    entry.bind("<Return>", _on_enter)

    btn_frame = ttk.Frame(frm)
    btn_frame.pack(fill=X, pady=(14, 0))

    button = ttkb.Button(btn_frame, text="验证并继续", command=_submit, style="Key.TButton")
    button.pack(side=tk.RIGHT)
    ttkb.Button(btn_frame, text="取消", command=root.destroy,
                style="Key.TButton").pack(side=tk.RIGHT, padx=(0, 8))

    root.after(50, _poll_result)
    root.mainloop()

    if not result["ok"]:
        root.destroy()
        return None

    # Clear all key-dialog widgets so the root is ready for the main UI
    for child in root.winfo_children():
        child.destroy()
    root.resizable(True, True)
    return root


def _build_main_app(root) -> "BookingApp":
    """Build the main BookingApp reusing the existing root window."""
    return BookingApp(root)
