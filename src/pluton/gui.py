"""PLUTON graphical interface (tkinter; no extra dependencies). Launch with:  pluton gui

Three screens:  1 Input  ->  2 Analysis (live log)  ->  3 Results.
The GUI is a front end for the CLI: every run builds the same command you could type, runs it as a
subprocess, streams its output, and shows summary.json as a table.
"""
from __future__ import annotations

import math
import os
import queue
import re
import signal
import subprocess
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont

from . import __version__, checks
from .config import Config
from .gui_core import (BG, BLACK, BLACK_HOVER, BORDER, CARD, CRIMSON, CRIMSON_HOVER, DEPARTMENT, DISABLED,
                       DISCLAIMER, FONT_SIZE_DEFAULT, FONT_SIZE_MAX, FONT_SIZE_MIN, GITHUB_URL, LAB_LOGO,
                       LAB_NAME, LAB_URL, MODES, MUTED, SUBTITLE, TEXT, TITLE, TOOL_LOGO, UNIVERSITY,
                       aberration_lines, asset_path, build_command, child_env, clamp_font_size,
                       doctor_command, duplicate_sample_names, existing_results, find_fastqs, load_prefs,
                       open_path, read_summary, row_style, save_prefs, valid_folder_name)

try:  # Pillow gives smooth logo scaling; it is already in the environment (a WisecondorX dependency)
    from PIL import Image, ImageTk
except Exception:  # pragma: no cover
    Image = ImageTk = None

MAX_LOG_LINES = 5000
SEGMENT_OFF = "#E3DED1"


# ── fonts ──────────────────────────────────────────────────────────────────────────────
def _families() -> dict[str, str]:
    return {f.lower(): f for f in tkfont.families()}


def pick_font_family() -> str:
    have = _families()
    for name in ("Roboto", "Segoe UI", "Helvetica Neue", "Noto Sans", "Helvetica", "Arial",
                 "Liberation Sans", "DejaVu Sans", "Ubuntu", "Cantarell"):
        if name.lower() in have:
            return have[name.lower()]
    return tkfont.nametofont("TkDefaultFont").actual("family")


def pick_mono_family() -> str:
    have = _families()
    for name in ("DejaVu Sans Mono", "Liberation Mono", "Consolas", "Menlo", "Cascadia Mono",
                 "Courier New", "Courier"):
        if name.lower() in have:
            return have[name.lower()]
    return tkfont.nametofont("TkFixedFont").actual("family")


class Fonts:
    """Named fonts, all derived from one base size, so changing the size updates every widget at once."""
    SPEC = {"base": (0, False), "bold": (0, True), "small": (-2, False), "title": (16, True),
            "lab": (3, True), "btn": (1, True), "mono": (-1, False), "mono_b": (-1, True), "link": (0, False)}

    def __init__(self, family: str, mono: str, size: int):
        self.size = size
        self._f = {}
        for name, (off, bold) in self.SPEC.items():
            self._f[name] = tkfont.Font(family=mono if name.startswith("mono") else family, size=size + off,
                                        weight="bold" if bold else "normal", underline=(name == "link"))

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return self._f[name]

    def set_size(self, size: int):
        self.size = size
        for name, (off, _) in self.SPEC.items():
            self._f[name].configure(size=size + off)


def load_logo(name: str, max_h: int):
    """Return a PhotoImage scaled to at most max_h pixels tall, or None if the file is missing/unreadable."""
    path = asset_path(name)
    if not path.is_file():
        return None
    try:
        if Image is not None:
            im = Image.open(path).convert("RGBA")
            if im.height > max_h:
                im = im.resize((max(1, round(im.width * max_h / im.height)), max_h),
                               getattr(Image, "Resampling", Image).LANCZOS)
            return ImageTk.PhotoImage(im)
        img = tk.PhotoImage(file=str(path))
        if img.height() > max_h:
            img = img.subsample(math.ceil(img.height() / max_h))
        return img
    except Exception:
        return None


# ── widgets ────────────────────────────────────────────────────────────────────────────
class FlatButton(tk.Label):
    """Solid-colour button with white text (tk.Button ignores colours on macOS, so we draw our own)."""

    def __init__(self, master, text, command, font, kind="black", padx=22, pady=10, **kw):
        self._cols = {"black": (BLACK, BLACK_HOVER), "crimson": (CRIMSON, CRIMSON_HOVER)}
        self._kind, self._command, self._enabled, self._down = kind, command, True, False
        super().__init__(master, text=text, bg=self._cols[kind][0], fg="white", font=font, cursor="hand2",
                         padx=padx, pady=pady, takefocus=1, **kw)
        self.bind("<Enter>", lambda e: self._enabled and self.config(bg=self._cols[self._kind][1]))
        self.bind("<Leave>", lambda e: self._paint())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Return>", lambda e: self._fire())
        self.bind("<space>", lambda e: self._fire())

    def _paint(self):
        self._down = False
        self.config(bg=self._cols[self._kind][0] if self._enabled else DISABLED)

    def _press(self, _):
        if self._enabled:
            self._down = True
            self.config(bg=self._cols[self._kind][1])

    def _release(self, e):
        inside = 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height()
        was_down, self._down = self._down, False
        if was_down and inside:
            self._fire()

    def _fire(self):
        if self._enabled:
            self._command()

    def set_enabled(self, flag: bool):
        self._enabled = flag
        self.config(cursor="hand2" if flag else "arrow")
        self._paint()

    def set_kind(self, kind: str):
        self._kind = kind
        self._paint()

    def set_text(self, text: str):
        self.config(text=text)


class Segmented(tk.Frame):
    """A row of large choices; the selected one is black with white text."""

    def __init__(self, master, options, variable, font, command=None, bg=CARD):
        super().__init__(master, bg=bg)
        self.var, self.command, self.buttons = variable, command, {}
        for value, label in options:
            b = tk.Label(self, text=label, font=font, padx=16, pady=7, cursor="hand2", bd=0)
            b.pack(side="left", padx=(0, 3))
            b.bind("<Button-1>", lambda e, v=value: self._select(v))
            self.buttons[value] = b
        variable.trace_add("write", lambda *_: self._paint())
        self._paint()

    def _select(self, value):
        self.var.set(value)
        if self.command:
            self.command()

    def _paint(self):
        for value, b in self.buttons.items():
            on = self.var.get() == value
            b.config(bg=BLACK if on else SEGMENT_OFF, fg="white" if on else TEXT)


class Link(tk.Label):
    def __init__(self, master, text, url, font, bg=BG):
        super().__init__(master, text=text, fg=CRIMSON, bg=bg, font=font, cursor="hand2")
        self.bind("<Button-1>", lambda e: webbrowser.open(url))
        self.bind("<Enter>", lambda e: self.config(fg=CRIMSON_HOVER))
        self.bind("<Leave>", lambda e: self.config(fg=CRIMSON))


class ScrollFrame(tk.Frame):
    """Vertically scrollable area; stretches to fill the window when there is spare room."""

    def __init__(self, master):
        super().__init__(master, bg=BG)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.vsb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=BG)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self._layout())
        self.canvas.bind("<Configure>", lambda e: self._layout())
        for w in (self.canvas, self.inner):
            w.bind("<Enter>", self._bind_wheel)
            w.bind("<Leave>", self._unbind_wheel)

    def _layout(self):
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        self.canvas.itemconfigure(self._win, width=cw, height=max(ch, self.inner.winfo_reqheight()))
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        need = self.inner.winfo_reqheight() > ch
        if need and not self.vsb.winfo_ismapped():
            self.vsb.pack(side="right", fill="y", before=self.canvas)
        elif not need and self.vsb.winfo_ismapped():
            self.vsb.pack_forget()

    def refresh(self):
        """Recompute the layout. Needed when content shrinks: a frame forced taller than its content never
        receives a <Configure> event, so the stale (too tall) height would otherwise stick."""
        self.update_idletasks()
        self._layout()
        self.update_idletasks()

    def scroll_to_top(self):
        self.refresh()
        self.canvas.yview_moveto(0.0)

    def _bind_wheel(self, _):
        self.canvas.bind_all("<MouseWheel>", self._wheel)
        self.canvas.bind_all("<Button-4>", lambda e: self._wheel(e, 1))
        self.canvas.bind_all("<Button-5>", lambda e: self._wheel(e, -1))

    def _unbind_wheel(self, _):
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.canvas.unbind_all(ev)

    def _wheel(self, e, direction=None):
        if self.inner.winfo_reqheight() <= self.canvas.winfo_height():
            return
        d = direction if direction is not None else (1 if e.delta > 0 else -1)
        self.canvas.yview_scroll(-d * 2, "units")


def card(master, **pack):
    f = tk.Frame(master, bg=CARD, highlightthickness=1, highlightbackground=BORDER, bd=0)
    f.pack(**pack)
    return f


class NameDialog(tk.Toplevel):
    """Small, large-text dialog asking for the name of a new folder."""

    def __init__(self, parent, fonts: Fonts, parent_dir: str):
        super().__init__(parent)
        self.result: str | None = None
        self.title("Create a new folder")
        self.configure(bg=BG)
        self.transient(parent)
        self.resizable(False, False)
        tk.Label(self, text="Name of the new folder", bg=BG, fg=TEXT, font=fonts.bold).pack(
            anchor="w", padx=24, pady=(20, 2))
        tk.Label(self, text=f"It will be created inside:\n{parent_dir}", bg=BG, fg=MUTED, font=fonts.small,
                 justify="left", wraplength=520).pack(anchor="w", padx=24)
        self.var = tk.StringVar()
        e = ttk.Entry(self, textvariable=self.var, width=36, font=fonts.base)
        e.pack(padx=24, pady=12, fill="x")
        self.msg = tk.Label(self, text="", bg=BG, fg=CRIMSON, font=fonts.small)
        self.msg.pack(anchor="w", padx=24)
        row = tk.Frame(self, bg=BG)
        row.pack(fill="x", padx=24, pady=(8, 20))
        FlatButton(row, "Create", self._ok, fonts.btn, kind="crimson", padx=24, pady=8).pack(side="right")
        FlatButton(row, "Cancel", self.destroy, fonts.btn, padx=24, pady=8).pack(side="right", padx=(0, 10))
        self.bind("<Return>", lambda ev: self._ok())
        self.bind("<Escape>", lambda ev: self.destroy())
        e.focus_set()
        self.grab_set()
        self.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_width()) // 2
        y = parent.winfo_rooty() + 120
        self.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _ok(self):
        problem = valid_folder_name(self.var.get())
        if problem:
            self.msg.config(text=problem)
            return
        self.result = self.var.get().strip()
        self.destroy()


# ── the application ────────────────────────────────────────────────────────────────────
class App(tk.Tk):
    STEPS = (("input", "1  Input"), ("analysis", "2  Analysis"), ("results", "3  Results"))

    def __init__(self, config_path: str | None = None):
        super().__init__()
        self.title(f"{TITLE}: NIPT analysis")
        self.configure(bg=BG)
        self.prefs = load_prefs()
        self.F = Fonts(pick_font_family(), pick_mono_family(), clamp_font_size(self.prefs.get("font_size")))
        self._sync_default_fonts()
        self.option_add("*TCombobox*Listbox.font", self.F.base)

        w = max(900, min(1220, self.winfo_screenwidth() - 40))
        h = max(600, min(940, self.winfo_screenheight() - 90))
        self.geometry(f"{w}x{h}")
        self.minsize(900, 580)

        self.cfg = Config.load(config_path)
        self._resolve_defaults()
        self.proc: subprocess.Popen | None = None
        self.q: queue.Queue = queue.Queue()
        self.cancelled = False
        self.run_mode, self.run_outdir = "analyze", ""
        self.inputs: list[str] = []
        self.summary: list[dict] = []
        self.has_run = False
        self.seen: list[str] = []
        self.current = "input"

        self.mode = tk.StringVar(value="analyze")
        self.reference = tk.StringVar(value=self.default_reference)
        self.outdir = tk.StringVar(value=str(Path.cwd() / "pluton_results"))
        self.threads = tk.IntVar(value=max(1, int(self.cfg.threads or 4)))
        self.dedup = tk.StringVar(value=self.cfg.dedup if self.cfg.dedup in ("picard", "samtools", "none")
                                  else "picard")
        self.qc_first = tk.BooleanVar(value=False)
        self.status = tk.StringVar(value="")

        self._styles()
        self._footer()                       # pinned at the bottom: always visible
        self.navbar = tk.Frame(self, bg=BG)  # action buttons of the current screen, also always visible
        self.navbar.pack(side="bottom", fill="x", padx=28, pady=(6, 4))
        self.navs = {k: tk.Frame(self.navbar, bg=BG) for k in ("input", "analysis", "results")}
        self.body = ScrollFrame(self)
        self.body.pack(fill="both", expand=True)
        self.page = self.body.inner
        self._header()
        self._stepbar()
        self.stage = tk.Frame(self.page, bg=BG)
        self.stage.pack(fill="both", expand=True, padx=28, pady=(4, 8))
        self.screens = {"input": tk.Frame(self.stage, bg=BG), "analysis": tk.Frame(self.stage, bg=BG),
                        "results": tk.Frame(self.stage, bg=BG)}
        self._build_input(self.screens["input"])
        self._build_analysis(self.screens["analysis"])
        self._build_results(self.screens["results"])
        self._on_mode()
        self.show("input")

        for seq in ("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"):
            self.bind_all(seq, lambda e: self._zoom(+1))
        for seq in ("<Control-minus>", "<Control-KP_Subtract>"):
            self.bind_all(seq, lambda e: self._zoom(-1))
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── setup ────────────────────────────────────────────────────────────────────────
    def _resolve_defaults(self):
        if not (self.cfg.index and all(checks._bt2_file(self.cfg.index, s) for s in checks.BT2_SUFFIXES)):
            found = checks.find_index(self.cfg.genome_dir) if self.cfg.genome_dir else None
            if found:
                self.cfg.index = found
        self.default_reference = checks.resolve_reference(self.cfg.reference) or self.cfg.reference or ""

    def _sync_default_fonts(self):
        for nm in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont",
                   "TkSmallCaptionFont", "TkIconFont", "TkTooltipFont"):
            try:
                tkfont.nametofont(nm).configure(family=self.F.base.cget("family"), size=self.F.size)
            except tk.TclError:
                pass

    def _styles(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        F = self.F
        s.configure(".", background=BG, foreground=TEXT, font=F.base)
        s.configure("TEntry", fieldbackground="white", foreground=TEXT, bordercolor=BORDER,
                    lightcolor=BORDER, darkcolor=BORDER, padding=8)
        s.configure("Treeview", background="white", fieldbackground="white", foreground=TEXT,
                    bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER, font=F.base)
        s.configure("Treeview.Heading", background=BLACK, foreground="white", relief="flat", padding=8, font=F.bold)
        s.map("Treeview.Heading", background=[("active", BLACK_HOVER)])
        s.map("Treeview", background=[("selected", "#F3D3DA")], foreground=[("selected", TEXT)])
        s.configure("Crimson.Horizontal.TProgressbar", troughcolor="#E4DFD2", background=CRIMSON,
                    bordercolor=BORDER, lightcolor=CRIMSON, darkcolor=CRIMSON, thickness=16)
        for orient in ("Vertical", "Horizontal"):
            s.configure(f"{orient}.TScrollbar", background="#CFCABD", troughcolor=BG, bordercolor=BG,
                        arrowcolor=BLACK, arrowsize=18)
        self._style_rowheight()

    def _style_rowheight(self):
        ttk.Style(self).configure("Treeview", rowheight=self.F.base.metrics("linespace") + 14)

    # ── header / footer / steps ──────────────────────────────────────────────────────
    def _header(self):
        F = self.F
        h = tk.Frame(self.page, bg=BG)
        h.pack(fill="x", padx=28, pady=(10, 2))
        h.columnconfigure(2, weight=1)
        self.tool_img = load_logo(TOOL_LOGO, 72)
        self.lab_img = load_logo(LAB_LOGO, 72)
        if self.tool_img:
            tk.Label(h, image=self.tool_img, bg=BG).grid(row=0, column=0, sticky="w", padx=(0, 16))
            self._icon = load_logo(TOOL_LOGO, 64)
            try:
                self.iconphoto(True, self._icon)
            except Exception:
                pass
        else:
            tk.Label(h, text=TITLE[:1], bg=CRIMSON, fg="white", width=3, font=F.title).grid(
                row=0, column=0, sticky="w", padx=(0, 16))
        tb = tk.Frame(h, bg=BG)
        tb.grid(row=0, column=1, sticky="w")
        tk.Label(tb, text=TITLE, bg=BG, fg=TEXT, font=F.title, anchor="w").pack(anchor="w")
        tk.Label(tb, text=SUBTITLE, bg=BG, fg=MUTED, font=F.base, anchor="w").pack(anchor="w")
        tk.Frame(tb, bg=CRIMSON, height=3, width=120).pack(anchor="w", pady=(3, 0))
        lb = tk.Frame(h, bg=BG)
        lb.grid(row=0, column=2, sticky="e", padx=(16, 14))
        tk.Label(lb, text=LAB_NAME, bg=BG, fg=TEXT, font=F.lab, anchor="e", justify="right").pack(anchor="e")
        tk.Label(lb, text=DEPARTMENT, bg=BG, fg=TEXT, font=F.base, anchor="e", justify="right",
                 wraplength=470).pack(anchor="e")
        tk.Label(lb, text=UNIVERSITY, bg=BG, fg=TEXT, font=F.base, anchor="e", justify="right").pack(anchor="e")
        if self.lab_img:
            tk.Label(h, image=self.lab_img, bg=BG).grid(row=0, column=3, sticky="e")
        else:
            tk.Label(h, text="LAB", bg=BLACK, fg="white", width=5, font=F.lab).grid(row=0, column=3, sticky="e")

    def _stepbar(self):
        bar = tk.Frame(self.page, bg=BG)
        bar.pack(pady=(6, 4))
        self.step_btns = {}
        for key, label in self.STEPS:
            b = FlatButton(bar, label, lambda k=key: self._goto(k), self.F.btn, padx=30, pady=7)
            b.pack(side="left", padx=6)
            self.step_btns[key] = b

    def _footer(self):
        F = self.F
        f = tk.Frame(self, bg=BG)
        f.pack(side="bottom", fill="x", padx=28, pady=(2, 8))
        tk.Label(f, text=f"{DISCLAIMER}   v{__version__}", bg=BG, fg=MUTED, font=F.small, anchor="w",
                 justify="left", wraplength=1000).pack(fill="x")
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=(4, 0))
        tk.Label(row, text="Text size ", bg=BG, fg=MUTED, font=F.small).pack(side="left")
        FlatButton(row, "A-", lambda: self._zoom(-1), F.btn, padx=12, pady=2).pack(side="left", padx=(0, 4))
        FlatButton(row, "A+", lambda: self._zoom(+1), F.btn, padx=12, pady=2).pack(side="left")
        Link(row, "Help (GitHub)", GITHUB_URL, F.link).pack(side="right")
        tk.Label(row, text="      ", bg=BG).pack(side="right")
        Link(row, "Lab website", LAB_URL, F.link).pack(side="right")

    def _zoom(self, delta: int):
        size = clamp_font_size(self.F.size + delta)
        if size == self.F.size:
            return
        self.F.set_size(size)
        self._sync_default_fonts()
        self._style_rowheight()
        self._set_tree_columns()
        self.body.refresh()
        self.prefs["font_size"] = size
        save_prefs(self.prefs)

    def show(self, name: str):
        self.current = name
        for key, fr in self.screens.items():
            fr.pack_forget()
        for fr in self.navs.values():
            fr.pack_forget()
        self.screens[name].pack(fill="both", expand=True)
        self.navs[name].pack(fill="x")
        self._update_steps()
        self.body.scroll_to_top()

    def _goto(self, name: str):
        if self._step_available(name):
            self.show(name)

    def _step_available(self, name: str) -> bool:
        return name == "input" or (name == "analysis" and self.has_run) or (name == "results" and bool(self.summary))

    def _update_steps(self):
        for key, b in self.step_btns.items():
            b.set_enabled(self._step_available(key))
            b.set_kind("crimson" if key == self.current else "black")

    # ── screen 1: input ──────────────────────────────────────────────────────────────
    def _label(self, parent, text, row):
        tk.Label(parent, text=text, bg=CARD, fg=TEXT, font=self.F.bold).grid(
            row=row, column=0, sticky="nw", padx=16, pady=(12, 4))

    def _build_input(self, root):
        F = self.F
        c = card(root, fill="x")
        c.columnconfigure(1, weight=1)

        self._label(c, "What to do", 0)
        Segmented(c, [(k, v[0]) for k, v in MODES.items()], self.mode, F.base, command=self._on_mode).grid(
            row=0, column=1, columnspan=2, sticky="w", padx=8, pady=(10, 4))

        self._label(c, "FASTQ files", 1)
        lf = tk.Frame(c, bg=CARD)
        lf.grid(row=1, column=1, columnspan=2, sticky="ew", padx=8, pady=(10, 4))
        lf.columnconfigure(0, weight=1)
        self.listbox = tk.Listbox(lf, height=6, bg="white", fg=TEXT, selectbackground="#F3D3DA",
                                  selectforeground=TEXT, relief="flat", highlightthickness=1,
                                  highlightbackground=BORDER, highlightcolor=BLACK, activestyle="none",
                                  font=F.base, selectmode="extended", exportselection=False)
        self.listbox.grid(row=0, column=0, sticky="ew")
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.listbox.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.listbox.config(yscrollcommand=sb.set)
        self.listbox.bind("<Delete>", lambda e: self._remove_selected())

        bf = tk.Frame(c, bg=CARD)
        bf.grid(row=2, column=1, columnspan=2, sticky="ew", padx=8, pady=(0, 2))
        FlatButton(bf, "Add files…", self._add_files, F.btn, padx=16, pady=7).pack(side="left", padx=(0, 8))
        FlatButton(bf, "Add folder…", self._add_folder, F.btn, padx=16, pady=7).pack(side="left", padx=(0, 8))
        FlatButton(bf, "Clear", self._clear_inputs, F.btn, padx=16, pady=7).pack(side="left", padx=(0, 14))
        self.count_lbl = tk.Label(c, text="", bg=CARD, fg=MUTED, font=F.small, justify="left", wraplength=190)
        self.count_lbl.grid(row=2, column=0, sticky="ne", padx=16)
        self.input_hint = tk.Label(c, text="", bg=CARD, fg=MUTED, font=F.small, anchor="w", justify="left",
                                   wraplength=860)
        self.input_hint.grid(row=3, column=1, columnspan=2, sticky="w", padx=8)

        self._label(c, "Reference (.npz)", 4)
        self.ref_entry = ttk.Entry(c, textvariable=self.reference, font=F.base)
        self.ref_entry.grid(row=4, column=1, sticky="ew", padx=8, pady=(10, 4))
        self.ref_btn = FlatButton(c, "Browse…", self._browse_reference, F.btn, padx=16, pady=7)
        self.ref_btn.grid(row=4, column=2, sticky="e", padx=(0, 16), pady=(10, 4))
        self.ref_status = tk.Label(c, text="", bg=CARD, anchor="w", font=F.small)
        self.ref_status.grid(row=5, column=1, columnspan=2, sticky="w", padx=8)
        self.reference.trace_add("write", lambda *_: self._refresh_status_lines())

        self._label(c, "Output folder", 6)
        ttk.Entry(c, textvariable=self.outdir, font=F.base).grid(row=6, column=1, sticky="ew", padx=8, pady=(10, 4))
        of = tk.Frame(c, bg=CARD)
        of.grid(row=6, column=2, sticky="e", padx=(0, 16), pady=(10, 4))
        FlatButton(of, "Select existing…", self._select_outdir, F.btn, padx=14, pady=7).pack(side="left", padx=(0, 8))
        FlatButton(of, "Create new…", self._create_outdir, F.btn, padx=14, pady=7).pack(side="left")
        tk.Label(c, text="All results are saved inside this folder (it is created if it does not exist).",
                 bg=CARD, fg=MUTED, font=F.small, anchor="w").grid(row=7, column=1, columnspan=2, sticky="w", padx=8)

        self._label(c, "Threads", 8)
        sf = tk.Frame(c, bg=CARD)
        sf.grid(row=8, column=1, columnspan=2, sticky="w", padx=8, pady=(10, 4))
        FlatButton(sf, "-", lambda: self._step_threads(-1), F.btn, padx=14, pady=3).pack(side="left")
        tk.Label(sf, textvariable=self.threads, bg="white", fg=TEXT, font=F.bold, width=4, padx=4, pady=4,
                 highlightthickness=1, highlightbackground=BORDER).pack(side="left", padx=4)
        FlatButton(sf, "+", lambda: self._step_threads(+1), F.btn, padx=14, pady=3).pack(side="left")
        tk.Label(sf, text="  CPU threads used for alignment", bg=CARD, fg=MUTED, font=F.small).pack(side="left")

        self._label(c, "Duplicate removal", 9)
        Segmented(c, [("picard", "Picard"), ("samtools", "samtools"), ("none", "None")], self.dedup,
                  F.base).grid(row=9, column=1, columnspan=2, sticky="w", padx=8, pady=(10, 4))

        self.qc_label = tk.Label(c, text="FastQC first", bg=CARD, fg=TEXT, font=F.bold)
        self.qc_label.grid(row=10, column=0, sticky="nw", padx=16, pady=(12, 4))
        self.qc_seg = Segmented(c, [(False, "Off"), (True, "On")], self.qc_first, F.base)
        self.qc_seg.grid(row=10, column=1, columnspan=2, sticky="w", padx=8, pady=(10, 4))

        self._label(c, "Genome index", 11)
        self.index_status = tk.Label(c, text="", bg=CARD, anchor="w", font=F.small, justify="left", wraplength=820)
        self.index_status.grid(row=11, column=1, columnspan=2, sticky="w", padx=8, pady=(12, 14))

        nav = self.navs["input"]
        FlatButton(nav, "Check Setup", self._check_setup, F.btn).pack(side="left")
        self.run_btn = FlatButton(nav, "Start Analysis", self._run, F.btn, kind="crimson", padx=34)
        self.run_btn.pack(side="right")

    def _step_threads(self, d: int):
        self.threads.set(max(1, min(256, int(self.threads.get()) + d)))

    # ── input handling ───────────────────────────────────────────────────────────────
    def _add_inputs(self, files: list[str]) -> int:
        added = 0
        for f in files:
            if f not in self.inputs:
                self.inputs.append(f)
                self.listbox.insert("end", f)
                added += 1
        self._update_count()
        return added

    def _update_count(self):
        n = len(self.inputs)
        self.count_lbl.config(text=f"{n} file{'s' if n != 1 else ''} selected" if n else "none selected")

    def _add_files(self):
        files = filedialog.askopenfilenames(parent=self, title="Select FASTQ files", filetypes=[
            ("FASTQ", "*.fastq *.fq *.fastq.gz *.fq.gz"), ("All files", "*.*")])
        self._add_inputs(list(files))

    def _add_folder(self):
        d = filedialog.askdirectory(parent=self, title="Select a folder that contains FASTQ files", mustexist=True)
        if not d:
            return
        found = find_fastqs(d)
        if not found:
            deeper = find_fastqs(d, recursive=True)
            if deeper and messagebox.askyesno(
                    "Look inside subfolders?",
                    f"No FASTQ files directly in:\n{d}\n\nBut {len(deeper)} were found in its subfolders.\n"
                    "Add those?", parent=self):
                found = deeper
            elif not deeper:
                messagebox.showinfo("No FASTQ files",
                                    f"No files ending in .fastq, .fq, .fastq.gz or .fq.gz were found in:\n{d}",
                                    parent=self)
                return
            else:
                return
        added = self._add_inputs(found)
        self.input_hint.config(text=f"Added {added} FASTQ file{'s' if added != 1 else ''} from {d}"
                               + (f" ({len(found) - added} were already in the list)" if added != len(found) else ""),
                               fg=TEXT)

    def _remove_selected(self):
        for i in reversed(self.listbox.curselection()):
            self.listbox.delete(i)
            del self.inputs[i]
        self._update_count()

    def _clear_inputs(self):
        self.listbox.delete(0, "end")
        self.inputs.clear()
        self._update_count()
        self.input_hint.config(text=self._mode_hint(), fg=MUTED)

    def _browse_reference(self):
        f = filedialog.askopenfilename(parent=self, title="Select WisecondorX reference (.npz)",
                                       filetypes=[("NumPy archive", "*.npz"), ("All files", "*.*")])
        if f:
            self.reference.set(f)

    def _select_outdir(self):
        start = self.outdir.get().strip()
        d = filedialog.askdirectory(parent=self, title="Select an existing output folder", mustexist=True,
                                    initialdir=start if Path(start).is_dir() else str(Path.home()))
        if d:
            self.outdir.set(d)

    def _create_outdir(self):
        start = Path(self.outdir.get().strip()).parent
        parent = filedialog.askdirectory(parent=self, title="Where should the new folder be created?",
                                         mustexist=True, initialdir=str(start) if start.is_dir() else str(Path.home()))
        if not parent:
            return
        dlg = NameDialog(self, self.F, parent)
        self.wait_window(dlg)
        if not dlg.result:
            return
        target = Path(parent) / dlg.result
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            messagebox.showerror("Could not create the folder", str(e), parent=self)
            return
        self.outdir.set(str(target))

    def _mode_hint(self) -> str:
        return {"analyze": "Add FASTQ files one by one, or add a whole folder (every .fastq/.fq file in it is listed).",
                "reference": "Add healthy (euploid) control FASTQs, ideally 50 or more. Saved as <output>/reference.npz.",
                "qc": "Add FASTQ files or a folder; FastQC and MultiQC reports go to <output>/qc."}[self.mode.get()]

    def _on_mode(self):
        mode = self.mode.get()
        analyzing = mode == "analyze"
        self.run_btn.set_text({"analyze": "Start Analysis", "reference": "Build Reference", "qc": "Run QC"}[mode])
        self.ref_entry.state(["!disabled"] if analyzing else ["disabled"])
        self.ref_btn.set_enabled(analyzing)
        self.qc_label.config(fg=TEXT if analyzing else MUTED)
        self.input_hint.config(text=self._mode_hint(), fg=MUTED)
        self._refresh_status_lines()

    def _refresh_status_lines(self):
        if not hasattr(self, "ref_status"):
            return
        ref = self.reference.get().strip()
        if self.mode.get() != "analyze":
            self.ref_status.config(text="Not used in this mode.", fg=MUTED)
        elif not ref:
            self.ref_status.config(text="[!] No reference selected (default: reference/reference_dnasolution.npz "
                                        "in the PLUTON folder).", fg=CRIMSON)
        else:
            resolved = checks.resolve_reference(ref)
            if not resolved:
                self.ref_status.config(text=f"[!] Not found: {ref}", fg=CRIMSON)
            else:
                good, msg = checks.check_reference(resolved)
                self.ref_status.config(text=("[OK] " if good else "[!] ") + msg, fg=TEXT if good else CRIMSON)
        idx = self.cfg.index
        have = bool(idx) and all(checks._bt2_file(idx, s) for s in checks.BT2_SUFFIXES)
        self.index_status.config(
            text=(f"[OK] {idx}" if have else "[!] No genome index found. Run ./install.sh or put the index in ref_genome/."),
            fg=TEXT if have else CRIMSON)

    # ── screen 2: analysis ───────────────────────────────────────────────────────────
    def _build_analysis(self, root):
        F = self.F
        top = tk.Frame(root, bg=BG)
        top.pack(fill="x", pady=(4, 6))
        self.an_title = tk.Label(top, text="Analysis", bg=BG, fg=TEXT, font=F.lab, anchor="w")
        self.an_title.pack(fill="x")
        self.progress = ttk.Progressbar(root, mode="determinate", value=0, style="Crimson.Horizontal.TProgressbar")
        self.progress.pack(fill="x")
        tk.Label(root, textvariable=self.status, bg=BG, fg=TEXT, anchor="w", font=F.base, justify="left",
                 wraplength=980).pack(fill="x", pady=(6, 6))
        lf = card(root, fill="both", expand=True)
        lf.columnconfigure(0, weight=1)
        lf.rowconfigure(0, weight=1)
        self.log = tk.Text(lf, bg="white", fg=TEXT, relief="flat", highlightthickness=0, font=F.mono, wrap="word",
                           state="disabled", height=10)
        self.log.tag_configure("cmd", foreground=CRIMSON, font=F.mono_b)
        self.log.tag_configure("err", foreground=CRIMSON)
        self.log.tag_configure("done", foreground=BLACK, font=F.mono_b)
        self.log.grid(row=0, column=0, sticky="nsew", padx=(10, 0), pady=10)
        lsb = ttk.Scrollbar(lf, orient="vertical", command=self.log.yview)
        lsb.grid(row=0, column=1, sticky="ns", pady=10, padx=(0, 6))
        self.log.config(yscrollcommand=lsb.set)
        nav = self.navs["analysis"]
        self.cancel_btn = FlatButton(nav, "Cancel", self._cancel, F.btn)
        self.cancel_btn.pack(side="left")
        self.back_btn = FlatButton(nav, "Back to Input", lambda: self.show("input"), F.btn)
        self.back_btn.pack(side="left", padx=(10, 0))
        self.to_results_btn = FlatButton(nav, "View Results", lambda: self.show("results"), F.btn,
                                         kind="crimson", padx=30)
        self.to_results_btn.pack(side="right")
        self.cancel_btn.set_enabled(False)
        self.to_results_btn.set_enabled(False)

    # ── screen 3: results ────────────────────────────────────────────────────────────
    def _build_results(self, root):
        F = self.F
        top = tk.Frame(root, bg=BG)
        top.pack(fill="x", pady=(4, 6))
        tk.Label(top, text="Results", bg=BG, fg=TEXT, font=F.lab, anchor="w").pack(fill="x")
        self.saved_lbl = tk.Label(top, text="", bg=BG, fg=MUTED, font=F.small, anchor="w", justify="left",
                                  wraplength=980)
        self.saved_lbl.pack(fill="x")

        body = card(root, fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=3)
        body.rowconfigure(1, weight=2)
        tf = tk.Frame(body, bg=CARD)
        tf.grid(row=0, column=0, sticky="nsew", padx=10, pady=(10, 5))
        tf.columnconfigure(0, weight=1)
        tf.rowconfigure(0, weight=1)
        cols = ("sample", "status", "sex", "reads", "aberr", "flags")
        self.tree = ttk.Treeview(tf, columns=cols, show="headings", height=4, selectmode="browse")
        self.tree_cols = (("sample", "Sample", 14), ("status", "Status", 7), ("sex", "Fetal sex", 9),
                          ("reads", "Mapped reads", 12), ("aberr", "Aberrations", 11), ("flags", "Flags", 24))
        for col, text, _ in self.tree_cols:
            self.tree.heading(col, text=text)
        self._set_tree_columns()
        self.tree.tag_configure("signal", foreground=CRIMSON, font=F.bold)
        self.tree.tag_configure("failed", foreground=MUTED)
        self.tree.grid(row=0, column=0, sticky="nsew")
        tsb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        tsb.grid(row=0, column=1, sticky="ns")
        self.tree.config(yscrollcommand=tsb.set)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._show_detail())

        df = tk.Frame(body, bg=CARD)
        df.grid(row=1, column=0, sticky="nsew", padx=10, pady=(5, 10))
        df.columnconfigure(0, weight=1)
        df.rowconfigure(0, weight=1)
        self.detail = tk.Text(df, height=5, width=40, bg="white", fg=TEXT, relief="flat", highlightthickness=1,
                              highlightbackground=BORDER, font=F.mono, wrap="word", state="disabled")
        self.detail.tag_configure("hit", foreground=CRIMSON, font=F.mono_b)
        self.detail.tag_configure("head", font=F.mono_b)
        self.detail.grid(row=0, column=0, sticky="nsew")
        dsb = ttk.Scrollbar(df, orient="vertical", command=self.detail.yview)
        dsb.grid(row=0, column=1, sticky="ns")
        self.detail.config(yscrollcommand=dsb.set)
        self._set_detail("Run an analysis to see results here.\n\n'>>' marks chromosome 13/18/21 findings.")

        nav = self.navs["results"]
        FlatButton(nav, "Open plots", self._open_plots, F.btn).pack(side="left")
        FlatButton(nav, "Open summary.tsv", lambda: self._open_file("summary.tsv"), F.btn).pack(side="left", padx=10)
        FlatButton(nav, "Open results folder", self._open_results_folder, F.btn).pack(side="left")
        FlatButton(nav, "New analysis", lambda: self.show("input"), F.btn, kind="crimson", padx=30).pack(side="right")

    def _set_tree_columns(self):
        if not hasattr(self, "tree"):
            return
        unit = self.F.base.measure("0")
        for col, _, chars in self.tree_cols:
            self.tree.column(col, width=int(unit * chars) + 24, minwidth=int(unit * 5), anchor="w",
                             stretch=(col == "flags"))

    # ── running ──────────────────────────────────────────────────────────────────────
    def _validate(self) -> str | None:
        mode = self.mode.get()
        if not self.inputs:
            return "Add at least one FASTQ file first (use Add files or Add folder)."
        dup = duplicate_sample_names(self.inputs)
        if dup:
            return ("Two files would produce the same sample name and overwrite each other: "
                    + ", ".join(dup) + ".\nRemove one of them (Clear, then add again).")
        if not self.outdir.get().strip():
            return "Choose an output folder (Select existing or Create new)."
        if mode != "qc":
            idx = self.cfg.index
            if not (idx and all(checks._bt2_file(idx, s) for s in checks.BT2_SUFFIXES)):
                return "No bowtie2 genome index found. Run ./install.sh (or put the index in ref_genome/) first."
        if mode == "analyze":
            ref = checks.resolve_reference(self.reference.get().strip())
            if not ref:
                return "Select a WisecondorX reference (.npz)."
            good, msg = checks.check_reference(ref)
            if not good:
                return f"Reference problem: {msg}"
        return None

    def _run(self):
        if self.proc:
            return
        problem = self._validate()
        if problem:
            messagebox.showerror("Cannot start", problem, parent=self)
            return
        mode, outdir = self.mode.get(), self.outdir.get().strip()
        try:
            Path(outdir).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            messagebox.showerror("Cannot use that output folder", str(e), parent=self)
            return
        force = False
        if mode != "qc":
            done = existing_results(outdir, mode, self.inputs)
            if done:
                shown = ", ".join(done[:4]) + (f" and {len(done) - 4} more" if len(done) > 4 else "")
                ans = messagebox.askyesnocancel(
                    "Earlier results found",
                    f"This output folder already has results for: {shown}.\n\n"
                    "YES: reuse them (faster).\nNO: start over and recompute everything.\n"
                    "CANCEL: go back.\n\nChoose NO if you replaced a FASTQ file with a new one of the same name.",
                    parent=self)
                if ans is None:
                    return
                force = ans is False
        ref = checks.resolve_reference(self.reference.get().strip()) if mode == "analyze" else None
        cmd = build_command(mode, self.inputs, outdir, reference=ref, threads=int(self.threads.get()),
                            dedup=self.dedup.get(), qc=self.qc_first.get(), force=force,
                            index=self.cfg.index or None)
        self.run_mode, self.run_outdir = mode, outdir
        self.summary = []
        self.an_title.config(text={"analyze": "Analysis in progress", "reference": "Building the reference",
                                   "qc": "Quality check"}[mode])
        self._start(cmd)

    def _check_setup(self):
        if self.proc:
            return
        ref = checks.resolve_reference(self.reference.get().strip()) if self.mode.get() == "analyze" else None
        self.run_mode, self.run_outdir = "doctor", ""
        self.an_title.config(text="Setup check")
        self._start(doctor_command(ref))

    def _start(self, cmd: list[str]):
        self._log_clear()
        self._log("$ " + " ".join(cmd) + "\n\n", "cmd")
        try:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                         bufsize=1, env=child_env(), cwd=str(Path.cwd()),
                                         start_new_session=(os.name != "nt"))
        except OSError as e:
            messagebox.showerror("Could not start", str(e), parent=self)
            self.proc = None
            return
        self.has_run, self.cancelled, self.seen = True, False, []
        self.status.set("Starting…")
        self.progress.config(mode="indeterminate")
        self.progress.start(14)
        self._set_busy(True)
        self.show("analysis")
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        self.after(100, self._drain)

    def _reader(self, proc):
        for line in proc.stdout:  # type: ignore[union-attr]
            self.q.put(line)
        proc.wait()
        self.q.put(None)

    def _drain(self):
        done = False
        try:
            for _ in range(400):
                line = self.q.get_nowait()
                if line is None:
                    done = True
                    break
                self._log(line, "err" if re.search(r"\bERROR\b|Traceback|MISSING", line) else None)
                m = re.search(r"\[([^\]]+)\]\s+(.*\S)", line)
                if m and "INFO" in line:
                    name = m.group(1)
                    if name not in self.seen:
                        self.seen.append(name)
                    total = max(len(self.inputs), len(self.seen))
                    self.status.set(f"Sample {self.seen.index(name) + 1} of {total}: {name}: {m.group(2)}")
        except queue.Empty:
            pass
        if done:
            self._finish()
        else:
            self.after(100, self._drain)

    def _finish(self):
        rc = self.proc.returncode if self.proc else -1
        self.proc = None
        self.progress.stop()
        self.progress.config(mode="determinate", value=0)
        self._set_busy(False)
        if self.cancelled:
            self.status.set("Cancelled. You can go back and change the input.")
            self._log("\nCancelled.\n", "err")
            return
        msg = self._finished_text(rc)
        self.status.set(msg)
        self._log("\n" + msg + "\n", "done" if rc == 0 else "err")
        if self.run_mode == "analyze":
            self.summary = read_summary(self.run_outdir)
            self._fill_results()
            if self.summary:
                self.saved_lbl.config(text=("Analysis finished. " if rc == 0 else "Analysis finished with problems. ")
                                      + f"Results saved in: {self.run_outdir}")
                self.to_results_btn.set_enabled(True)
                self.show("results")
                return
        if self.run_mode == "reference" and rc == 0:
            ref = str(Path(self.run_outdir) / "reference.npz")
            if messagebox.askyesno("Reference built", f"Saved:\n{ref}\n\nUse it as the reference for analyses?",
                                   parent=self):
                self.mode.set("analyze")
                self.reference.set(ref)
                self._on_mode()
                self.show("input")
        self._update_steps()

    def _finished_text(self, rc: int) -> str:
        """The sentence shown when a job ends, e.g. 'Analysis finished. Results are in: <folder>'."""
        what = {"analyze": "Analysis", "reference": "Reference building", "qc": "Quality check",
                "doctor": "Setup check"}.get(self.run_mode, "Job")
        if rc != 0:
            return f"{what} finished with problems (exit code {rc}). See the log above."
        extra = {"analyze": f" Results are in: {self.run_outdir}",
                 "qc": f" Reports are in: {Path(self.run_outdir) / 'qc'}",
                 "reference": f" Reference saved as: {Path(self.run_outdir) / 'reference.npz'}"}.get(self.run_mode, "")
        return f"{what} finished.{extra}"

    def _cancel(self):
        if not self.proc:
            return
        self.cancelled = True
        try:
            if os.name == "nt":
                self.proc.terminate()
            else:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        self.status.set("Cancelling…")

    def _set_busy(self, busy: bool):
        self.run_btn.set_enabled(not busy)
        self.cancel_btn.set_enabled(busy)
        self.back_btn.set_enabled(not busy)
        self.to_results_btn.set_enabled((not busy) and bool(self.summary))
        self._update_steps()

    def _on_close(self):
        if self.proc and not messagebox.askyesno("Quit", "A job is still running. Stop it and quit?", parent=self):
            return
        if self.proc:
            self._cancel()
        self.destroy()

    # ── log / results ────────────────────────────────────────────────────────────────
    def _log(self, text: str, tag: str | None = None):
        self.log.config(state="normal")
        self.log.insert("end", text, tag or ())
        n = int(self.log.index("end-1c").split(".")[0])
        if n > MAX_LOG_LINES:
            self.log.delete("1.0", f"{n - MAX_LOG_LINES}.0")
        self.log.see("end")
        self.log.config(state="disabled")

    def _log_clear(self):
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")

    def _fill_results(self):
        self.tree.delete(*self.tree.get_children())
        for i, s in enumerate(self.summary):
            style = row_style(s)
            reads = f"{s['mapped_reads']:,}" if s.get("mapped_reads") else "-"
            flags = "; ".join(s.get("flags", [])) or (s.get("error") or "-").splitlines()[0]
            self.tree.insert("", "end", iid=str(i), tags=(style,) if style != "normal" else (),
                             values=(s["sample"], s["status"], s.get("gender") or "-", reads,
                                     len(s.get("aberrations", [])), flags))
        if self.summary:
            self.tree.selection_set("0")
        else:
            self._set_detail("No results were written. See the log on the Analysis screen.")

    def _show_detail(self):
        sel = self.tree.selection()
        if not sel:
            return
        s = self.summary[int(sel[0])]
        lines = aberration_lines(s)
        text = f"{s['sample']}\nFetal sex: {s.get('gender') or '-'}\n"
        if s.get("status") != "ok":
            text += f"FAILED: {s.get('error', '')}\n"
        flags = s.get("flags", [])
        if flags:
            text += "\nFlags:\n" + "\n".join(f"  {f}" for f in flags) + "\n"
        text += f"\nAberrations called: {len(lines)}\n" + ("\n".join(lines) if lines else "  none")
        self._set_detail(text, hits=True)

    def _set_detail(self, text: str, hits: bool = False):
        self.detail.config(state="normal")
        self.detail.delete("1.0", "end")
        for i, line in enumerate(text.split("\n")):
            tag = "hit" if hits and line.startswith(">>") else ("head" if hits and i == 0 else ())
            self.detail.insert("end", line + "\n", tag)
        self.detail.config(state="disabled")

    # ── open things ──────────────────────────────────────────────────────────────────
    def _open_results_folder(self):
        d = Path(self.run_outdir or self.outdir.get().strip())
        if d.is_dir():
            open_path(str(d))
        else:
            messagebox.showinfo("Nothing yet", f"This folder does not exist yet:\n{d}", parent=self)

    def _open_file(self, name: str):
        f = Path(self.run_outdir or self.outdir.get().strip()) / name
        if f.is_file():
            open_path(str(f))
        else:
            messagebox.showinfo("Not found", f"{f} does not exist yet.", parent=self)

    def _open_plots(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Select a sample", "Select a sample in the table first.", parent=self)
            return
        name = self.summary[int(sel[0])]["sample"]
        d = Path(self.run_outdir) / "samples" / name / f"{name}.plots"
        if not d.is_dir():
            d = Path(self.run_outdir) / "samples" / name
        if d.is_dir():
            open_path(str(d))
        else:
            messagebox.showinfo("Not found", f"No plots folder for {name}.", parent=self)


def launch(config_path: str | None = None) -> int:
    try:  # bundled Roboto (see fonts.py); must be registered BEFORE the window exists
        from .fonts import register_bundled_fonts
        register_bundled_fonts()
    except Exception:
        pass
    try:
        app = App(config_path)
    except tk.TclError as e:
        print("PLUTON GUI could not open a window (is a display available?)\n"
              f"  {e}\nOn a remote server use `ssh -X`, or use the command-line interface.")
        return 2
    app.mainloop()
    return 0
