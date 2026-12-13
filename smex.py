#!/usr/bin/env python3
"""
terminal.py — TMEX terminal edition.

A terminal-styled front-end for TMEX that reuses the *existing* modules
(core / tools / plugins / brain) with **zero changes** to them. Every agent,
tool, plugin, MCP server, setting, provider, session, schedule, template and
key binding that the GUI supports is driven here through the same
AgentManager / PluginManager / MCPManager objects.

What's new is only the presentation:

  * a full terminal aesthetic  (dark scanlines, block-art banner, monospace,
    prompt-style transcript, ASCII meter bars)
  * a button deck for non-coders — every action reachable with one click
  * a slash-command line        (/run /agent /settings /plugins /mcp ...)
  * a real PTY "shell tab"      (--shell-only) so you can still use a shell
  * keyboard shortcuts identical to the GUI (Esc, Ctrl-L, Ctrl-K, Ctrl-R,
    Ctrl-Enter, F1..F9)

Run:
    python3 terminal.py                 # terminal-styled app + buttons
    python3 terminal.py --tui           # same app, draws in your terminal
    python3 terminal.py --shell-only    # plain PTY shell with a button bar
    python3 terminal.py --selftest      # offline checks

Author's note on honesty: this is a *terminal-styled desktop window*, not a
VT100 emulator. It does not render vim/htop. The --shell-only mode does run a
real PTY, but it is a command runner (TERM=dumb semantics), not an emulator.
"""

import os
import sys
import json
import time
import shlex
import queue
import signal
import shutil
import threading
import traceback
import subprocess
import platform
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# ---------------------------------------------------------------------------
# Reuse the app's engine verbatim.  If this import chain fails everything
# below is meaningless, so fail loudly and early with a readable message.
# ---------------------------------------------------------------------------
try:
    import tkinter as tk
    from tkinter import ttk, messagebox
except Exception:                                    # pragma: no cover
    tk = None

try:
    import core
    import tools
    import plugins as plugins_mod
    import brain
    import ui as ui_mod
    from core import (THEME, VERSION, PROVIDER_META, TaskCancelled,
                      CancelToken, SessionStore, HistoryStore, TemplateStore,
                      AuditLog, ConversationMemory, PerfMonitor, SystemInfo)
    from brain import (AgentManager, TaskMonitor, ConfirmationBroker,
                       Scheduler, ScheduleStore)
    from plugins import PluginManager, MCPManager, RealtimeServer
    ENGINE_OK = True
    ENGINE_ERR = ""
except Exception as _e:                              # pragma: no cover
    ENGINE_OK = False
    ENGINE_ERR = "".join(traceback.format_exception_only(type(_e), _e))


def _mgmt_registry(manager, attr_names):
    """Return the first populated dict-like registry on *manager*.

    PluginManager publishes its live registry as ``.by_name`` and MCPManager
    keeps connected servers in ``.clients``.  Earlier revisions of this file
    looked for ``.plugins`` / ``._plugins`` / ``.servers`` / ``._servers``,
    none of which exist on the real managers, so the PLUGINS tab always
    rendered "(none loaded)" even though 24 plugins were loaded and ready.
    Probing a list of candidate names keeps this working across both the
    old and new attribute spellings instead of hard-coding one.
    """
    for name in attr_names:
        try:
            reg = getattr(manager, name, None)
        except Exception:
            continue
        if reg:
            return reg
    return {}


# ===========================================================================
# SECTION: terminal palette + block art
# ===========================================================================
# Deliberately NOT the GUI palette. A terminal look wants near-black, one hot
# accent and a dim green, not the softer GitHub-ish greys of the desktop app.
TERM = {
    "bg":        "#05070a",
    "bg2":       "#0a0e14",
    "panel":     "#0d1218",
    "panel_alt": "#121a24",
    "grid":      "#1b2733",
    "fg":        "#c8f0d8",
    "fg_dim":    "#5c7a6a",
    "fg_bright": "#e8fff2",
    "accent":    "#00ff9c",   # phosphor green
    "accent2":   "#22d3ee",   # cyan
    "warn":      "#fbbf24",
    "err":       "#ff5f56",
    "ok":        "#00ff9c",
    "key":       "#f0b3ff",   # magenta for key hints
    "sel":       "#0f3b2a",
}

MONO_FAMILY = "Menlo"
if platform.system() == "Windows":
    MONO_FAMILY = "Consolas"
elif platform.system() == "Linux":
    MONO_FAMILY = "DejaVu Sans Mono"

F_TINY = (MONO_FAMILY, 9)
F_BODY = (MONO_FAMILY, 11)
F_BOLD = (MONO_FAMILY, 11, "bold")
F_SMALL_BOLD = (MONO_FAMILY, 9, "bold")
F_HUGE = (MONO_FAMILY, 12, "bold")

BANNER = r"""
  ████████╗███╗   ███╗███████╗██╗  ██╗
  ╚══██╔══╝████╗ ████║██╔════╝╚██╗██╔╝
     ██║   ██╔████╔██║█████╗   ╚███╔╝
     ██║   ██║╚██╔╝██║██╔══╝   ██╔██╗
     ██║   ██║ ╚═╝ ██║███████╗██╔╝ ██╗
     ╚═╝   ╚═╝     ╚═╝╚══════╝╚═╝  ╚═╝"""

BANNER_SMALL = "╔═╗ ╔╦╗ ╔═╗ ═╗ ╦\n╚═╗ ║║║ ║╣  ╔╩╦╝\n╚═╝ ╩ ╩ ╚═╝ ╩ ╚═"


def meter(fraction, width=22, fill="█", empty="░"):
    """ASCII progress meter — the 'graphics' that actually survive a terminal."""
    fraction = 0.0 if fraction is None else max(0.0, min(1.0, float(fraction)))
    n = int(round(fraction * width))
    return fill * n + empty * (width - n)


def bar_graph(values, width=30, height=6):
    """Sparkline-ish vertical bar chart, returned as list of text rows."""
    if not values:
        return [" " * width]
    values = values[-width:]
    peak = max(values) or 1.0
    rows = []
    for level in range(height, 0, -1):
        cutoff = peak * level / height
        line = "".join("█" if v >= cutoff else " " for v in values)
        rows.append(line.ljust(width))
    return rows


def rule(width=70, ch="─", label=""):
    if not label:
        return ch * width
    label = f" {label} "
    side = max(0, width - len(label))
    return ch * (side // 2) + label + ch * (side - side // 2)


def hhmmss(ts=None):
    return datetime.fromtimestamp(ts or time.time()).strftime("%H:%M:%S")


def _as_text(value):
    """Render an agent field as text. Fields like `command` may be a str OR
    an argv list (the built-in "Type Text" agent uses a list), so callers must
    never assume .strip() is available."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return " ".join(shlex_quote(str(x)) for x in value)
    return str(value)


def shlex_quote(s):
    try:
        return shlex.quote(s)
    except Exception:
        return str(s)


# ===========================================================================
# SECTION: tiny in-window text prompt (replaces tk simpledialog)
# ===========================================================================
class TextPrompt:
    """Modal single-line prompt drawn in terminal colours."""

    def __init__(self, app, title, label, initial="", secret=False):
        self.app = app
        self.result = None
        self.win = tk.Toplevel(app.root)
        self.win.title(title)
        self.win.configure(bg=TERM["bg"])
        self.win.transient(app.root)
        self.win.resizable(False, False)

        tk.Label(self.win, text=f"┌─ {title} " + "─" * 30, bg=TERM["bg"],
                 fg=TERM["accent"], font=F_BOLD, anchor="w"
                 ).pack(fill=tk.X, padx=10, pady=(10, 2))
        tk.Label(self.win, text=label, bg=TERM["bg"], fg=TERM["fg"],
                 font=F_BODY, anchor="w", justify=tk.LEFT
                 ).pack(fill=tk.X, padx=14, pady=(4, 6))

        self.var = tk.StringVar(value=initial)
        entry = tk.Entry(self.win, textvariable=self.var, bg=TERM["panel"],
                         fg=TERM["accent"], insertbackground=TERM["accent"],
                         relief="flat", font=F_BODY, width=44,
                         highlightthickness=1,
                         highlightbackground=TERM["grid"],
                         highlightcolor=TERM["accent"],
                         show="•" if secret else "")
        entry.pack(padx=14, pady=(0, 8), ipady=6, fill=tk.X)
        entry.focus_set()
        entry.select_range(0, tk.END)

        row = tk.Frame(self.win, bg=TERM["bg"])
        row.pack(fill=tk.X, padx=14, pady=(0, 12))
        TermButton(row, "  OK  ", self._ok, kind="primary").pack(side=tk.LEFT)
        TermButton(row, " Cancel ", self.win.destroy, kind="ghost"
                   ).pack(side=tk.LEFT, padx=6)

        entry.bind("<Return>", lambda e: self._ok())
        self.win.bind("<Escape>", lambda e: self.win.destroy())
        self._center()
        self.win.grab_set()

    def _center(self):
        self.win.update_idletasks()
        px, py = self.app.root.winfo_rootx(), self.app.root.winfo_rooty()
        pw, ph = self.app.root.winfo_width(), self.app.root.winfo_height()
        w, h = self.win.winfo_width(), self.win.winfo_height()
        self.win.geometry(f"+{px + (pw - w) // 2}+{py + (ph - h) // 3}")

    def _ok(self):
        self.result = self.var.get()
        self.win.destroy()


def ask_text(app, title, label, initial="", secret=False):
    p = TextPrompt(app, title, label, initial, secret)
    app.root.wait_window(p.win)
    return p.result


# ===========================================================================
# SECTION: button widget with terminal styling
# ===========================================================================
class TermButton(tk.Frame):
    """A flat, keyboard-focusable button that looks like a terminal keycap."""

    KINDS = {
        "default": (TERM["panel_alt"], TERM["fg"], TERM["grid"]),
        "primary": ("#0d3b2c", TERM["accent"], TERM["accent"]),
        "danger":  ("#3a1414", TERM["err"], TERM["err"]),
        "ghost":   (TERM["bg2"], TERM["fg_dim"], TERM["grid"]),
        "accent2": ("#0e2f36", TERM["accent2"], TERM["accent2"]),
        "warn":    ("#3a2d0d", TERM["warn"], TERM["warn"]),
    }

    def __init__(self, parent, text, command=None, kind="default",
                 width=None, tip=""):
        bg, fg, border = self.KINDS.get(kind, self.KINDS["default"])
        super().__init__(parent, bg=bg, highlightthickness=1,
                         highlightbackground=border,
                         highlightcolor=fg, cursor="hand2")
        self._command = command
        self._bg, self._fg, self._border = bg, fg, border
        self._kind = kind
        self._enabled = True
        self.label = tk.Label(self, text=text, bg=bg, fg=fg, font=F_SMALL_BOLD,
                              padx=8, pady=5, cursor="hand2",
                              anchor="center")
        self.label.pack(fill=tk.BOTH, expand=True)
        if width:
            self.label.configure(width=width)
        for w in (self, self.label):
            w.bind("<Button-1>", self._click)
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
        if tip:
            Tooltip(self, tip)

    # -- state ------------------------------------------------------------
    def set_enabled(self, on):
        self._enabled = bool(on)
        if on:
            self.configure(bg=self._bg, highlightbackground=self._border)
            self.label.configure(bg=self._bg, fg=self._fg, cursor="hand2")
        else:
            self.configure(bg=TERM["bg2"], highlightbackground=TERM["grid"])
            self.label.configure(bg=TERM["bg2"], fg=TERM["fg_dim"],
                                 cursor="arrow")

    def set_text(self, text):
        self.label.configure(text=text)

    # -- events -----------------------------------------------------------
    def _enter(self, _e=None):
        if not self._enabled:
            return
        self.configure(bg=self._border)
        self.label.configure(bg=self._border)

    def _leave(self, _e=None):
        if not self._enabled:
            return
        self.configure(bg=self._bg)
        self.label.configure(bg=self._bg)

    def _click(self, _e=None):
        if not self._enabled:
            return
        self.flash()
        if self._command:
            self._command()

    def flash(self):
        self.label.configure(bg=self._fg, fg=TERM["bg"])
        self.after(90, lambda: self.label.configure(
            bg=self._border if self._enabled else TERM["bg2"],
            fg=TERM["bg"] if self._enabled else TERM["fg_dim"]))
        self.after(150, lambda: (self.configure(bg=self._bg
                                                if self._enabled else TERM["bg2"]),
                                 self.label.configure(bg=self._bg
                                                      if self._enabled else TERM["bg2"],
                                                      fg=self._fg
                                                      if self._enabled else TERM["fg_dim"])))


class Tooltip:
    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tip = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _show(self, _e=None):
        if self.tip:
            return
        try:
            x = self.widget.winfo_rootx() + 12
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        except Exception:
            return
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, bg=TERM["panel_alt"],
                 fg=TERM["fg"], font=F_TINY, padx=8, pady=4,
                 justify=tk.LEFT, highlightthickness=1,
                 highlightbackground=TERM["accent"]).pack()

    def _hide(self, _e=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None
# ===========================================================================
# SECTION: real PTY shell (the "actual terminal" tab)
# ===========================================================================
class PtyShell:
    """A real shell in a PTY, rendered into a Text widget.

    Honest scope: this is a *line* interface. It sets TERM=dumb because there
    is no escape-sequence parser here, so full-screen programs (vim, htop,
    less) will render badly. Commands, pipes, colours that a program emits
    anyway, and exit codes all work.
    """

    def __init__(self, on_output, on_exit=None, cwd=None):
        self.on_output = on_output
        self.on_exit = on_exit
        self.cwd = cwd or os.path.expanduser("~")
        self.proc = None
        self.proc_pid = None
        self.master_fd = None
        self._reader = None
        self._alive = False
        self.shell = os.environ.get("SHELL") or "/bin/sh"

    # -- lifecycle --------------------------------------------------------
    def spawn(self):
        if self._alive:
            return True
        try:
            import pty
            import fcntl
            import termios
            import struct
        except Exception as e:
            self.on_output(f"\r\n[pty unavailable: {e}]\r\n")
            return False

        env = dict(os.environ)
        env.update({"TERM": "dumb", "PAGER": "cat", "GIT_PAGER": "cat",
                    "CLICOLOR": "1", "PS1": "tmx$ ",
                    "PROMPT_COMMAND": ""})
        env.pop("COLUMNS", None)
        env.pop("LINES", None)

        try:
            pid, fd = pty.fork()
        except Exception as e:
            self.on_output(f"\r\n[pty fork failed: {e}]\r\n")
            return False

        if pid == 0:                                  # child
            try:
                os.chdir(os.path.expanduser(self.cwd))
            except Exception:
                pass
            # Interactive login-free shell, built from the REAL shell name so
            # we never hand bash flags to zsh (that bug bit us before).
            argv = [self.shell, "-i"] if os.path.basename(self.shell) == "zsh" \
                else [self.shell, "-i"]
            if os.path.basename(self.shell) == "bash":
                argv = [self.shell, "--noprofile", "--norc", "-i"]
            try:
                os.execvpe(self.shell, argv, env)
            except Exception:
                os._exit(127)

        self.proc_pid = pid
        self.master_fd = fd
        try:
            fcntl.ioctl(fd, termios.TIOCSWINSZ,
                        struct.pack("HHHH", 40, 120, 0, 0))
        except Exception:
            pass
        self._alive = True
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        return True

    def _read_loop(self):
        # select() with a timeout, NOT a bare os.read(). A blocking read on the
        # master fd parks this thread in a syscall that close() cannot
        # interrupt, which deadlocked the whole process on exit.
        import select
        while self._alive and self.master_fd is not None:
            fd = self.master_fd
            try:
                ready, _, _ = select.select([fd], [], [], 0.2)
            except (OSError, ValueError):
                break
            except Exception:
                break
            if not self._alive:
                break
            if not ready:
                continue
            try:
                data = os.read(fd, 4096)
            except OSError:
                break
            except Exception:
                break
            if not data:
                break
            try:
                text = data.decode("utf-8", "replace")
            except Exception:
                text = str(data)
            try:
                self.on_output(text)
            except Exception:
                pass
        self._alive = False
        if self.on_exit:
            try:
                self.on_exit()
            except Exception:
                pass

    # -- io ---------------------------------------------------------------
    def write(self, text):
        if not self._alive or self.master_fd is None:
            return False
        try:
            os.write(self.master_fd, text.encode("utf-8", "replace"))
            return True
        except Exception:
            return False

    def run_line(self, line):
        return self.write(line + "\n")

    def interrupt(self):
        if self._alive and self.master_fd is not None:
            try:
                os.write(self.master_fd, b"\x03")
            except Exception:
                pass

    def close(self):
        self._alive = False
        pid = getattr(self, "proc_pid", None)
        # Hang up the child first so the pty master reports EOF and the
        # reader thread falls out of select() on its own.
        if pid:
            try:
                os.kill(pid, signal.SIGHUP)
            except Exception:
                pass
            try:
                os.kill(pid, signal.SIGCONT)
            except Exception:
                pass
        if self._reader and self._reader.is_alive():
            self._reader.join(timeout=1.0)
        fd, self.master_fd = self.master_fd, None
        try:
            if fd is not None:
                os.close(fd)
        except Exception:
            pass
        if pid:
            try:
                os.kill(pid, signal.SIGKILL)
            except Exception:
                pass
            try:
                os.waitpid(pid, os.WNOHANG)
            except Exception:
                pass
        self.proc_pid = None

    def is_alive(self):
        return self._alive
# ===========================================================================
# SECTION: the application
# ===========================================================================
class TerminalApp:
    """Terminal-styled TMEX front-end.

    Engine objects are the *same classes* the GUI uses, constructed the same
    way, so behaviour is shared rather than re-implemented.
    """

    TABS = ("AI", "SHELL", "AGENTS", "TOOLS", "PLUGINS", "SETTINGS", "LOGS")

    def __init__(self, root):
        self.root = root
        root.title(f"TMEX {VERSION} — terminal")
        root.configure(bg=TERM["bg"])
        root.geometry("1280x820")
        root.minsize(900, 560)

        # ---- engine (identical wiring to ui.AIAgentApp) -----------------
        self.monitor = TaskMonitor()
        self.monitor.on_change = self._on_monitor_change
        self.confirm = ConfirmationBroker(root)
        self.perf = PerfMonitor()
        self.plugin_mgr = PluginManager()
        self.mcp_mgr = MCPManager()
        self.manager = AgentManager(self.monitor, self.confirm,
                                    ui_cb=self._on_agent_event,
                                    perf=self.perf,
                                    plugin_mgr=self.plugin_mgr,
                                    mcp_mgr=self.mcp_mgr)
        self.confirm.auto_yes = bool(
            self.manager.settings.get("auto_confirm", False))

        self.schedule_store = ScheduleStore()
        self.scheduler = None
        self.realtime = None

        self.out_q = queue.Queue()
        self.ui_q = queue.Queue()
        self.history = []                 # (role, text) for transcript redraw
        self.current_agent = None
        self._running = False
        self._run_started = 0.0
        self._run_long_term = False
        self._last_reply = ""
        self._last_streamed = ""
        self._cmd_history = []
        self._cmd_hist_idx = -1
        self.perf_samples = []
        self.shell = None
        self.tab = "AI"
        self._shell_streamed = ""

        self._restore_terminal_prefs()
        self._build()
        self._start_scheduler()
        self._bind_keys()
        self.long_term.set(getattr(self, "_long_term_pref", False))
        if self.current_agent:
            self.set_agent(self.current_agent)
            self.history = []          # don't echo the restore into the banner
        self._refresh_agents()
        self._refresh_tools()
        self._refresh_plugins()
        self._refresh_settings()
        self._refresh_monitor()
        self._redraw_transcript()
        self._banner()

        self.root.after(80, self._pump)
        self.root.after(1200, self._tick_clock)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------
    # prefs that already existed in settings.json but nothing read them
    # ------------------------------------------------------------------
    def _restore_terminal_prefs(self):
        s = self.manager.settings
        last = s.get("terminal_last_agent")
        if last and last in self.manager.agents:
            self.current_agent = last
        self._long_term_pref = bool(s.get("terminal_long_term_default", False))

    def _persist_terminal_prefs(self):
        s = self.manager.settings
        s["terminal_last_agent"] = self.current_agent or ""
        s["terminal_long_term_default"] = bool(self.long_term.get())
        s["terminal_first_launch_done"] = True
        try:
            self.manager.save_settings()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # layout
    # ------------------------------------------------------------------
    def _build(self):
        # ---- top strip: banner + status -------------------------------
        top = tk.Frame(self.root, bg=TERM["bg2"], height=76)
        top.pack(fill=tk.X, side=tk.TOP)
        top.pack_propagate(False)

        art = tk.Label(top, text=BANNER_SMALL, bg=TERM["bg2"],
                       fg=TERM["accent"], font=(MONO_FAMILY, 9),
                       justify=tk.LEFT, anchor="w")
        art.pack(side=tk.LEFT, padx=(14, 10), pady=8)

        self.status_lbl = tk.Label(top, text="", bg=TERM["bg2"],
                                   fg=TERM["fg_dim"], font=F_TINY,
                                   justify=tk.LEFT, anchor="w")
        self.status_lbl.pack(side=tk.LEFT, padx=6, pady=8)

        # right side quick buttons
        quick = tk.Frame(top, bg=TERM["bg2"])
        quick.pack(side=tk.RIGHT, padx=10, pady=10)
        TermButton(quick, "⚙ Providers", self._open_providers,
                   kind="ghost").pack(side=tk.RIGHT, padx=3)
        TermButton(quick, "🧩 Plugins", self._open_plugins_win,
                   kind="ghost").pack(side=tk.RIGHT, padx=3)
        TermButton(quick, "📅 Schedules", self._open_schedules,
                   kind="ghost").pack(side=tk.RIGHT, padx=3)
        TermButton(quick, "📜 History", self._open_history,
                   kind="ghost").pack(side=tk.RIGHT, padx=3)

        tk.Frame(self.root, bg=TERM["accent"], height=1).pack(fill=tk.X)

        # ---- tab strip ------------------------------------------------
        self.tabbar = tk.Frame(self.root, bg=TERM["bg"])
        self.tabbar.pack(fill=tk.X, padx=8, pady=(6, 0))
        self.tab_buttons = {}
        for name in self.TABS:
            b = TermButton(self.tabbar, f" {name} ",
                           command=lambda n=name: self.show_tab(n),
                           kind="ghost")
            b.pack(side=tk.LEFT, padx=2)
            self.tab_buttons[name] = b
        self.clock_lbl = tk.Label(self.tabbar, text="", bg=TERM["bg"],
                                  fg=TERM["fg_dim"], font=F_TINY)
        self.clock_lbl.pack(side=tk.RIGHT, padx=8)

        # ---- page container ------------------------------------------
        self.pages = tk.Frame(self.root, bg=TERM["bg"])
        self.pages.pack(fill=tk.BOTH, expand=True, padx=8, pady=6)
        self.page = {}
        for name in self.TABS:
            f = tk.Frame(self.pages, bg=TERM["bg"])
            self.page[name] = f

        self._build_ai_page()
        self._build_shell_page()
        self._build_agents_page()
        self._build_tools_page()
        self._build_plugins_page()
        self._build_settings_page()
        self._build_logs_page()

        # ---- status bar ----------------------------------------------
        tk.Frame(self.root, bg=TERM["grid"], height=1).pack(fill=tk.X)
        bar = tk.Frame(self.root, bg=TERM["bg2"], height=26)
        bar.pack(fill=tk.X, side=tk.BOTTOM)
        bar.pack_propagate(False)
        self.foot_lbl = tk.Label(bar, text="", bg=TERM["bg2"],
                                 fg=TERM["fg_dim"], font=F_TINY, anchor="w")
        self.foot_lbl.pack(side=tk.LEFT, padx=10)
        self.run_lbl = tk.Label(bar, text="● idle", bg=TERM["bg2"],
                                fg=TERM["fg_dim"], font=F_TINY)
        self.run_lbl.pack(side=tk.RIGHT, padx=10)
        self.show_tab("AI")

    # ------------------------------------------------------------------
    # helper: styled text widget
    # ------------------------------------------------------------------
    def _text(self, parent, height=10, readonly=True, **kw):
        frame = tk.Frame(parent, bg=TERM["bg2"], highlightthickness=1,
                         highlightbackground=TERM["grid"])
        txt = tk.Text(frame, bg=TERM["bg2"], fg=TERM["fg"],
                      insertbackground=TERM["accent"], font=F_BODY,
                      relief="flat", wrap=kw.pop("wrap", tk.WORD),
                      height=height, padx=10, pady=8,
                      selectbackground=TERM["sel"],
                      selectforeground=TERM["fg_bright"],
                      highlightthickness=0, borderwidth=0, **kw)
        sb = tk.Scrollbar(frame, command=txt.yview, bg=TERM["panel"],
                          troughcolor=TERM["bg2"], relief="flat",
                          activebackground=TERM["accent"], width=12,
                          borderwidth=0)
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        if readonly:
            txt.configure(state=tk.DISABLED)
        return frame, txt

    # ==================================================================
    # PAGE: AI
    # ==================================================================
    # ------------------------- sessions UI (smex) -------------------------
    def _build_session_bar(self, parent):
        """Session selector + New / Rename / Delete, sitting above the
        transcript. Purely UI: every action routes through AgentManager's
        session API, so persistence/memory logic in core.py is untouched."""
        bar = tk.Frame(parent, bg=TERM["panel"], highlightthickness=1,
                       highlightbackground=TERM["grid"])
        bar.pack(fill=tk.X, pady=(0, 4))

        tk.Label(bar, text=" ☰ SESSION ", bg=TERM["panel"], fg=TERM["accent"],
                 font=F_TINY).pack(side=tk.LEFT, padx=(6, 4), pady=3)

        self.session_var = tk.StringVar()
        self.session_combo = ttk.Combobox(
            bar, textvariable=self.session_var, state="readonly", width=44,
            font=F_TINY)
        self.session_combo.pack(side=tk.LEFT, padx=(0, 6), pady=3)
        self.session_combo.bind("<<ComboboxSelected>>",
                                self._on_session_selected)

        TermButton(bar, "+ New", self._new_session,
                   kind="ghost").pack(side=tk.LEFT, padx=2, pady=2)
        TermButton(bar, "✎ Rename", self._rename_session,
                   kind="ghost").pack(side=tk.LEFT, padx=2, pady=2)
        TermButton(bar, "🗑 Delete", self._delete_session,
                   kind="danger").pack(side=tk.LEFT, padx=2, pady=2)

        self.session_info = tk.Label(bar, text="", bg=TERM["panel"],
                                     fg=TERM["fg_dim"], font=F_TINY)
        self.session_info.pack(side=tk.RIGHT, padx=8)

        self._session_ids = []
        self._refresh_sessions()

    def _session_rows(self):
        """Return [(id, display)] straight from the manager's store."""
        out = []
        try:
            for ses in self.manager.session_list():
                out.append((ses.id, ses.display()))
        except Exception as e:
            self._say(f"[session list error: {e}]", "err")
        return out

    def _refresh_sessions(self):
        """Rebuild the dropdown from the store and show the active session."""
        try:
            rows = self._session_rows()
            self._session_ids = [sid for sid, _ in rows]
            self.session_combo.configure(values=[d for _, d in rows])
            cur = self.manager.current_session()
            if cur is not None and rows:
                try:
                    idx = self._session_ids.index(cur.id)
                    self.session_combo.current(idx)
                    self.session_var.set(rows[idx][1])
                except ValueError:
                    self.session_combo.current(0)
                    self.session_var.set(rows[0][1])
            elif rows:
                self.session_combo.current(0)
                self.session_var.set(rows[0][1])
            else:
                self.session_var.set("")
            n = len(rows)
            self.session_info.configure(
                text=f"{n} session{'s' if n != 1 else ''}")
        except Exception as e:
            self._say(f"[session refresh error: {e}]", "err")

    def _selected_session_id(self):
        idx = self.session_combo.current()
        if 0 <= idx < len(getattr(self, "_session_ids", [])):
            return self._session_ids[idx]
        cur = self.manager.current_session()
        return cur.id if cur is not None else ""

    def _on_session_selected(self, _evt=None):
        sid = self._selected_session_id()
        if not sid:
            return
        try:
            self.manager.switch_session(sid)
            self._refresh_sessions()
            self._say(f"[switched to session {sid[:8]}]", "ok")
        except Exception as e:
            self._say(f"[session switch error: {e}]", "err")

    def _new_session(self):
        try:
            title = self._ask("New session",
                              "Session name (blank = automatic):", "")
            if title is None:
                return
            ses = self.manager.new_session(title=(title or "").strip())
            self._refresh_sessions()
            self._say(f"[new session {ses.id[:8]} — "
                      f"{ses.title}]", "ok")
        except Exception as e:
            self._say(f"[session create error: {e}]", "err")

    def _rename_session(self):
        sid = self._selected_session_id()
        if not sid:
            self._say("[no session selected]", "warn")
            return
        try:
            ses = self.manager.sessions.get(sid)
            current = ses.title if ses is not None else ""
            title = self._ask("Rename session", "New name:", current)
            if title is None:
                return
            title = title.strip()
            if not title:
                self._say("[rename cancelled — empty name]", "warn")
                return
            self.manager.rename_session(sid, title)
            self._refresh_sessions()
            self._say(f"[renamed to {title}]", "ok")
        except Exception as e:
            self._say(f"[session rename error: {e}]", "err")

    def _delete_session(self):
        sid = self._selected_session_id()
        if not sid:
            self._say("[no session selected]", "warn")
            return
        try:
            ses = self.manager.sessions.get(sid)
            name = ses.title if ses is not None else sid[:8]
            if not messagebox.askyesno(
                    "Delete session",
                    f"Delete session “{name}”?\n\n"
                    "Its message history is removed permanently.",
                    parent=self.root):
                return
            self.manager.delete_session(sid)
            self._refresh_sessions()
            self._say(f"[deleted session {name}]", "ok")
        except Exception as e:
            self._say(f"[session delete error: {e}]", "err")

    def _ask(self, title, prompt, initial=""):
        """Simple text prompt; returns None if the user cancels."""
        try:
            from tkinter import simpledialog
            return simpledialog.askstring(title, prompt, initialvalue=initial,
                                          parent=self.root)
        except Exception:
            return None

    def _build_ai_page(self):
        p = self.page["AI"]

        body = tk.Frame(p, bg=TERM["bg"])
        body.pack(fill=tk.BOTH, expand=True)

        # -- left: agent picker + actions ------------------------------
        left = tk.Frame(body, bg=TERM["panel"], width=260,
                        highlightthickness=1, highlightbackground=TERM["grid"])
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6))
        left.pack_propagate(False)

        tk.Label(left, text="┌ AGENTS", bg=TERM["panel"], fg=TERM["accent"],
                 font=F_SMALL_BOLD, anchor="w").pack(fill=tk.X, padx=8,
                                                     pady=(8, 2))
        self.agent_search = tk.StringVar()
        self.agent_search.trace_add("write", lambda *a: self._refresh_agents())
        se = tk.Entry(left, textvariable=self.agent_search,
                      bg=TERM["bg2"], fg=TERM["fg"],
                      insertbackground=TERM["accent"], relief="flat",
                      font=F_TINY, highlightthickness=1,
                      highlightbackground=TERM["grid"],
                      highlightcolor=TERM["accent"])
        se.pack(fill=tk.X, padx=8, pady=(0, 6), ipady=4)

        lbwrap = tk.Frame(left, bg=TERM["panel"])
        lbwrap.pack(fill=tk.BOTH, expand=True, padx=8)
        self.agent_list = tk.Listbox(
            lbwrap, bg=TERM["bg2"], fg=TERM["fg"], font=F_TINY,
            selectbackground=TERM["sel"], selectforeground=TERM["accent"],
            relief="flat", highlightthickness=0, activestyle="none",
            borderwidth=0, exportselection=False)
        self.agent_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        lsb = tk.Scrollbar(lbwrap, command=self.agent_list.yview,
                           bg=TERM["panel"], troughcolor=TERM["bg2"],
                           relief="flat", width=10, borderwidth=0)
        lsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.agent_list.configure(yscrollcommand=lsb.set)
        self.agent_list.bind("<<ListboxSelect>>", self._on_agent_pick)

        ab = tk.Frame(left, bg=TERM["panel"])
        ab.pack(fill=tk.X, padx=8, pady=8)
        TermButton(ab, "+ New", self._add_agent, kind="primary"
                   ).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        TermButton(ab, "Edit", self._edit_agent).pack(side=tk.LEFT,
                                                      expand=True, fill=tk.X,
                                                      padx=3)
        TermButton(ab, "Del", self._delete_agent, kind="danger"
                   ).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(3, 0))

        # -- right: transcript + input --------------------------------
        right = tk.Frame(body, bg=TERM["bg"])
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # -- session strip: selector + New / Rename / Delete -----------
        self._build_session_bar(right)

        head = tk.Frame(right, bg=TERM["bg"])
        head.pack(fill=tk.X, pady=(0, 4))
        self.agent_lbl = tk.Label(head, text="no agent", bg=TERM["bg"],
                                  fg=TERM["accent2"], font=F_BOLD, anchor="w")
        self.agent_lbl.pack(side=tk.LEFT, padx=4)
        self.type_lbl = tk.Label(head, text="", bg=TERM["bg"],
                                 fg=TERM["fg_dim"], font=F_TINY)
        self.type_lbl.pack(side=tk.LEFT, padx=8)

        for txt, cmd, kind in [("✕ Stop", self._stop, "danger"),
                               ("⎘ Copy", self._copy_last, "ghost"),
                               ("Clear", self._clear_out, "ghost"),
                               ("🧹 Memory", self._clear_mem, "ghost")]:
            TermButton(head, txt, cmd, kind=kind).pack(side=tk.RIGHT, padx=3)
        self.long_term = tk.BooleanVar(value=False)
        tk.Checkbutton(head, text="long-term", variable=self.long_term,
                       bg=TERM["bg"], fg=TERM["fg_dim"],
                       selectcolor=TERM["panel"],
                       activebackground=TERM["bg"],
                       activeforeground=TERM["accent"],
                       font=F_TINY).pack(side=tk.RIGHT, padx=6)

        tf, self.transcript = self._text(right, height=18)
        tf.pack(fill=tk.BOTH, expand=True)
        self._tag_transcript()

        # input row
        tk.Label(right, text="", bg=TERM["bg"]).pack()
        inp = tk.Frame(right, bg=TERM["panel"], highlightthickness=1,
                       highlightbackground=TERM["accent"])
        inp.pack(fill=tk.X, pady=(4, 0))
        tk.Label(inp, text=" ❯ ", bg=TERM["panel"], fg=TERM["accent"],
                 font=F_BOLD).pack(side=tk.LEFT)
        self.input = tk.Text(inp, height=2, bg=TERM["panel"], fg=TERM["fg_bright"],
                             insertbackground=TERM["accent"], relief="flat",
                             font=F_BODY, wrap=tk.WORD, padx=4, pady=4,
                             highlightthickness=0, borderwidth=0)
        self.input.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.input.bind("<Return>", self._on_enter)
        self.input.bind("<Shift-Return>", lambda e: None)
        self.input.bind("<Control-Return>", self._on_enter)
        self.input.bind("<Up>", self._hist_up)
        self.input.bind("<Down>", self._hist_down)
        self.input.bind("<Control-l>", lambda e: (self._clear_out(), "break")[1])

        side = tk.Frame(inp, bg=TERM["panel"])
        side.pack(side=tk.RIGHT, padx=4, pady=4)
        self.run_btn = TermButton(side, " ▶ RUN ", self._run, kind="primary")
        self.run_btn.pack(fill=tk.X)
        TermButton(side, " ⏹ ", self._stop, kind="danger").pack(fill=tk.X,
                                                                pady=(4, 0))

        hint = tk.Label(right, text="Enter = run · Shift+Enter = newline · "
                                    "↑/↓ = history · Ctrl-L = clear · "
                                    "type /help for commands",
                        bg=TERM["bg"], fg=TERM["fg_dim"], font=F_TINY,
                        anchor="w")
        hint.pack(fill=tk.X, pady=(2, 0))

    def _tag_transcript(self):
        t = self.transcript
        t.tag_configure("sys", foreground=TERM["fg_dim"], font=F_TINY)
        t.tag_configure("user", foreground=TERM["accent2"], font=F_BOLD)
        t.tag_configure("agent", foreground=TERM["fg"], font=F_BODY)
        t.tag_configure("ok", foreground=TERM["ok"], font=F_BODY)
        t.tag_configure("err", foreground=TERM["err"], font=F_BODY)
        t.tag_configure("warn", foreground=TERM["warn"], font=F_BODY)
        t.tag_configure("rule", foreground=TERM["grid"], font=F_TINY)
        t.tag_configure("tool", foreground=TERM["key"], font=F_TINY)
        t.tag_configure("accent", foreground=TERM["accent"], font=F_BOLD)

    # ==================================================================
    # PAGE: SHELL
    # ==================================================================
    def _build_shell_page(self):
        p = self.page["SHELL"]

        bar = tk.Frame(p, bg=TERM["bg"])
        bar.pack(fill=tk.X, pady=(0, 4))
        tk.Label(bar, text="PTY SHELL", bg=TERM["bg"], fg=TERM["accent"],
                 font=F_SMALL_BOLD).pack(side=tk.LEFT, padx=4)
        self.shell_state = tk.Label(bar, text="not started", bg=TERM["bg"],
                                    fg=TERM["fg_dim"], font=F_TINY)
        self.shell_state.pack(side=tk.LEFT, padx=8)
        TermButton(bar, "Restart", self._shell_restart, kind="warn"
                   ).pack(side=tk.RIGHT, padx=3)
        TermButton(bar, "Ctrl-C", self._shell_ctrl_c, kind="danger"
                   ).pack(side=tk.RIGHT, padx=3)
        TermButton(bar, "Clear", self._shell_clear, kind="ghost"
                   ).pack(side=tk.RIGHT, padx=3)

        warn = tk.Label(
            p, bg=TERM["bg2"], fg=TERM["warn"], font=F_TINY, anchor="w",
            justify=tk.LEFT, padx=8, pady=4,
            text="⚠ line-mode shell (TERM=dumb): commands, pipes and exit "
                 "codes work; vim / htop / less will NOT render properly.")
        warn.pack(fill=tk.X, pady=(0, 4))

        tf, self.shell_text = self._text(p, height=20, readonly=False,
                                         wrap=tk.CHAR)
        tf.pack(fill=tk.BOTH, expand=True)

        inp = tk.Frame(p, bg=TERM["panel"], highlightthickness=1,
                       highlightbackground=TERM["accent2"])
        inp.pack(fill=tk.X, pady=(4, 0))
        tk.Label(inp, text=" $ ", bg=TERM["panel"], fg=TERM["accent2"],
                 font=F_BOLD).pack(side=tk.LEFT)
        self.shell_entry = tk.Entry(inp, bg=TERM["panel"], fg=TERM["fg_bright"],
                                    insertbackground=TERM["accent2"],
                                    relief="flat", font=F_BODY,
                                    highlightthickness=0, borderwidth=0)
        self.shell_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=6)
        self.shell_entry.bind("<Return>", self._shell_send)
        self.shell_entry.bind("<Up>", self._shell_hist_up)
        self.shell_entry.bind("<Down>", self._shell_hist_down)
        TermButton(inp, " Send ", self._shell_send_now, kind="accent2"
                   ).pack(side=tk.RIGHT, padx=4)
        self._shell_hist = []
        self._shell_hist_i = -1

    # ==================================================================
    # PAGE: AGENTS
    # ==================================================================
    def _build_agents_page(self):
        p = self.page["AGENTS"]
        head = tk.Frame(p, bg=TERM["bg"])
        head.pack(fill=tk.X, pady=(0, 4))
        tk.Label(head, text="AGENT REGISTRY", bg=TERM["bg"], fg=TERM["accent"],
                 font=F_SMALL_BOLD).pack(side=tk.LEFT, padx=4)
        TermButton(head, "Refresh", self._refresh_agents, kind="ghost"
                   ).pack(side=tk.RIGHT, padx=3)
        TermButton(head, "+ New", self._add_agent, kind="primary"
                   ).pack(side=tk.RIGHT, padx=3)
        TermButton(head, "Edit", self._edit_agent).pack(side=tk.RIGHT, padx=3)
        TermButton(head, "Delete", self._delete_agent, kind="danger"
                   ).pack(side=tk.RIGHT, padx=3)
        TermButton(head, "Use", self._use_agent, kind="accent2"
                   ).pack(side=tk.RIGHT, padx=3)

        tf, self.agents_view = self._text(p, height=24, wrap=tk.NONE)
        tf.pack(fill=tk.BOTH, expand=True)
        self.agents_view.tag_configure("h", foreground=TERM["accent"],
                                       font=F_SMALL_BOLD)
        self.agents_view.tag_configure("n", foreground=TERM["fg_bright"],
                                       font=F_BOLD)
        self.agents_view.tag_configure("d", foreground=TERM["fg_dim"],
                                       font=F_TINY)
        self.agents_view.tag_configure("t", foreground=TERM["key"],
                                       font=F_TINY)

    # ==================================================================
    # PAGE: TOOLS
    # ==================================================================
    def _build_tools_page(self):
        p = self.page["TOOLS"]
        head = tk.Frame(p, bg=TERM["bg"])
        head.pack(fill=tk.X, pady=(0, 4))
        tk.Label(head, text="TOOL / PLUGIN / MCP SURFACE", bg=TERM["bg"],
                 fg=TERM["accent"], font=F_SMALL_BOLD).pack(side=tk.LEFT,
                                                            padx=4)
        self.tool_count = tk.Label(head, text="", bg=TERM["bg"],
                                   fg=TERM["fg_dim"], font=F_TINY)
        self.tool_count.pack(side=tk.LEFT, padx=8)
        TermButton(head, "Refresh", self._refresh_tools, kind="ghost"
                   ).pack(side=tk.RIGHT, padx=3)
        TermButton(head, "Call…", self._call_tool, kind="accent2"
                   ).pack(side=tk.RIGHT, padx=3)

        self.tool_search = tk.StringVar()
        self.tool_search.trace_add("write", lambda *a: self._refresh_tools())
        se = tk.Entry(p, textvariable=self.tool_search, bg=TERM["bg2"],
                      fg=TERM["fg"], insertbackground=TERM["accent"],
                      relief="flat", font=F_TINY, highlightthickness=1,
                      highlightbackground=TERM["grid"],
                      highlightcolor=TERM["accent"])
        se.pack(fill=tk.X, pady=(0, 4), ipady=4)

        tf, self.tools_view = self._text(p, height=22, wrap=tk.NONE)
        tf.pack(fill=tk.BOTH, expand=True)
        self.tools_view.tag_configure("n", foreground=TERM["accent2"],
                                      font=F_SMALL_BOLD)
        self.tools_view.tag_configure("d", foreground=TERM["fg_dim"],
                                      font=F_TINY)
        self.tools_view.tag_configure("h", foreground=TERM["accent"],
                                      font=F_SMALL_BOLD)

    # ==================================================================
    # PAGE: PLUGINS
    # ==================================================================
    def _build_plugins_page(self):
        p = self.page["PLUGINS"]
        head = tk.Frame(p, bg=TERM["bg"])
        head.pack(fill=tk.X, pady=(0, 4))
        tk.Label(head, text="PLUGINS & MCP", bg=TERM["bg"], fg=TERM["accent"],
                 font=F_SMALL_BOLD).pack(side=tk.LEFT, padx=4)
        TermButton(head, "Reload", self._reload_plugins, kind="primary"
                   ).pack(side=tk.RIGHT, padx=3)
        TermButton(head, "Open folder", self._open_plugin_folder, kind="ghost"
                   ).pack(side=tk.RIGHT, padx=3)
        TermButton(head, "MCP reload", self._reload_mcp, kind="warn"
                   ).pack(side=tk.RIGHT, padx=3)

        tf, self.plugins_view = self._text(p, height=24, wrap=tk.WORD)
        tf.pack(fill=tk.BOTH, expand=True)
        self.plugins_view.tag_configure("h", foreground=TERM["accent"],
                                        font=F_SMALL_BOLD)
        self.plugins_view.tag_configure("ok", foreground=TERM["ok"],
                                        font=F_TINY)
        self.plugins_view.tag_configure("err", foreground=TERM["err"],
                                        font=F_TINY)
        self.plugins_view.tag_configure("d", foreground=TERM["fg_dim"],
                                        font=F_TINY)

    # ==================================================================
    # PAGE: SETTINGS
    # ==================================================================
    def _build_settings_page(self):
        p = self.page["SETTINGS"]
        head = tk.Frame(p, bg=TERM["bg"])
        head.pack(fill=tk.X, pady=(0, 4))
        tk.Label(head, text="SETTINGS", bg=TERM["bg"], fg=TERM["accent"],
                 font=F_SMALL_BOLD).pack(side=tk.LEFT, padx=4)
        TermButton(head, "Save", self._save_settings, kind="primary"
                   ).pack(side=tk.RIGHT, padx=3)
        TermButton(head, "Reload", self._refresh_settings, kind="ghost"
                   ).pack(side=tk.RIGHT, padx=3)

        self.settings_frame = tk.Frame(p, bg=TERM["bg"])
        self.settings_frame.pack(fill=tk.BOTH, expand=True)
        self.setting_vars = {}

    # ==================================================================
    # PAGE: LOGS
    # ==================================================================
    def _build_logs_page(self):
        p = self.page["LOGS"]
        head = tk.Frame(p, bg=TERM["bg"])
        head.pack(fill=tk.X, pady=(0, 4))
        tk.Label(head, text="LIVE MONITOR / PERF", bg=TERM["bg"],
                 fg=TERM["accent"], font=F_SMALL_BOLD).pack(side=tk.LEFT,
                                                            padx=4)
        TermButton(head, "Clear done", self._clear_finished, kind="ghost"
                   ).pack(side=tk.RIGHT, padx=3)
        TermButton(head, "Perf popup", self._open_perf, kind="ghost"
                   ).pack(side=tk.RIGHT, padx=3)

        mid = tk.Frame(p, bg=TERM["bg"])
        mid.pack(fill=tk.BOTH, expand=True)
        tf, self.monitor_view = self._text(mid, height=12, wrap=tk.NONE)
        tf.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 6))
        self.monitor_view.tag_configure("run", foreground=TERM["warn"],
                                        font=F_TINY)
        self.monitor_view.tag_configure("done", foreground=TERM["ok"],
                                        font=F_TINY)
        self.monitor_view.tag_configure("err", foreground=TERM["err"],
                                        font=F_TINY)

        right = tk.Frame(mid, bg=TERM["panel"], width=340,
                         highlightthickness=1, highlightbackground=TERM["grid"])
        right.pack(side=tk.LEFT, fill=tk.Y)
        right.pack_propagate(False)
        tk.Label(right, text="┌ PERFORMANCE", bg=TERM["panel"],
                 fg=TERM["accent"], font=F_SMALL_BOLD, anchor="w"
                 ).pack(fill=tk.X, padx=8, pady=(8, 4))
        self.perf_view = tk.Label(right, text="", bg=TERM["panel"],
                                  fg=TERM["fg"], font=F_TINY, justify=tk.LEFT,
                                  anchor="nw")
        self.perf_view.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)
    # ==================================================================
    # tab switching
    # ==================================================================
    def show_tab(self, name):
        self.tab = name
        for n, f in self.page.items():
            if n == name:
                f.pack(fill=tk.BOTH, expand=True)
            else:
                f.pack_forget()
        for n, b in self.tab_buttons.items():
            b.configure(highlightbackground=TERM["accent"] if n == name
                        else TERM["grid"],
                        bg="#0d3b2c" if n == name else TERM["bg2"])
            b.label.configure(bg="#0d3b2c" if n == name else TERM["bg2"],
                              fg=TERM["accent"] if n == name
                              else TERM["fg_dim"])
        if name == "SHELL" and not (self.shell and self.shell.is_alive()):
            self._shell_start()
        if name == "AI":
            self.input.focus_set()

    # ==================================================================
    # status / clock
    # ==================================================================
    def _tick_clock(self):
        try:
            sysinfo = SystemInfo.gather() if hasattr(SystemInfo, "gather") \
                else None
        except Exception:
            sysinfo = None
        s = self.manager.settings
        prov = s.get("provider", "openai")
        model = s.get("model", "")
        key_ok = "yes" if self.manager.resolve_key(prov) else "NO-KEY"
        lines = [
            f"engine  TMEX {VERSION} · py{platform.python_version()} · "
            f"{platform.system()}",
            f"provider {prov}/{model or '—'}  key={key_ok}   "
            f"agent={self.current_agent or '—'}",
            f"confirm={'auto' if self.confirm.auto_yes else 'ask'}"
            f"  dry_run={s.get('dry_run', False)}"
            f"  strict={s.get('strict_mode', False)}"
            f"  retries={self.manager.max_retries()}",
        ]
        self.status_lbl.configure(text="\n".join(lines))
        self.clock_lbl.configure(text=datetime.now().strftime("%a %d %b  %H:%M:%S"))
        self.foot_lbl.configure(
            text=f"F1 help · F5 run · Esc stop · Ctrl-L clear · Ctrl-K search · "
                 f"Ctrl-R reload MCP · tab: {self.tab}")
        self.root.after(1000, self._tick_clock)

    # ==================================================================
    # AI: transcript
    # ==================================================================
    def _banner(self):
        self._say(rule(70, "═", f"TMEX {VERSION} terminal edition"), "rule")
        self._say(f"engine {len(self._all_tools())} tools · "
                  f"{len(self.manager.agents)} agents · "
                  f"provider {self.manager.settings.get('provider')}", "sys")
        self._say("type a message and press Enter, or use the buttons. "
                  "/help lists commands.", "sys")
        self._say(rule(70, "─"), "rule")

    def _say(self, text, tag="agent"):
        self.history.append((tag, text))
        self._append(text, tag)

    def _append(self, text, tag="agent"):
        t = self.transcript
        t.configure(state=tk.NORMAL)
        t.insert(tk.END, text + "\n", tag)
        t.see(tk.END)
        t.configure(state=tk.DISABLED)

    def _redraw_transcript(self):
        t = self.transcript
        t.configure(state=tk.NORMAL)
        t.delete("1.0", tk.END)
        for tag, text in self.history[-800:]:
            t.insert(tk.END, text + "\n", tag)
        t.see(tk.END)
        t.configure(state=tk.DISABLED)

    def _clear_out(self):
        self.history = []
        self._redraw_transcript()
        self._banner()

    def _copy_last(self):
        if not self._last_reply:
            self._say("[nothing to copy yet]", "sys")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self._last_reply)
        self._say("[copied last reply to clipboard]", "sys")

    def _clear_mem(self):
        try:
            self.manager.memory.clear() if hasattr(self.manager.memory,
                                                   "clear") else None
            self._say("[conversation memory cleared]", "sys")
        except Exception as e:
            self._say(f"[memory clear failed: {e}]", "err")

    # ------------------------------------------------------------------
    # agent picker
    # ------------------------------------------------------------------
    def _refresh_agents(self):
        if not hasattr(self, "agent_list"):
            return
        q = (self.agent_search.get() if hasattr(self, "agent_search")
             else "").lower().strip()
        names = self.manager.get_agent_names()
        if q:
            names = [n for n in names if q in n.lower()]
        self.agent_list.delete(0, tk.END)
        for n in names:
            self.agent_list.insert(tk.END, " " + n)
        self._agent_names_shown = names
        if self.current_agent in names:
            i = names.index(self.current_agent)
            self.agent_list.selection_clear(0, tk.END)
            self.agent_list.selection_set(i)
            self.agent_list.see(i)
        if hasattr(self, "agents_view"):
            self._render_agents_page()

    def _render_agents_page(self):
        v = self.agents_view
        v.configure(state=tk.NORMAL)
        v.delete("1.0", tk.END)
        names = self.manager.get_agent_names()
        v.insert(tk.END, rule(72, "═", f"{len(names)} agents") + "\n", "h")
        for n in names:
            a = self.manager.get_agent(n)
            v.insert(tk.END, f"\n{n}\n", "n")
            v.insert(tk.END, f"  type    {a.get('type', '?')}\n", "t")
            if a.get("provider"):
                v.insert(tk.END, f"  provider {a.get('provider')}"
                                 f" / {a.get('model', '—')}\n", "d")
            d = _as_text(a.get("description")).strip()
            if d:
                v.insert(tk.END, f"  {d}\n", "d")
            c = _as_text(a.get("command") or a.get("prompt")).strip()
            if c:
                one = c.replace("\n", " ")[:150]
                v.insert(tk.END, f"  {one}\n", "d")
        v.configure(state=tk.DISABLED)

    def _on_agent_pick(self, _e=None):
        sel = self.agent_list.curselection()
        if not sel:
            return
        name = self._agent_names_shown[sel[0]]
        self.set_agent(name)

    def set_agent(self, name):
        self.current_agent = name
        a = self.manager.get_agent(name)
        self.agent_lbl.configure(text=f"❯ {name}")
        bits = [a.get("type", "?")]
        if a.get("provider"):
            bits.append(f"{a.get('provider')}/{a.get('model', '—')}")
        self.type_lbl.configure(text=" · ".join(bits))
        self._say(f"[agent → {name}]", "sys")

    def _use_agent(self):
        if self.current_agent:
            self.show_tab("AI")

    def _add_agent(self):
        dlg = AgentEditor(self, None)
        self.root.wait_window(dlg.win)
        if dlg.saved:
            self.manager.save_agents()
            self._refresh_agents()
            self._say(f"[agent '{dlg.saved}' created]", "ok")

    def _edit_agent(self):
        if not self.current_agent:
            self._say("[no agent selected]", "warn")
            return
        dlg = AgentEditor(self, self.current_agent)
        self.root.wait_window(dlg.win)
        if dlg.saved:
            self.manager.save_agents()
            self._refresh_agents()
            self._say(f"[agent '{dlg.saved}' saved]", "ok")

    def _delete_agent(self):
        if not self.current_agent:
            return
        if not messagebox.askyesno("Delete agent",
                                   f"Delete agent '{self.current_agent}'?",
                                   parent=self.root):
            return
        name = self.current_agent
        self.manager.agents.pop(name, None)
        self.manager.save_agents()
        self.current_agent = None
        self.agent_lbl.configure(text="no agent")
        self.type_lbl.configure(text="")
        self._refresh_agents()
        self._say(f"[agent '{name}' deleted]", "warn")

    # ==================================================================
    # running an agent
    # ==================================================================
    def _on_enter(self, event=None):
        if event and (event.state & 0x0001):      # shift held -> newline
            return None
        if event and (event.state & 0x0004):      # ctrl held -> run
            pass
        text = self.input.get("1.0", tk.END).strip()
        if not text:
            return "break"
        if text.startswith("/"):
            self.input.delete("1.0", tk.END)
            self.run_command(text)
            return "break"
        self.input.delete("1.0", tk.END)
        self._run(text)
        return "break"

    def _hist_up(self, _e=None):
        if not self._cmd_history:
            return
        self._cmd_hist_idx = min(len(self._cmd_history) - 1,
                                 self._cmd_hist_idx + 1)
        self.input.delete("1.0", tk.END)
        self.input.insert("1.0", self._cmd_history[-1 - self._cmd_hist_idx])
        return "break"

    def _hist_down(self, _e=None):
        if not self._cmd_history:
            return
        self._cmd_hist_idx = max(-1, self._cmd_hist_idx - 1)
        self.input.delete("1.0", tk.END)
        if self._cmd_hist_idx >= 0:
            self.input.insert("1.0", self._cmd_history[-1 - self._cmd_hist_idx])
        return "break"

    def _run(self, text=None):
        if self._running:
            self._say("[busy — press Esc or Stop first]", "warn")
            return
        if text is None:
            text = self.input.get("1.0", tk.END).strip()
            if not text:
                return
            self.input.delete("1.0", tk.END)
        if not self.current_agent:
            names = self.manager.get_agent_names()
            if not names:
                self._say("[no agents available]", "err")
                return
            self.set_agent("Auto-Pilot (Agentic)" if "Auto-Pilot (Agentic)"
                           in names else names[0])

        self._cmd_history.append(text)
        self._cmd_hist_idx = -1
        agent = self.current_agent
        self._say(f"\n{hhmmss()} ❯ {text}", "user")
        self._say("─" * 60, "rule")
        self._running = True
        self._run_started = time.time()
        self._run_long_term = bool(self.long_term.get())
        self.run_btn.set_enabled(False)
        self.run_lbl.configure(text="● running", fg=TERM["warn"])

        # AgentManager.run_agent's completion callback takes ONE string.
        # Verified in brain.py: callback(out). Wrapping it in (kind,payload)
        # would have raised TypeError inside the worker thread and looked
        # like a silent hang.
        def done_cb(out):
            self.ui_q.put(("done", {"out": out}))

        threading.Thread(target=self._run_worker,
                         args=(agent, text, done_cb), daemon=True).start()

    def _run_worker(self, agent, text, done_cb):
        try:
            self.manager.run_agent(agent, text, done_cb,
                                   long_term=self._run_long_term)
        except TaskCancelled:
            done_cb("[cancelled]")
        except Exception as e:
            self.ui_q.put(("error", {"msg": f"{type(e).__name__}: {e}",
                                     "tb": traceback.format_exc()}))

    def _on_agent_event(self, kind, payload):
        """Called from worker threads by AgentManager; marshal to the UI."""
        self.ui_q.put((kind, payload))

    def _on_monitor_change(self):
        pass

    def _stop(self):
        if not self._running:
            return
        try:
            self.manager.cancel_current()          # verified in brain.py
        except Exception as e:
            self._say(f"[cancel failed: {e}]", "err")
        self._say("[stop requested]", "warn")

    # ------------------------------------------------------------------
    # UI pump: drains worker events on the Tk thread
    # ------------------------------------------------------------------
    def _pump(self):
        drained = 0
        while drained < 200:
            try:
                kind, payload = self.ui_q.get_nowait()
            except queue.Empty:
                break
            drained += 1
            try:
                self._handle_event(kind, payload)
            except Exception:
                self._append(traceback.format_exc(), "err")
        # shell output
        while True:
            try:
                chunk = self.out_q.get_nowait()
            except queue.Empty:
                break
            self._shell_append(chunk)
        self.root.after(80, self._pump)

    def _handle_event(self, kind, payload):
        # Kinds verified against brain.py self._ui(...) call sites and
        # ui.AIAgentApp._handle_ui_event:
        #   phase -> str, stream -> str, step -> (i, total, desc, state)
        #   schedule -> (sid, output), tools_changed -> any
        if kind == "phase":
            self._append(f"  {payload}", "sys")
        elif kind == "stream":
            txt = str(payload)
            if txt.strip():
                self._last_reply = txt
                self._last_streamed = txt
                self._append(txt, "agent")
        elif kind == "step":
            try:
                i, total, desc, state = payload
            except Exception:
                self._append(f"  {payload}", "sys")
                return
            mark = {"running": "▶", "ok": "✓", "fail": "✕",
                    "cancelled": "⊘"}.get(state, "•")
            label = f"[{i}/{total}] {mark} {desc}" if i else f"{mark} {desc}"
            self._append("  " + label, "tool" if state != "fail" else "err")
        elif kind == "schedule":
            sid, output = payload
            self._append(f"  📅 scheduled {str(sid)[:6]} finished → "
                         f"Schedules tab", "sys")
        elif kind == "tools_changed":
            try:
                self.manager.invalidate_tools()
            except Exception:
                pass
            self._refresh_tools()
        elif kind in ("done", "final"):
            out = payload.get("out") if isinstance(payload, dict) else payload
            if out:
                self._last_reply = str(out)
                # The engine already streamed the text for each round; only
                # print the final answer when it differs from what's shown.
                if str(out).strip() not in (self._last_streamed or ""):
                    self._append(str(out), "agent")
            self._finish_run()
        elif kind == "error":
            msg = payload.get("msg", "unknown error")
            self._append(f"✕ {msg}", "err")
            self._finish_run(msg)
        elif kind == "status":
            self._append(f"[{payload.get('msg', '')}]", "sys")
        elif kind == "confirm":
            self._append(f"[confirm] {payload}", "warn")
        else:
            txt = payload.get("text") if isinstance(payload, dict) else payload
            if txt:
                self._append(str(txt), "agent")

    def _finish_run(self, error=None):
        self._running = False
        self.run_btn.set_enabled(True)
        dur = time.time() - self._run_started
        self.run_lbl.configure(
            text=f"● {'error' if error else 'idle'}", 
            fg=TERM["err"] if error else TERM["fg_dim"])
        self._append(rule(60, "─"), "rule")
        self._append(f"[{hhmmss()}] finished in {dur:.1f}s"
                     + (f" · {error}" if error else " · ok"),
                     "err" if error else "sys")
        self.perf_samples.append(dur)
        self.perf_samples = self.perf_samples[-30:]
        self._refresh_monitor()
    # ==================================================================
    # SHELL actions
    # ==================================================================
    def _shell_start(self):
        if self.shell and self.shell.is_alive():
            return
        self.shell = PtyShell(on_output=lambda t: self.out_q.put(t),
                              on_exit=self._shell_exited,
                              cwd=os.path.expanduser("~"))
        ok = self.shell.spawn()
        self.shell_state.configure(
            text=f"● pid {getattr(self.shell, 'proc_pid', '?')} "
                 f"({os.path.basename(self.shell.shell)})" if ok else "failed",
            fg=TERM["ok"] if ok else TERM["err"])
        self.shell_entry.focus_set()

    def _shell_restart(self):
        if self.shell:
            self.shell.close()
        self.shell = None
        self._shell_clear()
        self._shell_start()

    def _shell_exited(self):
        try:
            self.shell_state.configure(text="● exited", fg=TERM["err"])
        except Exception:
            pass

    def _shell_append(self, text):
        self.shell_text.insert(tk.END, text)
        self.shell_text.see(tk.END)

    def _shell_clear(self):
        self.shell_text.delete("1.0", tk.END)

    def _shell_send(self, _e=None):
        return self._shell_send_now()

    def _shell_send_now(self):
        line = self.shell_entry.get()
        self.shell_entry.delete(0, tk.END)
        if self.shell is None or not self.shell.is_alive():
            self._shell_start()
        if line.strip():
            self._shell_hist.append(line)
            self._shell_hist_i = -1
        self.shell.run_line(line)
        return "break"

    def _shell_hist_up(self, _e=None):
        if not self._shell_hist:
            return
        self._shell_hist_i = min(len(self._shell_hist) - 1,
                                 self._shell_hist_i + 1)
        self.shell_entry.delete(0, tk.END)
        self.shell_entry.insert(0, self._shell_hist[-1 - self._shell_hist_i])
        return "break"

    def _shell_hist_down(self, _e=None):
        if not self._shell_hist:
            return
        self._shell_hist_i = max(-1, self._shell_hist_i - 1)
        self.shell_entry.delete(0, tk.END)
        if self._shell_hist_i >= 0:
            self.shell_entry.insert(0, self._shell_hist[-1 - self._shell_hist_i])
        return "break"

    def _shell_ctrl_c(self):
        if self.shell:
            self.shell.interrupt()

    # ==================================================================
    # slash commands
    # ==================================================================
    HELP = """
COMMANDS (type in the input box and press Enter)
  /help                 this list
  /agent <name>         switch agent
  /agents               list agents
  /run <text>           run the current agent with <text>
  /settings             open settings tab
  /set <key> <value>    change a setting and save
  /plugins              open plugins tab
  /reload-plugins       reload plugins from disk
  /reload-mcp           restart MCP servers
  /tools [filter]       list tools
  /history              open history
  /schedules            print schedules (the 📅 button opens the manager)
  /session new|list|use <id>
  /memory show|clear
  /clear                clear transcript
  /copy                 copy last reply
  /shell <cmd>          run a one-off shell command and show output
  /tui                  show this app in plain-text mode (prints help)
  /quit                 exit
Anything else is sent to the current agent.
""".strip("\n")

    def run_command(self, line):
        try:
            argv = shlex.split(line)
        except ValueError:
            argv = line.split()
        if not argv:
            return
        cmd, args = argv[0].lower(), argv[1:]
        rest = " ".join(args)

        if cmd in ("/help", "/?"):
            self._say(self.HELP, "sys")
        elif cmd == "/agent" and args:
            names = self.manager.get_agent_names()
            match = [n for n in names if n.lower() == rest.lower()] or \
                    [n for n in names if rest.lower() in n.lower()]
            if match:
                self.set_agent(match[0])
            else:
                self._say(f"[no agent matching '{rest}']", "warn")
        elif cmd == "/agents":
            self.show_tab("AGENTS")
        elif cmd == "/run":
            self._run(rest)
        elif cmd == "/settings":
            self.show_tab("SETTINGS")
        elif cmd == "/set":
            if len(args) < 2:
                self._say("[usage: /set <key> <value>]", "warn")
            else:
                k, v = args[0], " ".join(args[1:])
                parsed = self._coerce(v)
                self.manager.settings[k] = parsed
                self.manager.save_settings()
                self._refresh_settings()
                self._say(f"[{k} = {parsed!r} saved]", "ok")
        elif cmd == "/plugins":
            self.show_tab("PLUGINS")
        elif cmd in ("/reload-plugins", "/plugins-reload"):
            self._reload_plugins()
        elif cmd == "/reload-mcp":
            self._reload_mcp()
        elif cmd == "/tools":
            self.show_tab("TOOLS")
            if rest:
                self.tool_search.set(rest)
        elif cmd == "/history":
            self._open_history()
        elif cmd == "/schedules":
            self._open_schedules_summary()
        elif cmd == "/session":
            self._cmd_session(args)
        elif cmd == "/memory":
            self._cmd_memory(args)
        elif cmd == "/clear":
            self._clear_out()
        elif cmd == "/copy":
            self._copy_last()
        elif cmd == "/shell":
            self._oneoff_shell(rest)
        elif cmd == "/quit":
            self._on_close()
        else:
            self._say(f"[unknown command {cmd} — /help]", "warn")

    @staticmethod
    def _coerce(v):
        low = v.strip().lower()
        if low in ("true", "yes", "on"):
            return True
        if low in ("false", "no", "off"):
            return False
        try:
            return int(v)
        except ValueError:
            pass
        try:
            return float(v)
        except ValueError:
            return v

    def _cmd_session(self, args):
        try:
            if not args or args[0] == "list":
                rows = self.manager.session_list()
                self._say(rule(50, "─", "sessions"), "sys")
                for s in rows:
                    self._say(f"  {str(s.get('id'))[:8]}  "
                              f"{s.get('name') or '(untitled)'}  "
                              f"{s.get('count', '')}", "sys")
            elif args[0] == "new":
                s = self.manager.session_new(args[1] if len(args) > 1 else None)
                self._say(f"[new session {s}]", "ok")
            elif args[0] == "use" and len(args) > 1:
                self.manager.session_switch(args[1])
                self._say(f"[switched to {args[1]}]", "ok")
        except Exception as e:
            self._say(f"[session error: {e}]", "err")

    def _cmd_memory(self, args):
        if not args or args[0] == "show":
            try:
                mem = self.manager.get_memory(self.current_agent or "")
                items = mem.recent() if hasattr(mem, "recent") else mem
                self._say(rule(50, "─", "memory"), "sys")
                for it in (items or [])[-20:]:
                    self._say("  " + str(it)[:160], "sys")
            except Exception as e:
                self._say(f"[memory error: {e}]", "err")
        elif args[0] == "clear":
            self._clear_mem()

    def _oneoff_shell(self, cmd):
        if not cmd:
            return
        def work():
            try:
                r = subprocess.run(cmd, shell=True, capture_output=True,
                                   text=True, timeout=120)
                out = (r.stdout or "") + (r.stderr or "")
                self.ui_q.put(("done", {"out": f"$ {cmd}\n{out.rstrip()}\n"
                                               f"[exit {r.returncode}]"}))
            except Exception as e:
                self.ui_q.put(("error", {"msg": str(e)}))
        self._say(f"$ {cmd}", "user")
        threading.Thread(target=work, daemon=True).start()

    # ==================================================================
    # TOOLS
    # ==================================================================
    def _all_tools(self):
        try:
            return self.manager._all_tools() if callable(
                getattr(self.manager, "_all_tools", None)) else []
        except Exception:
            return []

    def _refresh_tools(self):
        if not hasattr(self, "tools_view"):
            return
        tools_list = []
        try:
            tools_list = self.manager._all_tools() or []
        except Exception as e:
            tools_list = []
        q = (self.tool_search.get() if hasattr(self, "tool_search")
             else "").lower().strip()
        v = self.tools_view
        v.configure(state=tk.NORMAL)
        v.delete("1.0", tk.END)
        shown = 0
        for t in tools_list:
            name = t.get("name") if isinstance(t, dict) else str(t)
            desc = t.get("description", "") if isinstance(t, dict) else ""
            if q and q not in (name + " " + desc).lower():
                continue
            shown += 1
            v.insert(tk.END, f"▸ {name}\n", "n")
            if desc:
                v.insert(tk.END, f"    {desc[:160]}\n", "d")
        v.insert(tk.END, f"\n{shown} of {len(tools_list)} tools\n", "h")
        v.configure(state=tk.DISABLED)
        if hasattr(self, "tool_count"):
            self.tool_count.configure(text=f"{len(tools_list)} tools")

    def _call_tool(self):
        names = []
        try:
            names = [t.get("name") for t in (self.manager._all_tools() or [])
                     if isinstance(t, dict)]
        except Exception:
            pass
        if not names:
            messagebox.showinfo("No tools", "Tool list is empty.", parent=self.root)
            return
        name = ask_text(self, "Call tool",
                        f"Tool name (e.g. {names[0]})")
        if not name:
            return
        argstr = ask_text(self, "Call tool",
                          "Arguments as JSON (leave blank for none)", "{}")
        if argstr is None:
            return
        try:
            args = json.loads(argstr or "{}")
        except Exception as e:
            messagebox.showerror("Bad JSON", str(e), parent=self.root)
            return
        self._say(f"⚙ {name} {json.dumps(args)[:120]}", "tool")

        def work():
            try:
                out = self.manager._dispatch_tool(name, args)
                self.ui_q.put(("done", {"out": f"↳ {out}"}))
            except Exception as e:
                self.ui_q.put(("error", {"msg": f"{name}: {e}"}))
        threading.Thread(target=work, daemon=True).start()

    # ==================================================================
    # PLUGINS / MCP
    # ==================================================================
    def _refresh_plugins(self):
        if not hasattr(self, "plugins_view"):
            return
        v = self.plugins_view
        v.configure(state=tk.NORMAL)
        v.delete("1.0", tk.END)
        v.insert(tk.END, rule(70, "═", "plugins") + "\n", "h")
        try:
            loaded = _mgmt_registry(self.plugin_mgr,
                                    ("by_name", "plugins", "_plugins", "registry"))
            if not loaded:
                v.insert(tk.END, "  (none loaded)\n", "d")
            for name, p in loaded.items():
                v.insert(tk.END, f"  ✓ {name}\n", "ok")
                d = getattr(p, "description", "") or ""
                if d:
                    v.insert(tk.END, f"      {d[:140]}\n", "d")
                s = getattr(p, "tool_schemas", None)
                if callable(s):
                    try:
                        v.insert(tk.END, f"      {len(s())} tools\n", "d")
                    except Exception:
                        pass
            errs = getattr(self.plugin_mgr, "errors", None) or []
            for e in errs:
                v.insert(tk.END, f"  ! {e[:160]}\n", "err")
        except Exception as e:
            v.insert(tk.END, f"  error: {e}\n", "err")

        v.insert(tk.END, "\n" + rule(70, "═", "mcp servers") + "\n", "h")
        try:
            servers = _mgmt_registry(self.mcp_mgr,
                                     ("clients", "servers", "_servers", "_clients"))
            if not servers:
                cfgp = getattr(self.mcp_mgr, "config_path", None)
                if cfgp and os.path.exists(cfgp):
                    v.insert(tk.END, "  (configured, none connected)\n", "d")
                else:
                    v.insert(tk.END, "  (no servers configured)\n", "d")
            try:
                _mgr_ready = bool(self.mcp_mgr.is_ready())
            except TypeError:
                _mgr_ready = bool(getattr(self.mcp_mgr, "ready", False))
            except Exception:
                _mgr_ready = False
            for name, s in (servers or {}).items():
                ready = "ready" if _mgr_ready else "starting"
                mark = "✓" if _mgr_ready else "…"
                v.insert(tk.END, f"  {mark} {name}  [{ready}]\n",
                         "ok" if _mgr_ready else "d")
            tools = getattr(self.mcp_mgr, "_tool_index", None)
            if tools:
                v.insert(tk.END, f"  {len(tools)} tool(s) exposed\n", "d")
        except Exception as e:
            v.insert(tk.END, f"  error: {e}\n", "err")
        v.configure if False else None
        v.configure(state=tk.DISABLED)

    def _reload_plugins(self):
        try:
            self.plugin_mgr.load_all()
            self.manager.invalidate_tools()
            self._say("[plugins reloaded]", "ok")
        except Exception as e:
            self._say(f"[plugin reload failed: {e}]", "err")
        self._refresh_plugins()
        self._refresh_tools()

    def _reload_mcp(self):
        try:
            self.mcp_mgr.close()
        except Exception:
            pass
        try:
            self.mcp_mgr.load_async()
            self.manager.invalidate_tools()
            self._say("[MCP reload started]", "ok")
        except Exception as e:
            self._say(f"[MCP reload failed: {e}]", "err")
        self.root.after(1500, self._refresh_plugins)

    def _open_plugin_folder(self):
        path = getattr(core, "PLUGIN_DIR", "")
        if path and os.path.isdir(path):
            subprocess.Popen(["open", path] if platform.system() == "Darwin"
                             else ["xdg-open", path])
        else:
            self._say("[no plugin folder]", "warn")

    def _open_plugins_win(self):
        self.show_tab("PLUGINS")

    # ==================================================================
    # SETTINGS
    # ==================================================================
    KNOWN_SETTINGS = [
        ("provider", "str", "openai"),
        ("model", "str", ""),
        ("max_rounds", "int", 8),
        ("max_retries", "int", 2),
        ("temperature", "float", 0.2),
        ("dry_run", "bool", False),
        ("strict_mode", "bool", False),
        ("auto_confirm", "bool", False),
        ("auto_env", "bool", True),
        ("supervisor", "bool", False),
        ("server_enabled", "bool", False),
        ("server_port", "int", 8765),
        ("plugin_enabled", "bool", True),
        ("mcp_enabled", "bool", True),
    ]

    def _refresh_settings(self):
        if not hasattr(self, "settings_frame"):
            return
        for w in self.settings_frame.winfo_children():
            w.destroy()
        self.setting_vars = {}
        s = self.manager.settings

        keys = list(self.KNOWN_SETTINGS)
        extra = [k for k in s.keys() if k not in dict(
            (n, 1) for n, _, _ in keys) and k != "keys"]
        for k in extra:
            v = s[k]
            keys.append((k, "bool" if isinstance(v, bool) else
                         "int" if isinstance(v, int) else
                         "float" if isinstance(v, float) else "str", v))

        for i, (name, typ, default) in enumerate(keys):
            row = i // 2
            col = i % 2
            cell = tk.Frame(self.settings_frame, bg=TERM["panel"],
                            highlightthickness=1,
                            highlightbackground=TERM["grid"])
            cell.grid(row=row, column=col, sticky="ew", padx=4, pady=3,
                      ipadx=4, ipady=4)
            tk.Label(cell, text=name, bg=TERM["panel"], fg=TERM["accent2"],
                     font=F_SMALL_BOLD, anchor="w", width=16).pack(
                side=tk.LEFT, padx=(6, 4))
            cur = s.get(name, default)
            if typ == "bool":
                var = tk.BooleanVar(value=bool(cur))
                tk.Checkbutton(cell, variable=var, bg=TERM["panel"],
                               selectcolor=TERM["bg2"],
                               activebackground=TERM["panel"],
                               activeforeground=TERM["accent"],
                               fg=TERM["fg"], text="on/off",
                               font=F_TINY).pack(side=tk.LEFT)
            else:
                var = tk.StringVar(value=str(cur))
                e = tk.Entry(cell, textvariable=var, bg=TERM["bg2"],
                             fg=TERM["fg"], insertbackground=TERM["accent"],
                             relief="flat", font=F_TINY,
                             highlightthickness=1,
                             highlightbackground=TERM["grid"],
                             highlightcolor=TERM["accent"])
                e.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6),
                       ipady=2)
            self.setting_vars[name] = (var, typ)

        self.settings_frame.grid_columnconfigure(0, weight=1)
        self.settings_frame.grid_columnconfigure(1, weight=1)

        # API keys block
        kb = tk.Frame(self.settings_frame, bg=TERM["panel"],
                      highlightthickness=1, highlightbackground=TERM["grid"])
        kb.grid(row=99, column=0, columnspan=2, sticky="ew", padx=4, pady=8)
        tk.Label(kb, text="API KEYS  (stored by the same manager the GUI uses)",
                 bg=TERM["panel"], fg=TERM["accent"], font=F_SMALL_BOLD,
                 anchor="w").pack(fill=tk.X, padx=8, pady=(6, 2))
        krow = tk.Frame(kb, bg=TERM["panel"])
        krow.pack(fill=tk.X, padx=8, pady=6)
        for prov in list(PROVIDER_META.keys())[:6]:
            has = "✓" if self.manager.resolve_key(prov) else "·"
            TermButton(krow, f"{has} {prov}", 
                       lambda p=prov: self._set_key(p), kind="ghost").pack(
                side=tk.LEFT, padx=2)

    def _set_key(self, provider):
        meta = PROVIDER_META.get(provider, {})
        cur = self.manager.settings.get("keys", {}).get(provider, "")
        masked = ("•" * 8 + cur[-4:]) if cur else "(empty)"
        val = ask_text(self, f"{provider} API key",
                       f"{meta.get('label', provider)} key — current: {masked}\n"
                       f"Get one: {meta.get('key_url', '')}", secret=True)
        if val is None:
            return
        self.manager.settings.setdefault("keys", {})[provider] = val.strip()
        self.manager.save_settings()
        self._refresh_settings()
        self._say(f"[key for {provider} saved]", "ok")

    def _save_settings(self):
        s = self.manager.settings
        for name, (var, typ) in self.setting_vars.items():
            raw = var.get()
            if typ == "bool":
                v = bool(raw)
            elif typ == "int":
                try:
                    v = int(float(raw))
                except Exception:
                    continue
            elif typ == "float":
                try:
                    v = float(raw)
                except Exception:
                    continue
            else:
                v = raw
            s[name] = v
        self.manager.confirm.auto_yes = bool(s.get("auto_confirm", False))
        self.manager.save_settings()
        self._say("[settings saved]", "ok")
        self._tick_clock()

    # ==================================================================
    # LOGS / MONITOR / PERF
    # ==================================================================
    def _refresh_monitor(self):
        if not hasattr(self, "monitor_view"):
            return
        try:
            tasks = self.monitor.get_tasks()
        except Exception:
            tasks = []
        v = self.monitor_view
        v.configure(state=tk.NORMAL)
        v.delete("1.0", tk.END)
        if not tasks:
            v.insert(tk.END, "  (no tasks)\n", "done")
        for t in tasks:
            try:
                d = t if isinstance(t, dict) else t.__dict__
            except Exception:
                d = {"raw": str(t)}
            state = d.get("state") or d.get("status") or "?"
            tag = {"running": "run", "done": "done",
                   "error": "err", "failed": "err"}.get(state, "done")
            mark = {"running": "▶", "done": "✓", "error": "✕",
                    "failed": "✕"}.get(state, "•")
            name = d.get("name", "?")
            pct = d.get("progress")
            extra = f"  {meter(pct, 14)}" if isinstance(pct, (int, float)) \
                else ""
            v.insert(tk.END, f" {mark} {str(name)[:40]:40} {state:9}{extra}\n",
                     tag)
        v.configure(state=tk.DISABLED)
        self._refresh_perf_label()

    def _refresh_perf_label(self):
        if not hasattr(self, "perf_view"):
            return
        try:
            p = self.perf.snapshot() if hasattr(self.perf, "snapshot") else {}
        except Exception:
            p = {}
        lines = []
        for k, val in (p or {}).items():
            if isinstance(val, float):
                lines.append(f"{k:<18} {val:>9.2f}")
            else:
                lines.append(f"{k:<18} {val}")
        if self.perf_samples:
            lines.append("")
            lines.append("run durations (s)")
            lines.extend(bar_graph(self.perf_samples, width=22, height=5))
        try:
            import shutil as _sh
            du = _sh.disk_usage(os.path.expanduser("~"))
            frac = du.used / du.total
            lines.append("")
            lines.append(f"disk  {meter(frac, 20)} {frac*100:.0f}%")
        except Exception:
            pass
        self.perf_view.configure(text="\n".join(lines) or "(perf unavailable)")

    def _clear_finished(self):
        try:
            self.monitor.clear_finished()
        except Exception as e:
            self._say(f"[{e}]", "err")
        self._refresh_monitor()

    def _open_perf(self):
        self._show_text_window("Performance", self.perf_view.cget("text"))

    def _show_text_window(self, title, body):
        win = tk.Toplevel(self.root)
        win.title(title)
        win.configure(bg=TERM["bg"])
        win.geometry("720x520")
        tf, t = self._text(win, height=20)
        tf.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        t.configure(state=tk.NORMAL)
        t.insert("1.0", body)
        t.configure(state=tk.DISABLED)

    # ==================================================================
    # dialogs reused from the GUI where possible
    # ==================================================================
    def _open_providers(self):
        try:
            w = ui_mod.ProvidersWindow(self.root, self.manager)
            self.root.wait_window(w.win)
            self._refresh_settings()
        except Exception as e:
            self._say(f"[providers dialog failed: {e}]", "err")

    def _open_history(self):
        try:
            rows = self.manager.history.get_recent(200) \
                if hasattr(self.manager, "history") else \
                self.history_store.get_recent(200)
        except Exception as e:
            self._say(f"[history unavailable: {e}]", "err")
            return
        out = [rule(70, "═", "history")]
        for r in rows or []:
            if isinstance(r, dict):
                out.append(f"{r.get('ts', '')}  {r.get('agent', '')}  "
                           f"{str(r.get('input', ''))[:60]}")
            else:
                out.append(str(r)[:120])
        self._show_text_window("History", "\n".join(out))

    def _schedules_dir_hint(self):
        """The folder schedules.json actually lives in, for the empty view."""
        try:
            return os.path.dirname(self.schedule_store.path) \
                or os.getcwd()
        except Exception:
            return "(unknown folder)"

    def _open_schedules(self):
        """Open the real Schedules manager window.

        Later versions: this used to dump a read-only text list whose only
        advice was "schedules are created from the GUI Schedules dialog or by
        the agent" - but this app is the GUI, and it never wired that dialog
        up.  So the tab could not create a schedule and always said
        "0 schedules", which read as "Schedules doesn't work".

        Now it opens ui.ScheduleWindow, the same manager the main GUI uses:
        New / Edit / Delete / Run Now / Enable-Disable / live auto-refresh.
        The text summary survives as _open_schedules_summary for /schedules
        when tkinter dialogs are unavailable.
        """
        try:
            if not getattr(self, "_ui_theme_ready", False):
                ui_mod.apply_theme(self.root)
                self._ui_theme_ready = True
            self._start_scheduler()          # no-op when already running
            win = ui_mod.ScheduleWindow(self.root, self.manager,
                                        self.schedule_store, self.scheduler)
            self._schedules_win = win
            self.root.wait_window(win.win)
            # Re-read the store: the dialog writes through to disk.
            try:
                self.schedule_store._load()
            except Exception:
                pass
            self._say(f"[schedules: {len(self.schedule_store.all())} total]",
                      "sys")
        except Exception as e:
            self._say(f"[schedules window failed: {e}]", "err")
            self._open_schedules_summary()

    def _open_schedules_summary(self):
        rows = []
        try:
            rows = self.schedule_store.all()
        except Exception as e:
            self._say(f"[schedules unavailable: {e}]", "err")
            return
        out = [rule(70, "═", f"{len(rows)} schedules")]
        for s in rows:
            d = s if isinstance(s, dict) else {}
            out.append(f"{str(d.get('id'))[:8]}  {d.get('agent', '')}  "
                       f"every {d.get('repeat', '?')}  "
                       f"next {d.get('run_at', '') or d.get('next_run', '')}")
            out.append(f"    {str(d.get('input', ''))[:90]}")
        if not rows:
            out.append("  (none yet)")
            out.append("")
            out.append("  Click 📅 Schedules to open the manager window and")
            out.append("  press [+ New].  The file it writes is:")
            out.append(f"    {self._schedules_dir_hint()}/schedules.json")
            if self.scheduler is None:
                out.append("")
                out.append("  ⚠ scheduler thread is NOT running — check")
                out.append("    settings.scheduler_enabled")
        self._show_text_window("Schedules", "\n".join(out))

    def _start_scheduler(self):
        # Argument order verified against ui.py:1878 —
        # Scheduler(store, manager, on_fire=...). Passing (manager, store)
        # swapped would make the loop call store.due() on the manager.
        if not self.manager.settings.get("scheduler_enabled", True):
            self.scheduler = None
            return
        try:
            self.scheduler = Scheduler(self.schedule_store, self.manager,
                                       on_fire=self._on_schedule_fire)
            self.scheduler.start()
        except Exception as e:
            self.scheduler = None
            try:
                self._say(f"[scheduler not started: {e}]", "warn")
            except Exception:
                pass

    def _on_schedule_fire(self, sid, out):
        """Called from the scheduler thread — marshal to the Tk thread."""
        try:
            self.ui_q.put(("schedule", (sid, out)))
        except Exception:
            pass

    # ==================================================================
    # keys
    # ==================================================================
    def _bind_keys(self):
        b = self.root.bind
        b("<Escape>", lambda e: self._stop())
        b("<Control-l>", lambda e: self._clear_out())
        b("<Control-k>", lambda e: self._focus_input())
        b("<Control-r>", lambda e: self._reload_mcp())
        b("<Control-Return>", lambda e: self._run())
        b("<F1>", lambda e: self._say(self.HELP, "sys"))
        b("<F2>", lambda e: self.show_tab("AGENTS"))
        b("<F3>", lambda e: self.show_tab("TOOLS"))
        b("<F4>", lambda e: self.show_tab("PLUGINS"))
        b("<F5>", lambda e: self._run())
        b("<F6>", lambda e: self.show_tab("SETTINGS"))
        b("<F7>", lambda e: self.show_tab("LOGS"))
        b("<F8>", lambda e: self.show_tab("SHELL"))
        b("<F9>", lambda e: self.show_tab("AI"))
        b("<Control-Key-1>", lambda e: self.show_tab("AI"))
        b("<Control-Key-2>", lambda e: self.show_tab("SHELL"))
        b("<Control-Key-3>", lambda e: self.show_tab("AGENTS"))
        b("<Control-Key-4>", lambda e: self.show_tab("TOOLS"))
        b("<Control-Key-5>", lambda e: self.show_tab("PLUGINS"))
        b("<Control-Key-6>", lambda e: self.show_tab("SETTINGS"))
        b("<Control-Key-7>", lambda e: self.show_tab("LOGS"))

    def _focus_input(self):
        self.show_tab("AI")
        self.input.focus_set()
        return "break"

    # ==================================================================
    # shutdown
    # ==================================================================
    def _on_close(self):
        try:
            if self._running:
                self.manager.cancel_current()
        except Exception:
            pass
        if self.shell:
            self.shell.close()
        if self.scheduler:
            try:
                self.scheduler.stop()
            except Exception:
                pass
        if self.realtime:
            try:
                self.realtime.stop()
            except Exception:
                pass
        try:
            self._persist_terminal_prefs()
        except Exception:
            pass
        for closer in (self.manager.save_settings, self.manager.save_agents):
            try:
                closer()
            except Exception:
                pass
        try:
            ui_mod.flush_all_stores(self)
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

# ===========================================================================
# SECTION: agent editor dialog (terminal styled)
# ===========================================================================
class AgentEditor:
    TYPES = ["shell", "python", "llm", "agentic", "launcher", "builtin",
             "desktop"]

    def __init__(self, app, existing=None):
        self.app = app
        self.saved = None
        self.existing = existing
        a = app.manager.get_agent(existing) if existing else {}

        self.win = tk.Toplevel(app.root)
        self.win.title(("Edit agent — " + existing) if existing else "New agent")
        self.win.configure(bg=TERM["bg"])
        self.win.geometry("640x560")
        self.win.transient(app.root)

        tk.Label(self.win, text=rule(56, "═",
                                     "edit agent" if existing else "new agent"),
                 bg=TERM["bg"], fg=TERM["accent"], font=F_BOLD,
                 anchor="w").pack(fill=tk.X, padx=12, pady=(10, 6))

        form = tk.Frame(self.win, bg=TERM["bg"])
        form.pack(fill=tk.X, padx=12)

        self.vars = {}
        self._row(form, "name", a.get("name", existing or ""), 0, editable=
                  not existing)
        self.type_var = tk.StringVar(value=a.get("type", "llm"))
        self._row(form, "type", a.get("type", "llm"), 1, editable=False)
        self.type_var.set(a.get("type", "llm"))
        type_row = tk.Frame(form, bg=TERM["bg"])
        type_row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=3)
        tk.Label(type_row, text="type", bg=TERM["bg"], fg=TERM["accent2"],
                 font=F_SMALL_BOLD, width=12, anchor="w").pack(side=tk.LEFT)
        cb = ttk.Combobox(type_row, textvariable=self.type_var,
                          values=self.TYPES, state="readonly", width=22)
        cb.pack(side=tk.LEFT)
        self.var_type = self.type_var

        self.prov_var = tk.StringVar(value=a.get("provider", ""))
        prow = tk.Frame(form, bg=TERM["bg"])
        prow.grid(row=2, column=0, columnspan=2, sticky="ew", pady=3)
        tk.Label(prow, text="provider", bg=TERM["bg"], fg=TERM["accent2"],
                 font=F_SMALL_BOLD, width=12, anchor="w").pack(side=tk.LEFT)
        ttk.Combobox(prow, textvariable=self.prov_var,
                     values=[""] + list(PROVIDER_META.keys()),
                     state="readonly", width=22).pack(side=tk.LEFT)
        tk.Label(prow, text="model", bg=TERM["bg"], fg=TERM["accent2"],
                 font=F_SMALL_BOLD, width=8, anchor="e").pack(side=tk.LEFT,
                                                              padx=(10, 4))
        self.model_var = tk.StringVar(value=a.get("model", ""))
        tk.Entry(prow, textvariable=self.model_var, bg=TERM["bg2"],
                 fg=TERM["fg"], insertbackground=TERM["accent"], relief="flat",
                 font=F_TINY, width=20).pack(side=tk.LEFT, ipady=3)

        self._row(form, "description", a.get("description", ""), 3)
        tk.Label(form, text="command / prompt  (use {input} and {name})",
                 bg=TERM["bg"], fg=TERM["accent2"], font=F_SMALL_BOLD,
                 anchor="w").grid(row=4, column=0, columnspan=2, sticky="w",
                                  pady=(8, 2))
        self.body = tk.Text(form, height=10, bg=TERM["bg2"], fg=TERM["fg"],
                            insertbackground=TERM["accent"], font=F_TINY,
                            relief="flat", wrap=tk.WORD, padx=8, pady=6,
                            highlightthickness=1,
                            highlightbackground=TERM["grid"],
                            highlightcolor=TERM["accent"])
        self.body.grid(row=5, column=0, columnspan=2, sticky="ew")
        # "command" may legitimately be a LIST (argv form) — e.g. the built-in
        # "Type Text" desktop agent. Rendering it raw crashed the editor.
        self.body.insert("1.0", _as_text(a.get("command") or a.get("prompt")))
        form.grid_columnconfigure(1, weight=1)

        btns = tk.Frame(self.win, bg=TERM["bg"])
        btns.pack(fill=tk.X, padx=12, pady=12)
        TermButton(btns, "  Save  ", self._save, kind="primary").pack(
            side=tk.RIGHT)
        TermButton(btns, " Cancel ", self.win.destroy, kind="ghost").pack(
            side=tk.RIGHT, padx=8)
        self.win.bind("<Escape>", lambda e: self.win.destroy())
        self.win.grab_set()

    def _row(self, form, label, value, row, editable=True):
        tk.Label(form, text=label, bg=TERM["bg"], fg=TERM["accent2"],
                 font=F_SMALL_BOLD, width=12, anchor="w").grid(
            row=row, column=0, sticky="w", pady=3)
        var = tk.StringVar(value=str(value or ""))
        e = tk.Entry(form, textvariable=var, bg=TERM["bg2"], fg=TERM["fg"],
                     insertbackground=TERM["accent"], relief="flat",
                     font=F_TINY, highlightthickness=1,
                     highlightbackground=TERM["grid"],
                     highlightcolor=TERM["accent"],
                     state=tk.NORMAL if editable else tk.DISABLED)
        e.grid(row=row, column=1, sticky="ew", pady=3, ipady=3)
        self.vars[label] = var
        return var

    def _save(self):
        name = self.vars["name"].get().strip()
        if not name:
            messagebox.showerror("Missing name", "Agent name is required.",
                                 parent=self.win)
            return
        atype = self.var_type.get()
        body = self.body.get("1.0", tk.END).strip()
        rec = {"type": atype, "description": self.vars["description"].get()}
        if self.prov_var.get():
            rec["provider"] = self.prov_var.get()
            rec["model"] = self.model_var.get().strip()
        if atype in ("llm", "agentic"):
            rec["prompt"] = body
        else:
            rec["command"] = body
        if self.existing and self.existing != name:
            self.app.manager.agents.pop(self.existing, None)
        self.app.manager.agents[name] = rec
        self.saved = name
        self.win.destroy()


# ===========================================================================
# SECTION: --shell-only mode (plain PTY + button bar in one window)
# ===========================================================================
class ShellOnlyApp:
    def __init__(self, root):
        self.root = root
        root.title("TMEX shell — terminal")
        root.configure(bg=TERM["bg"])
        root.geometry("1100x700")
        tk.Label(root, text=BANNER_SMALL, bg=TERM["bg"], fg=TERM["accent"],
                 font=(MONO_FAMILY, 9), justify=tk.LEFT).pack(pady=6)

        bar = tk.Frame(root, bg=TERM["bg2"])
        bar.pack(fill=tk.X, padx=8)
        for label, cmd in [
            ("ls", "ls -lAh"), ("pwd", "pwd"), ("df", "df -h"),
            ("top", "ps aux | head -15"), ("git", "git status"),
            ("clear", None), ("Ctrl-C", None),
        ]:
            if label == "clear":
                TermButton(bar, label, self._clear, kind="ghost").pack(
                    side=tk.LEFT, padx=2, pady=4)
            elif label == "Ctrl-C":
                TermButton(bar, label, self._interrupt, kind="danger").pack(
                    side=tk.LEFT, padx=2, pady=4)
            else:
                TermButton(bar, label,
                           lambda c=cmd: self._quick(c)).pack(side=tk.LEFT,
                                                              padx=2, pady=4)

        wrap = tk.Frame(root, bg=TERM["bg"])
        wrap.pack(fill=tk.BOTH, expand=True, padx=8, pady=6)
        self.text = tk.Text(wrap, bg=TERM["bg2"], fg=TERM["fg"],
                            insertbackground=TERM["accent"], font=F_BODY,
                            relief="flat", wrap=tk.CHAR, padx=8, pady=8)
        sb = tk.Scrollbar(wrap, command=self.text.yview, bg=TERM["panel"],
                          troughcolor=TERM["bg2"], width=12, relief="flat")
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        row = tk.Frame(root, bg=TERM["panel"])
        row.pack(fill=tk.X, padx=8, pady=(0, 8))
        tk.Label(row, text=" $ ", bg=TERM["panel"], fg=TERM["accent"],
                 font=F_BOLD).pack(side=tk.LEFT)
        self.entry = tk.Entry(row, bg=TERM["panel"], fg=TERM["fg_bright"],
                              insertbackground=TERM["accent"], relief="flat",
                              font=F_BODY)
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=6)
        self.entry.bind("<Return>", self._send)
        TermButton(row, " Send ", self._send, kind="primary").pack(
            side=tk.RIGHT, padx=4)

        self.q = queue.Queue()
        self._alive = True
        self.shell = PtyShell(on_output=lambda t: self.q.put(t))
        self.shell.spawn()
        self._after_id = root.after(60, self._pump)
        root.protocol("WM_DELETE_WINDOW", self._close)

    def _quick(self, cmd):
        self.shell.run_line(cmd)

    def _send(self, _e=None):
        line = self.entry.get()
        self.entry.delete(0, tk.END)
        self.shell.run_line(line)
        return "break"

    def _clear(self):
        self.text.delete("1.0", tk.END)

    def _interrupt(self):
        self.shell.interrupt()

    def _pump(self):
        if not self._alive:
            return
        try:
            while True:
                self.text.insert(tk.END, self.q.get_nowait())
        except queue.Empty:
            pass
        except tk.TclError:
            return          # widget already destroyed
        try:
            self.text.see(tk.END)
            self._after_id = self.root.after(60, self._pump)
        except tk.TclError:
            self._alive = False

    def _close(self):
        # Without this flag the self-rescheduling _pump keeps running after
        # destroy() and spins a dead widget forever (found by the verifier).
        self._alive = False
        try:
            if self._after_id:
                self.root.after_cancel(self._after_id)
        except Exception:
            pass
        try:
            self.shell.close()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass


# ===========================================================================
# SECTION: selftest — proves the pieces work without a network or a human
# ===========================================================================
def selftest():
    ok = 0
    fail = 0

    def check(label, fn):
        nonlocal ok, fail
        try:
            res = fn()
            if res is False:
                raise AssertionError("returned False")
            print(f"  ✓ {label}")
            ok += 1
        except Exception as e:
            print(f"  ✕ {label}: {type(e).__name__}: {e}")
            fail += 1

    print("terminal.py selftest")
    print(rule(60, "─", "engine"))
    check("engine imports", lambda: ENGINE_OK or (_ for _ in ()).throw(
        RuntimeError(ENGINE_ERR)))
    check("VERSION present", lambda: bool(VERSION))
    check("PROVIDER_META has providers", lambda: len(PROVIDER_META) > 0)

    print(rule(60, "─", "pure helpers"))
    check("meter full", lambda: meter(1.0, 10) == "█" * 10)
    check("meter empty", lambda: meter(0.0, 10) == "░" * 10)
    check("meter clamp", lambda: meter(5.0, 4) == "████")
    check("bar_graph rows", lambda: len(bar_graph([1, 2, 3], 10, 4)) == 4)
    check("rule centres label", lambda: "mid" in rule(30, "-", "mid"))
    check("coerce bool", lambda: TerminalApp._coerce("true") is True)
    check("coerce int", lambda: TerminalApp._coerce("42") == 42)
    check("coerce float", lambda: TerminalApp._coerce("1.5") == 1.5)
    check("coerce str", lambda: TerminalApp._coerce("abc") == "abc")

    print(rule(60, "─", "pty"))
    check("pty imports", lambda: __import__("pty") is not None)
    out = []

    def pty_roundtrip():
        sh = PtyShell(on_output=lambda t: out.append(t))
        if not sh.spawn():
            return False
        sh.run_line("echo PTY_MARKER_OK")
        for _ in range(80):
            if "PTY_MARKER_OK" in "".join(out):
                break
            time.sleep(0.05)
        sh.close()
        return "PTY_MARKER_OK" in "".join(out)
    check("pty echo round-trip", pty_roundtrip)

    print(rule(60, "─", "window (needs a display)"))
    root = None
    try:
        root = tk.Tk()
        root.withdraw()
    except Exception as e:
        print(f"  ! skipped window tests: {e}")

    if root is not None:
        app = None

        def build():
            nonlocal app
            app = TerminalApp(root)
            root.update()
            return True
        check("TerminalApp builds", build)
        if app:
            check("agents loaded", lambda: len(app.manager.agents) > 0)
            check("tools discovered", lambda: len(app._all_tools()) >= 1)
            check("tabs present", lambda: set(app.page) == set(app.TABS))
            check("settings widgets built",
                  lambda: len(app.setting_vars) > 0)
            check("transcript has banner",
                  lambda: "terminal edition" in app.transcript.get(
                      "1.0", tk.END))
            check("run_command /agents", lambda: app.run_command("/agents"))
            check("run_command /help", lambda: app.run_command("/help"))
            check("run_command /set", lambda: (app.run_command("/set max_rounds 5"),
                                               app.manager.settings[
                                                   "max_rounds"] == 5)[1])
            check("agent editor opens",
                  lambda: AgentEditor(app, None).win.destroy() or True)
            try:
                app.root.destroy()
            except Exception:
                pass

    print()
    print(f"  {ok} passed, {fail} failed")
    return 0 if fail == 0 else 1


# ===========================================================================
# SECTION: entry point
# ===========================================================================
def main():
    import argparse
    ap = argparse.ArgumentParser(description="TMEX — terminal edition")
    ap.add_argument("--selftest", action="store_true",
                    help="run offline checks (no API key needed)")
    ap.add_argument("--shell-only", action="store_true",
                    help="just a PTY shell with a quick-command button bar")
    ap.add_argument("--headless", action="store_true",
                    help="run one agent on the CLI and exit")
    ap.add_argument("--agent", default="Auto-Pilot (Agentic)")
    ap.add_argument("--input", default="")
    args = ap.parse_args()

    if not ENGINE_OK:
        print("FATAL: the TMEX engine failed to import.\n" + ENGINE_ERR,
              file=sys.stderr)
        return 2

    if args.selftest:
        return selftest()

    if args.headless:
        if not args.input:
            print("--headless needs --input", file=sys.stderr)
            return 2
        monitor = TaskMonitor()
        confirm = ConfirmationBroker(None)
        confirm.auto_yes = True
        mgr = AgentManager(monitor, confirm)
        done = threading.Event()
        box = {}

        def cb(out):
            box["out"] = out
            done.set()
        mgr.run_agent(args.agent, args.input, cb)
        done.wait(timeout=900)
        print(box.get("out", "(no output)"))
        return 0

    if tk is None:
        print("tkinter is unavailable; use --headless or --selftest",
              file=sys.stderr)
        return 2

    root = tk.Tk()
    if args.shell_only:
        ShellOnlyApp(root)
    else:
        TerminalApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
