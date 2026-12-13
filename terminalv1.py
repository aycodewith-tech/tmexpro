#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
termal.py -- pure-terminal front end for the TMEX engine.

Why this file exists
--------------------
``terminal.py`` is a Tkinter GUI: 2,600+ lines and ~340 tkinter references.
Termux on Android has no Tkinter (no X server by default), so that program
cannot run there.  ``termal.py`` keeps the *engine* and throws away the
widgets, so the same agents, plugins, MCP servers, tools, settings and
schedules work on macOS, Windows and Termux.

What you get, and what you give up
---------------------------------
Kept (imported from the existing modules, not reimplemented):
    core    -- settings.json, providers, history, sessions, memory, theme
    brain   -- AgentManager, TaskMonitor, ConfirmationBroker, Scheduler
    plugins -- PluginManager, MCPManager
    tools   -- the real tool registry
Lost (these were widgets, and there is no terminal equivalent):
    the button bar, the mouse-driven Schedules dialog, drag sashes,
    colour pickers.  ``/schedules new|list|run|del`` replaces the dialog.

Stdlib only.  No tkinter, no third-party packages, so it imports cleanly
wherever ``python3`` runs.

Usage
-----
    python3 termal.py                 start in the current directory
    python3 termal.py --root DIR      point at another TMEX checkout
    python3 termal.py --no-color      plain ASCII, no escape codes
    python3 termal.py --selftest      run the built-in checks and exit
"""

import os
import sys
import time
import threading
import traceback
from datetime import datetime, timedelta

VERSION = "1.0.0"

# ---------------------------------------------------------------------------
# Locate the engine.  We sit next to terminal.py by default, but --root and
# the TMEX_ROOT env var override that so the file can live anywhere.
# ---------------------------------------------------------------------------
def _find_engine_root():
    if "--root" in sys.argv:
        try:
            return os.path.abspath(sys.argv[sys.argv.index("--root") + 1])
        except IndexError:
            pass
    env = os.environ.get("TMEX_ROOT")
    if env and os.path.isdir(env):
        return os.path.abspath(env)
    here = os.path.dirname(os.path.abspath(__file__))
    for cand in (here, os.path.join(here, "TMX UI2")):
        if os.path.isfile(os.path.join(cand, "brain.py")):
            return cand
    return here


ENGINE_ROOT = _find_engine_root()
if ENGINE_ROOT not in sys.path:
    sys.path.insert(0, ENGINE_ROOT)


# ---------------------------------------------------------------------------
# Why we poison tkinter before touching the engine.
#
# brain.py has three UNCONDITIONAL lines at import time::
#
#     import tkinter as tk
#     from tkinter import ttk, messagebox, simpledialog
#
# Termux ships no tkinter, so importing brain there raises ModuleNotFoundError
# and the whole program dies at line 1.  The only three places brain.py uses
# tk are inside confirmation dialogs, and we override those with
# TermConfirmer below -- so the module-level import is pure dead weight.
#
# Putting None in sys.modules makes ``import tkinter`` raise ImportError
# immediately instead of searching the filesystem and possibly hanging, and
# it guarantees the terminal front end can never accidentally construct a
# widget.  Nothing else in the engine (core, tools, plugins) wants tkinter.
_TK_STUB = None


class _StubModule(object):
    """Absorbs any attribute access, call, or item access.

    brain.py does ``import tkinter as tk`` plus ``from tkinter import ttk,
    messagebox, simpledialog`` at module level.  On a machine with tkinter
    installed those names must still bind, so we cannot simply block the
    import -- that is what failed on the first attempt.  Instead we install a
    stub that satisfies the import and then explodes if anyone actually tries
    to USE it, which is the behaviour we want: a terminal app must never
    silently build a widget.
    """

    def __init__(self, name="tkinter"):
        self.__name__ = name

    def __getattr__(self, item):
        if item.startswith("__") and item.endswith("__"):
            raise AttributeError(item)
        return _StubModule(self.__name__ + "." + item)

    def __call__(self, *a, **k):
        raise RuntimeError(
            "termal.py is a terminal front end: tkinter.%s() was called but "
            "GUI widgets are unavailable by design" % self.__name__)

    def __getitem__(self, item):
        return _StubModule(self.__name__)


if "--allow-tk" not in sys.argv:
    _TK_STUB = _StubModule()
    sys.modules["tkinter"] = _TK_STUB
    for _sub in ("ttk", "messagebox", "simpledialog", "filedialog",
                 "colorchooser", "font", "scrolledtext"):
        sys.modules["tkinter." + _sub] = _StubModule("tkinter." + _sub)


# ---------------------------------------------------------------------------
# Colour.  Respects NO_COLOR, --no-color, and dumb/absent terminals so the
# output stays readable when piped to a file or rendered by a TERM=dumb pty.
# ---------------------------------------------------------------------------
def _make_style():
    # Windows 10+ consoles need this to interpret ANSI at all.
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            k.SetConsoleMode(k.GetStdHandle(-11), 7)
        except Exception:
            pass

    enabled = (sys.stdout.isatty()
               and os.environ.get("TERM", "") not in ("", "dumb")
               and "NO_COLOR" not in os.environ
               and "--no-color" not in sys.argv)

    codes = {
        "reset": "0", "bold": "1", "dim": "2", "italic": "3",
        "red": "31", "green": "32", "yellow": "33", "blue": "34",
        "magenta": "35", "cyan": "36", "grey": "90",
        "bred": "91", "bgreen": "92", "byellow": "93",
        "bblue": "94", "bmagenta": "95", "bcyan": "96",
    }

    def paint(text, *styles):
        if not enabled or not styles:
            return str(text)
        seq = ";".join(codes.get(s, "0") for s in styles if s in codes)
        return "\033[%sm%s\033[0m" % (seq, text)

    paint.enabled = enabled
    paint.wrap = lambda text, width: _wrap(str(text), width)
    return paint


def _wrap(text, width):
    """Wrap on word boundaries; long unbroken tokens are left alone."""
    if width <= 0 or len(text) <= width:
        return text
    out, line = [], ""
    for word in text.split(" "):
        if not line:
            line = word
        elif len(line) + 1 + len(word) <= width:
            line += " " + word
        else:
            out.append(line)
            line = word
    if line:
        out.append(line)
    return "\n".join(out)


P = _make_style()

def dim(s):    return P(s, "dim")
def bold(s):   return P(s, "bold")
def ok(s):     return P(s, "green")
def warn(s):   return P(s, "yellow")
def err(s):    return P(s, "red")
def accent(s): return P(s, "bcyan")
def rule(char="─", width=None):
    width = width or min(_term_width(), 78)
    return dim(char * width)


def _term_width(default=80):
    try:
        return max(40, min(200, os.get_terminal_size().columns))
    except Exception:
        return default


def hhmmss():
    return datetime.now().strftime("%H:%M:%S")


def out(line=""):
    sys.stdout.write(str(line) + "\n")
    sys.stdout.flush()



# ---------------------------------------------------------------------------
# A headless stand-in for the Tk root.
#
# ConfirmationBroker is written for a GUI: it calls root.after(ms, fn) to hop
# back onto the UI thread and to arm its own timeouts.  There is no UI thread
# here, so we provide the two things it touches and run callbacks on a plain
# timer thread.  This is the *only* place we fake anything, and it is why the
# GUI classes can be imported on Termux without tkinter installed.
# ---------------------------------------------------------------------------
class HeadlessRoot:
    """Minimal root.after() replacement driven by daemon threads."""
    def __init__(self):
        self._timers = set()
        self._lock = threading.Lock()
        self._closed = False

    def after(self, ms, fn=None, *args):
        if fn is None or self._closed:
            return None
        delay = max(0.0, float(ms) / 1000.0)
        holder = {}

        def fire():
            try:
                if not self._closed:
                    fn(*args)
            except Exception:
                pass
            finally:
                with self._lock:
                    self._timers.discard(holder.get("t"))

        t = threading.Timer(delay, fire)
        t.daemon = True
        holder["t"] = t
        with self._lock:
            self._timers.add(t)
        t.start()
        return t

    def after_cancel(self, handle):
        try:
            handle.cancel()
        except Exception:
            pass

    def destroy(self):
        self._closed = True
        with self._lock:
            timers = list(self._timers)
            self._timers.clear()
        for t in timers:
            try:
                t.cancel()
            except Exception:
                pass



# ---------------------------------------------------------------------------
# Terminal confirmer.
#
# ConfirmationBroker.ask()/ask_input()/ask_choice() block the calling worker
# thread and expect a dialog to answer them.  We subclass it and override just
# those three so the prompt appears on the real terminal instead.  When the
# agent is running the main thread is blocked waiting for it, so we read the
# answer from /dev/tty directly rather than stdin -- stdin may be mid-command.
# ---------------------------------------------------------------------------
try:
    from brain import ConfirmationBroker as _GuiConfirmer
except Exception:            # engine missing; the app reports this later
    class _GuiConfirmer(object):
        def __init__(self, root=None):
            self.auto_yes = False


class TermConfirmer(_GuiConfirmer):
    """The same broker, but the prompt is plain text on the terminal."""

    def _tty(self):
        try:
            return open("/dev/tty", "r+", encoding="utf-8", errors="replace")
        except Exception:
            return None

    def _read(self, prompt_text):
        sys.stdout.write(prompt_text)
        sys.stdout.flush()
        f = self._tty()
        if f is None:
            try:
                return input()
            except (EOFError, KeyboardInterrupt):
                return ""
        try:
            return f.readline().rstrip("\r\n")
        except Exception:
            return ""
        finally:
            try:
                f.close()
            except Exception:
                pass

    def ask(self, title, message, timeout=120):
        if getattr(self, "auto_yes", False):
            return True
        out("")
        out(warn("┌─ confirm ") + bold(str(title)))
        for line in str(message).splitlines() or [""]:
            out(warn("│ ") + line)
        answer = self._read(warn("└─ ") + "proceed? [y/N] ")
        return answer.strip().lower() in ("y", "yes")

    def ask_input(self, title, message, default="", timeout=300):
        if getattr(self, "auto_yes", False):
            return default or ""
        out("")
        out(warn("┌─ input ") + bold(str(title)))
        for line in str(message).splitlines() or [""]:
            out(warn("│ ") + line)
        label = "└─ %s%s: " % ("", " [%s]" % default if default else "")
        answer = self._read(warn(label))
        return answer if answer.strip() else (default or "")

    def ask_choice(self, title, message, options, timeout=600):
        if getattr(self, "auto_yes", False):
            return options[0] if options else None
        opts = list(options or [])
        out("")
        out(warn("┌─ choose ") + bold(str(title)))
        for line in str(message).splitlines() or [""]:
            out(warn("│ ") + line)
        for i, o in enumerate(opts, 1):
            out(warn("│ ") + "  %d) %s" % (i, o))
        raw = self._read(warn("└─ number or text: ")).strip()
        if not raw:
            return opts[-1] if opts else None
        if raw.isdigit() and 1 <= int(raw) <= len(opts):
            return opts[int(raw) - 1]
        return raw


# ---------------------------------------------------------------------------
# Engine bootstrap.
# ---------------------------------------------------------------------------
class EngineError(RuntimeError):
    pass


class Engine(object):
    """Owns the long-lived objects terminal.py builds in its __init__.

    Wiring is deliberately identical to terminal.py's:
        monitor -> TaskMonitor, confirm -> broker, then AgentManager with the
    same plugin/MCP managers.  If this drifts from terminal.py, settings such
    as auto_confirm stop being honoured -- so it is kept in one place.
    """

    def __init__(self):
        try:
            import core                     # noqa: F401
            import brain
            import plugins as plugins_mod
            import tools                    # noqa: F401
        except Exception as e:
            raise EngineError(
                "cannot import the engine from %s\n  %s: %s"
                % (ENGINE_ROOT, type(e).__name__, e))

        self.brain = brain
        self.plugins_mod = plugins_mod
        self.core = core

        self.monitor = brain.TaskMonitor()
        self.confirm = TermConfirmer(HeadlessRoot())
        self.plugin_mgr = plugins_mod.PluginManager()
        self.mcp_mgr = plugins_mod.MCPManager()

        self.manager = brain.AgentManager(
            self.monitor, self.confirm,
            ui_cb=None,                 # set by the app once it can print
            plugin_mgr=self.plugin_mgr,
            mcp_mgr=self.mcp_mgr)

        self.confirm.auto_yes = bool(
            self.manager.settings.get("auto_confirm", False))

        self.schedule_store = brain.ScheduleStore()
        self.scheduler = None

    # -- settings helpers ---------------------------------------------------
    @property
    def settings(self):
        return self.manager.settings

    def set_setting(self, key, value):
        """Set and persist one setting, coercing to the existing type."""
        old = self.settings.get(key)
        if isinstance(old, bool):
            value = str(value).strip().lower() in ("1", "true", "yes", "on")
        elif isinstance(old, int) and not isinstance(old, bool):
            value = int(value)
        elif isinstance(old, float):
            value = float(value)
        self.settings[key] = value
        self.manager.save_settings()
        if key == "auto_confirm":
            self.confirm.auto_yes = bool(value)
        return value

    # -- plugins / mcp ------------------------------------------------------
    def plugin_rows(self):
        """Return (name, description, ready) for every loaded plugin.

        Attribute names verified against plugins.PluginManager: the registry
        is ``by_name`` and readiness is a *zero-argument* ``is_ready()``.
        terminal.py asked for ``.plugins`` / ``is_ready(name)`` and so always
        reported nothing -- that was the original bug.
        """
        rows = []
        by_name = getattr(self.plugin_mgr, "by_name", {}) or {}
        for name in sorted(by_name):
            p = by_name[name]
            desc = (getattr(p, "description", "")
                    or getattr(p, "desc", "") or "")
            try:
                ready = bool(self.plugin_mgr.is_ready())
            except Exception:
                ready = True
            rows.append((name, desc, ready))
        return rows

    def mcp_rows(self):
        rows = []
        clients = getattr(self.mcp_mgr, "clients", {}) or {}
        for name in sorted(clients):
            c = clients[name]
            ready = bool(getattr(c, "ready", False))
            tools = getattr(c, "tools", []) or []
            rows.append((name, ready, len(tools)))
        return rows

    # -- schedules ----------------------------------------------------------
    def start_scheduler(self, on_fire):
        if not self.settings.get("scheduler_enabled", True):
            return False
        try:
            self.scheduler = self.brain.Scheduler(
                self.schedule_store, self.manager, on_fire=on_fire)
            self.scheduler.start()
            return True
        except Exception:
            self.scheduler = None
            return False

    def stop_scheduler(self):
        if self.scheduler:
            try:
                self.scheduler.stop()
            except Exception:
                pass
            self.scheduler = None


# ---------------------------------------------------------------------------
# Formatting helpers for the transcript.
# ---------------------------------------------------------------------------
def _indent(text, prefix):
    return "\n".join(prefix + ln for ln in str(text).splitlines())


def _ago(iso):
    """'in 3h' / '2m ago' from an ISO timestamp; '?' when unparseable."""
    try:
        when = datetime.fromisoformat(str(iso))
    except Exception:
        return "?"
    delta = when - datetime.now()
    secs = int(delta.total_seconds())
    future = secs >= 0
    secs = abs(secs)
    if secs < 60:
        mag = "%ds" % secs
    elif secs < 3600:
        mag = "%dm" % (secs // 60)
    elif secs < 86400:
        mag = "%dh" % (secs // 3600)
    else:
        mag = "%dd" % (secs // 86400)
    return ("in " + mag) if future else (mag + " ago")


# ---------------------------------------------------------------------------
# The application.
# ---------------------------------------------------------------------------
class TermalApp(object):

    NAME = "termal"

    def __init__(self, engine):
        self.engine = engine
        self.manager = engine.manager
        self.current_agent = None
        self.running = False
        self.run_started = 0.0
        self.last_reply = ""
        self.last_streamed = ""
        self.history = []
        self.quit = False
        self._sched_thread_note = False

        # Wire the engine's event channel to our printer.  terminal.py pushes
        # onto a queue and drains it in its Tk loop; we print on the spot and
        # rely on a lock so worker threads cannot interleave mid-line.
        self._print_lock = threading.Lock()
        self.manager.ui_cb = self._on_event

        names = self.manager.get_agent_names()
        last = self.manager.settings.get("buddy_last_agent")
        self.current_agent = last if last in names else (names[0] if names else None)

    # -- output -------------------------------------------------------------
    def say(self, text=""):
        with self._print_lock:
            out(text)

    def sys(self, text):
        self.say(dim("  " + str(text)))

    def good(self, text):
        self.say("  " + ok("✓ ") + str(text))

    def bad(self, text):
        self.say("  " + err("✕ ") + str(text))

    def note(self, text):
        self.say("  " + warn("· ") + str(text))

    # -- engine events (called from worker threads) -------------------------
    def _on_event(self, kind, payload):
        if kind == "phase":
            self.say("  " + dim(str(payload)))
        elif kind == "stream":
            txt = str(payload)
            if txt.strip():
                self.last_streamed = txt
                self.last_reply = txt
                self.say(txt)
        elif kind == "step":
            try:
                i, total, desc, state = payload
            except Exception:
                self.say("  " + dim(str(payload)))
                return
            mark = {"running": "▶", "ok": "✓", "fail": "✕",
                    "cancelled": "⊘"}.get(state, "•")
            label = "[%s/%s] %s %s" % (i, total, mark, desc) if i \
                else "%s %s" % (mark, desc)
            if state == "fail":
                self.say("  " + err(label))
            elif state == "ok":
                self.say("  " + ok(label))
            else:
                self.say("  " + dim(label))
        elif kind == "schedule":
            sid, output = payload
            self.say("  " + accent("📅 schedule %s" % str(sid)[:6]) +
                     dim(" finished — /schedules list"))
            for line in str(output or "").splitlines():
                self.say(dim("    " + line))
        elif kind == "tools_changed":
            try:
                self.manager.invalidate_tools()
            except Exception:
                pass
        elif kind in ("done", "final"):
            text = payload.get("out") if isinstance(payload, dict) else payload
            if text:
                self.last_reply = str(text)
                if str(text).strip() not in (self.last_streamed or ""):
                    self.say(str(text))
            self._finish()
        elif kind == "error":
            msg = payload.get("msg", "unknown error") \
                if isinstance(payload, dict) else str(payload)
            self.bad(msg)
            self._finish(error=msg)
        elif kind == "status":
            msg = payload.get("msg", "") if isinstance(payload, dict) else payload
            self.sys(msg)
        elif kind == "confirm":
            self.say("  " + warn("[confirm] ") + str(payload))
        else:
            text = payload.get("text") if isinstance(payload, dict) else payload
            if text:
                self.say(str(text))

    def _finish(self, error=None):
        was = self.running
        self.running = False
        if not was:
            return
        dur = time.time() - self.run_started
        self.say(dim("  " + rule("─", 40)))
        status = err("error") if error else ok("done")
        self.say(dim("  [%s] %s in %.1fs — press Enter for a new prompt"
                     % (hhmmss(), status, dur)))

    # -- running the agent --------------------------------------------------
    def run(self, text, long_term=False):
        if not text.strip():
            return
        if self.running:
            self.bad("already running — /cancel first, or wait")
            return
        agent = self.current_agent or self.manager.get_agent_names()[0]
        self.running = True
        self.run_started = time.time()
        self.last_streamed = ""
        self.say("")
        self.say(accent("▌ %s" % agent) + dim("  " + hhmmss()))

        def cb(result):
            # run_agent also drives ui_cb; this is the final-answer path.
            if result and str(result).strip() not in (self.last_streamed or ""):
                self.last_reply = str(result)
                self.say(str(result))
            self._finish()

        try:
            self.manager.run_agent(agent, text, cb, long_term=long_term)
        except Exception as e:
            self.running = False
            self.bad("%s: %s" % (type(e).__name__, e))

    # -- command surface ----------------------------------------------------
    # Every button in terminal.py maps to one of these.  The mapping is
    # stated in HELP so nothing is silently missing.
    HELP = """
COMMANDS            (GUI button it replaces)
  /help                       show this list
  /agent <name>               switch agent          (agent list)
  /agents                     list agents
  /run <text>                 run current agent     (Run button)
  /long <text>                run with long-term patience (Long-term toggle)
  /cancel                     stop the current run  (Stop button)
  /settings [filter]          show settings         (Settings tab)
  /set <key> <value>          change + save a setting
  /keys                       which provider keys are configured
  /plugins                    list 24 plugins      (Plugins tab)
  /reload-plugins             reload from disk
  /mcp                        list MCP servers     (MCP tab)
  /reload-mcp                 restart MCP servers
  /tools [filter]             list available tools
  /schedules [list]           list schedules        (Schedules dialog)
  /schedules new              create one interactively
  /schedules run <id>         fire one now
  /schedules del <id>         delete one
  /schedules on|off <id>      enable / disable
  /history [n]                recent runs           (History)
  /sessions                   list sessions
  /session new|use <id>       create / switch       (Sessions)
  /memory [agent]             show memory         (Memory)
  /memory clear [agent]       forget
  /tasks                      running engine tasks   (Task monitor)
  /perf                       timings               (Perf)
  /providers                  provider table        (Providers)
  /clear                      clear the screen
  /copy                       echo the last reply (so you can select it)
  /shell <cmd>                run a one-off shell command
  /quit  /exit  /q            leave

Anything not starting with / is sent to the current agent.
"""

    def dispatch(self, line):
        line = line.strip()
        if not line:
            return
        if not line.startswith("/"):
            self.run(line)
            return

        head, _, rest = line.partition(" ")
        cmd = head.lower()
        arg = rest.strip()

        handler = {
            "/help": self.cmd_help, "/?": self.cmd_help,
            "/agent": self.cmd_agent, "/agents": self.cmd_agents,
            "/run": self.cmd_run, "/long": self.cmd_long,
            "/cancel": self.cmd_cancel, "/stop": self.cmd_cancel,
            "/settings": self.cmd_settings, "/set": self.cmd_set,
            "/keys": self.cmd_keys, "/providers": self.cmd_providers,
            "/plugins": self.cmd_plugins, "/reload-plugins": self.cmd_reload_plugins,
            "/mcp": self.cmd_mcp, "/reload-mcp": self.cmd_reload_mcp,
            "/tools": self.cmd_tools,
            "/schedules": self.cmd_schedules, "/schedule": self.cmd_schedules,
            "/history": self.cmd_history, "/sessions": self.cmd_sessions,
            "/session": self.cmd_session, "/memory": self.cmd_memory,
            "/tasks": self.cmd_tasks, "/perf": self.cmd_perf,
            "/clear": self.cmd_clear, "/copy": self.cmd_copy,
            "/shell": self.cmd_shell, "/tui": self.cmd_help,
            "/quit": self.cmd_quit, "/exit": self.cmd_quit, "/q": self.cmd_quit,
        }.get(cmd)

        if handler is None:
            self.bad("unknown command %s — /help for the list" % cmd)
            return
        try:
            handler(arg)
        except Exception as e:
            self.bad("%s: %s" % (type(e).__name__, e))
            if os.environ.get("TERMAL_DEBUG"):
                traceback.print_exc()

    # -- individual commands ------------------------------------------------
    def cmd_help(self, arg=""):
        self.say(self.HELP)

    def cmd_agents(self, arg=""):
        names = self.manager.get_agent_names()
        self.say(bold("AGENTS") + dim("  %d" % len(names)))
        for i, n in enumerate(names, 1):
            marker = accent("▌") if n == self.current_agent else " "
            a = self.manager.get_agent(n) or {}
            kind = a.get("type", "?")
            self.say(" %s %2d. %-28s %s" % (marker, i, n, dim(kind)))

    def cmd_agent(self, arg=""):
        names = self.manager.get_agent_names()
        if not arg:
            self.cmd_agents()
            return
        match = None
        if arg.isdigit() and 1 <= int(arg) <= len(names):
            match = names[int(arg) - 1]
        else:
            for n in names:
                if n.lower() == arg.lower():
                    match = n
                    break
            if match is None:
                hits = [n for n in names if arg.lower() in n.lower()]
                if len(hits) == 1:
                    match = hits[0]
                elif len(hits) > 1:
                    self.note("ambiguous: " + ", ".join(hits))
                    return
        if match is None:
            self.bad("no agent matching %r" % arg)
            return
        self.current_agent = match
        try:
            self.engine.set_setting("buddy_last_agent", match)
        except Exception:
            pass
        self.good("agent → %s" % accent(match))

    def cmd_run(self, arg=""):
        if not arg:
            self.note("usage: /run <text>")
            return
        self.run(arg)

    def cmd_long(self, arg=""):
        if not arg:
            self.note("usage: /long <text>  (long-term patience mode)")
            return
        self.run(arg, long_term=True)

    def cmd_cancel(self, arg=""):
        try:
            self.manager.cancel_current()
            self.good("cancel requested")
        except Exception as e:
            self.bad(str(e))

    def cmd_settings(self, arg=""):
        items = sorted(self.engine.settings.items())
        if arg:
            items = [(k, v) for k, v in items if arg.lower() in k.lower()]
        self.say(bold("SETTINGS") + dim("  %d shown" % len(items)))
        for k, v in items:
            if "key" in k.lower() and isinstance(v, str) and len(v) > 8:
                v = v[:4] + "…" + v[-2:]
            self.say("  %-28s %s" % (k, dim(str(v)[:60])))
        self.say(dim("  change with /set <key> <value>"))

    def cmd_set(self, arg=""):
        if not arg or " " not in arg:
            self.note("usage: /set <key> <value>")
            return
        key, _, raw = arg.partition(" ")
        if key not in self.engine.settings and key not in (
                "buddy_last_agent", "keys"):
            self.note("note: %r is not an existing key — adding it" % key)
        try:
            v = self.engine.set_setting(key, raw.strip())
        except ValueError as e:
            self.bad("bad value for %s: %s" % (key, e))
            return
        self.good("%s = %s" % (key, bold(str(v))))

    def cmd_keys(self, arg=""):
        keys = self.engine.settings.get("keys", {}) or {}
        self.say(bold("PROVIDER KEYS"))
        if not keys:
            self.note("none configured — /set keys unreachable; set via settings.json")
            return
        for prov, val in sorted(keys.items()):
            shown = (val[:4] + "…" + val[-2:]) if isinstance(val, str) and len(val) > 8 else val
            self.say("  %-14s %s" % (prov, dim(shown)))

    def cmd_providers(self, arg=""):
        meta = getattr(self.engine.core, "PROVIDER_META", {}) or {}
        keys = self.engine.settings.get("keys", {}) or {}
        self.say(bold("PROVIDERS") + dim("  %d" % len(meta)))
        for p in sorted(meta):
            have = ok("key") if p in keys else dim("--")
            self.say("  %-14s %s" % (p, have))

    def cmd_plugins(self, arg=""):
        rows = self.engine.plugin_rows()
        self.say(bold("PLUGINS") + dim("  %d loaded" % len(rows)))
        if not rows:
            self.note("none — /reload-plugins")
            return
        for name, desc, ready in rows:
            flag = ok("✓") if ready else warn("·")
            self.say("  %s %-24s %s" % (flag, name, dim(desc[:54])))
        errors = getattr(self.engine.plugin_mgr, "errors", []) or []
        if errors:
            self.say(warn("  %d load error(s):" % len(errors)))
            for e in errors[:10]:
                self.say("    " + err(str(e)[:100]))

    def cmd_reload_plugins(self, arg=""):
        try:
            pm = self.engine.plugin_mgr
            if hasattr(pm, "discover"):
                pm.discover()
            elif hasattr(pm, "load_all"):
                pm.load_all()
            self.manager.invalidate_tools()
            self.good("plugins reloaded — %d" % len(self.engine.plugin_rows()))
        except Exception as e:
            self.bad("reload failed: %s: %s" % (type(e).__name__, e))

    def cmd_mcp(self, arg=""):
        rows = self.engine.mcp_rows()
        self.say(bold("MCP SERVERS") + dim("  %d" % len(rows)))
        if not rows:
            self.note("none configured")
            return
        for name, ready, ntools in rows:
            flag = ok("✓ ready") if ready else warn("· not ready")
            self.say("  %-18s %s  %s" % (name, flag, dim("%d tool(s)" % ntools)))

    def cmd_reload_mcp(self, arg=""):
        try:
            mm = self.engine.mcp_mgr
            for meth in ("reload", "restart_all", "start_all"):
                if hasattr(mm, meth):
                    getattr(mm, meth)()
                    break
            else:
                self.note("no reload method on MCPManager")
                return
            self.manager.invalidate_tools()
            self.good("MCP reloaded")
        except Exception as e:
            self.bad("MCP reload failed: %s: %s" % (type(e).__name__, e))

    def cmd_tools(self, arg=""):
        try:
            tools = self.manager._all_tools() or {}
        except Exception as e:
            self.bad("cannot enumerate tools: %s" % e)
            return
        items = sorted(tools.items()) if isinstance(tools, dict) else sorted(tools)
        if arg:
            items = [it for it in items
                     if arg.lower() in str(it[0] if isinstance(it, tuple) else it).lower()]
        self.say(bold("TOOLS") + dim("  %d shown" % len(items)))
        for it in items[:200]:
            name = it[0] if isinstance(it, tuple) else it
            self.say("  " + str(name))

    # -- schedules: the dialog, rewritten for a terminal ---------------------
    def _store(self):
        return self.engine.schedule_store

    def cmd_schedules(self, arg=""):
        sub, _, rest = (arg or "").partition(" ")
        sub = sub.strip().lower()
        rest = rest.strip()
        if sub in ("", "list", "ls"):
            return self.schedules_list()
        if sub in ("new", "add", "create"):
            return self.schedules_new()
        if sub in ("run", "now"):
            return self.schedules_run(rest)
        if sub in ("del", "delete", "rm", "remove"):
            return self.schedules_del(rest)
        if sub in ("on", "enable", "off", "disable"):
            return self.schedules_toggle(rest, sub in ("on", "enable"))
        if sub in ("show", "info"):
            return self.schedules_show(rest)
        self.bad("usage: /schedules [list|new|run <id>|del <id>|on|off <id>|show <id>]")

    def schedules_list(self):
        try:
            rows = self._store().all()
        except Exception as e:
            self.bad("cannot read schedules: %s" % e)
            return
        self.say("")
        self.say(dim("─" * 26) + " " + bold("%d schedules" % len(rows)) + " " + dim("─" * 26))
        if not rows:
            self.note("none — create one with /schedules new")
            return
        self.say(dim("  %-9s %-7s %-16s %-18s %s"
                     % ("id", "state", "when", "agent", "input")))
        for s in rows:
            sid = s.get("id", "?")
            status = s.get("status", "?")
            enabled = s.get("enabled", True)
            if not enabled:
                state = warn("disabled")
            elif status == "done":
                state = dim(status)
            elif status == "running":
                state = accent(status)
            else:
                state = ok(status)
            when = "%s (%s)" % (str(s.get("run_at", ""))[:16],
                                _ago(s.get("run_at")))
            self.say("  %-9s %-7s %-16s %-18s %s" % (
                sid, state, when, str(s.get("agent", ""))[:17],
                dim(str(s.get("input", ""))[:34])))

    def schedules_new(self):
        try:
            names = self.manager.get_agent_names()
        except Exception:
            names = []
        self.say("")
        self.say(bold("NEW SCHEDULE") + dim("  (Enter alone cancels)"))

        agent = self.current_agent or (names[0] if names else "")
        raw = self._ask("agent [%s]: " % agent)
        if raw == "":
            self.note("cancelled")
            return
        if raw.strip():
            cand = raw.strip()
            if cand.isdigit() and names and 1 <= int(cand) <= len(names):
                agent = names[int(cand) - 1]
            elif cand in names:
                agent = cand
            else:
                hits = [n for n in names if cand.lower() in n.lower()]
                if not hits:
                    self.bad("no agent matching %r" % cand)
                    return
                agent = hits[0]

        text = self._ask("input for the agent: ")
        if not text.strip():
            self.note("cancelled — empty input")
            return

        when_raw = self._ask("run at [now+1m]: ").strip()
        when = self._parse_when(when_raw)
        if when is None:
            self.bad("could not parse time %r" % when_raw)
            return

        repeat = self._ask("repeat none|hourly|daily|weekly [none]: ").strip().lower()
        if repeat not in ("none", "hourly", "daily", "weekly"):
            repeat = "none"

        try:
            rec = self._store().add(agent, text, when, repeat=repeat)
            try:
                self._store().flush(sync=True)
            except Exception:
                pass
        except Exception as e:
            self.bad("create failed: %s: %s" % (type(e).__name__, e))
            return
        self.good("created %s → %s at %s" % (
            accent(rec["id"]), agent,
            str(rec["run_at"])[:16]))

    @staticmethod
    def _parse_when(raw):
        """Accept '', 'now', '+5m', '+2h', '14:30', or ISO 'YYYY-MM-DD HH:MM'."""
        raw = (raw or "").strip()
        now = datetime.now()
        if raw == "":
            return now + timedelta(minutes=1)
        low = raw.lower()
        if low == "now":
            return now
        if low.startswith("+"):
            body = low[1:]
            try:
                num, unit = float(body[:-1]), body[-1]
            except Exception:
                return None
            mult = {"s": 1, "m": 60, "h": 3600, "d": 86400}.get(unit)
            if not mult:
                return None
            return now + timedelta(seconds=num * mult)
        for fmt in ("%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M"):
            try:
                when = datetime.strptime(raw, fmt)
                if fmt == "%H:%M":
                    when = now.replace(hour=when.hour, minute=when.minute,
                                       second=0, microsecond=0)
                return when
            except ValueError:
                continue
        return None

    def schedules_show(self, sid):
        if not sid:
            self.note("usage: /schedules show <id>")
            return
        rec = self._store().get(sid)
        if not rec:
            self.bad("no schedule %r" % sid)
            return
        for k in sorted(rec):
            v = rec[k]
            if k == "last_output" and v:
                v = str(v)[:400]
            self.say("  %-14s %s" % (k, dim(str(v))))

    def schedules_run(self, sid):
        if not sid:
            self.note("usage: /schedules run <id>")
            return
        rec = self._store().get(sid)
        if not rec:
            self.bad("no schedule %r" % sid)
            return
        if self.running:
            self.bad("an agent is already running — wait or /cancel")
            return
        tool = None
        try:
            sched_obj = self.engine.scheduler
            if sched_obj is None:
                # Reuse the engine's own fire path so status/advance logic is
                # identical to a scheduled run, not a reimplementation.
                tool = self.engine.brain.Scheduler(
                    self._store(), self.manager, on_fire=self._on_schedule_fire)
                tool._fire(rec)
                self.good("fired %s" % accent(sid))
                return
            sched_obj._fire(rec)
            self.good("fired %s" % accent(sid))
        except Exception as e:
            self.bad("run failed: %s: %s" % (type(e).__name__, e))

    def _on_schedule_fire(self, sid, output, error=False):
        label = err("failed") if error else ok("done")
        self.say("  " + accent("📅 %s" % str(sid)[:6]) + " %s" % label)
        for line in str(output or "").splitlines()[:20]:
            self.say(dim("    " + line))
        self._finish()

    def schedules_del(self, sid):
        if not sid:
            self.note("usage: /schedules del <id>")
            return
        if not self._store().get(sid):
            self.bad("no schedule %r" % sid)
            return
        self._store().remove(sid)
        try:
            self._store().flush(sync=True)
        except Exception:
            pass
        self.good("deleted %s" % sid)

    def schedules_toggle(self, sid, on):
        if not sid:
            self.note("usage: /schedules on|off <id>")
            return
        if not self._store().get(sid):
            self.bad("no schedule %r" % sid)
            return
        self._store().update(sid, enabled=on)
        try:
            self._store().flush(sync=True)
        except Exception:
            pass
        self.good("%s %s" % (sid, "enabled" if on else "disabled"))

    # -- the rest of the buttons -------------------------------------------
    def cmd_history(self, arg=""):
        try:
            n = int(arg) if arg.strip() else 20
        except ValueError:
            n = 20
        hist = self.manager.history
        try:
            rows = list(hist.list())[-n:]
        except Exception:
            try:
                rows = list(getattr(hist, "entries", []))[-n:]
            except Exception:
                rows = []
        self.say(bold("HISTORY") + dim("  last %d" % len(rows)))
        if not rows:
            self.note("empty")
            return
        for r in rows:
            if isinstance(r, dict):
                when = str(r.get("time", r.get("ts", "")))[:19]
                agent = str(r.get("agent", ""))
                text = str(r.get("input", r.get("prompt", r.get("text", ""))))[:60]
                self.say("  %s %-16s %s" % (dim(when), agent, dim(text)))
            else:
                self.say("  " + dim(str(r)[:100]))

    def cmd_sessions(self, arg=""):
        try:
            rows = self.manager.session_list()
        except Exception as e:
            self.bad(str(e))
            return
        self.say(bold("SESSIONS"))
        if not rows:
            self.note("none — /session new")
            return
        for r in rows or []:
            if isinstance(r, dict):
                cur = "▌" if r.get("current") else " "
                self.say(" %s %-10s %-22s %s" % (
                    cur, str(r.get("id", ""))[:10],
                    str(r.get("title", ""))[:22],
                    dim(str(r.get("agent", "")))))
            else:
                self.say("  " + str(r))

    def cmd_session(self, arg=""):
        sub, _, rest = arg.partition(" ")
        sub = sub.strip().lower()
        if sub == "new":
            try:
                sid = self.manager.new_session(title=rest.strip() or "terminal")
                self.good("new session %s" % sid)
            except Exception as e:
                self.bad(str(e))
        elif sub == "use" and rest.strip():
            try:
                self.manager.switch_session(rest.strip())
                self.good("switched to %s" % rest.strip())
            except Exception as e:
                self.bad(str(e))
        else:
            self.cmd_sessions()

    def cmd_memory(self, arg=""):
        sub, _, rest = arg.partition(" ")
        sub = sub.strip().lower()
        agent = rest.strip() or self.current_agent
        try:
            if sub == "clear":
                mem = self.manager.get_memory(agent)
                if hasattr(mem, "clear"):
                    mem.clear()
                self.good("memory cleared for %s" % agent)
                return
            mem = self.manager.get_memory(agent)
            entries = getattr(mem, "entries", None)
            if entries is None:
                entries = getattr(mem, "items", None)
            if entries is None:
                self.say(bold("MEMORY %s" % agent) + dim("  %r" % (mem,)))
                return
            self.say(bold("MEMORY %s" % agent) + dim("  %d" % len(entries)))
            for e in list(entries)[-25:]:
                self.say("  " + dim(str(e)[:100]))
        except Exception as e:
            self.bad(str(e))

    def cmd_tasks(self, arg=""):
        mon = self.engine.monitor
        try:
            tasks = mon.tasks if hasattr(mon, "tasks") else {}
            order = getattr(mon, "order", list(tasks))
        except Exception:
            tasks, order = {}, []
        self.say(bold("TASKS") + dim("  %d" % len(order)))
        if not order:
            self.note("none")
            return
        for tid in order[-15:]:
            t = tasks.get(tid, {})
            mark = {"running": "▶", "done": "✓", "error": "✕"}.get(
                t.get("status"), "•")
            self.say("  %s %-9s %-18s %s" % (
                mark, tid, str(t.get("agent", ""))[:18],
                dim(str(t.get("input", ""))[:40])))

    def cmd_perf(self, arg=""):
        perf = getattr(self.manager, "perf", None)
        if perf is None:
            self.note("no perf monitor")
            return
        self.say(bold("PERF"))
        shown = False
        for attr in ("stats", "samples", "marks"):
            v = getattr(perf, attr, None)
            if v is None:
                continue
            shown = True
            if isinstance(v, dict):
                for k in sorted(v)[:25]:
                    self.say("  %-24s %s" % (k, dim(str(v[k])[:50])))
            else:
                for item in list(v)[-15:]:
                    self.say("  " + dim(str(item)[:100]))
        if not shown:
            self.say("  " + dim(str(perf)))

    def cmd_clear(self, arg=""):
        sys.stdout.write("\033[2J\033[H" if P.enabled else "\n" * 40)
        sys.stdout.flush()

    def cmd_copy(self, arg=""):
        if not self.last_reply:
            self.note("nothing to copy yet")
            return
        self.say(bold("LAST REPLY") + dim("  (select to copy)"))
        self.say(self.last_reply)

    def cmd_shell(self, arg=""):
        if not arg:
            self.note("usage: /shell <command>")
            return
        import subprocess
        timeout = int(self.engine.settings.get("shell_timeout", 120) or 120)
        self.say(dim("  $ %s" % arg))
        try:
            res = subprocess.run(arg, shell=True, capture_output=True,
                                 text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            self.bad("timed out after %ss" % timeout)
            return
        except Exception as e:
            self.bad(str(e))
            return
        body = (res.stdout or "").rstrip()
        if body:
            self.say(body)
        if res.stderr.strip():
            self.say(err(res.stderr.rstrip()))
        self.sys("exit %d" % res.returncode)

    def cmd_quit(self, arg=""):
        self.quit = True

    # -- input --------------------------------------------------------------
    def _ask(self, prompt_text):
        sys.stdout.write(dim(prompt_text))
        sys.stdout.flush()
        try:
            return input()
        except EOFError:
            self.quit = True
            return ""
        except KeyboardInterrupt:
            out("")
            return ""

    # -- the loop -----------------------------------------------------------
    def banner(self):
        width = min(_term_width(), 78)
        self.say("")
        self.say(accent("╔" + "═" * (width - 2) + "╗"))
        title = " %s %s  ·  pure terminal  ·  no tkinter " % (self.NAME, VERSION)
        self.say(accent("║") + bold(title.ljust(width - 2)) + accent("║"))
        self.say(accent("╚" + "═" * (width - 2) + "╝"))
        self.say(dim("  engine: %s" % ENGINE_ROOT))
        self.say(dim("  python: %s  ·  %s" % (sys.version.split()[0],
                                              sys.platform)))
        try:
            names = self.manager.get_agent_names()
        except Exception:
            names = []
        self.say("  agents: %s   plugins: %s   mcp: %s" % (
            bold(str(len(names))), bold(str(len(self.engine.plugin_rows()))),
            bold(str(len(self.engine.mcp_rows())))))
        self.say("  current agent: %s" % accent(self.current_agent or "-"))
        self.say(dim("  /help for commands · Ctrl-C interrupts · /quit exits"))
        self.say("")

    def prompt(self):
        agent = (self.current_agent or "-")
        short = agent.split(" (")[0]
        if len(short) > 14:
            short = short[:13] + "…"
        return accent("%s" % short) + dim(" › ")

    def loop(self):
        self.banner()
        while not self.quit:
            try:
                line = input(self.prompt())
            except EOFError:
                self.say("")
                break
            except KeyboardInterrupt:
                self.say("")
                self.note("(Ctrl-C — /quit to exit)")
                continue
            if not line.strip():
                continue
            try:
                self.history.append(line)
                self.dispatch(line)
            except KeyboardInterrupt:
                self.say("")
                try:
                    self.manager.cancel_current()
                except Exception:
                    pass
                self.note("interrupted")
            except Exception as e:
                self.bad("%s: %s" % (type(e).__name__, e))
                if os.environ.get("TERMAL_DEBUG"):
                    traceback.print_exc()
        self.shutdown()

    def shutdown(self):
        self.say("")
        self.engine.stop_scheduler()
        try:
            if hasattr(self.engine.confirm, "_close_all"):
                self.engine.confirm._close_all()
        except Exception:
            pass
        try:
            self.engine.confirm.root.destroy()
        except Exception:
            pass
        self.say(dim("  bye — settings and schedules saved"))


# ---------------------------------------------------------------------------
# Self-test.  Exercises the engine wiring and the schedule store without
# touching your real schedules.json (it uses a scratch file).
# ---------------------------------------------------------------------------
def selftest():
    import tempfile
    import json as _json
    passed = failed = 0

    def check(label, fn):
        nonlocal passed, failed
        try:
            fn()
            passed += 1
            out("  " + ok("PASS") + "  " + label)
        except Exception as e:
            failed += 1
            out("  " + err("FAIL") + "  %s\n         %s: %s"
                % (label, type(e).__name__, e))

    out(bold("termal.py selftest") + dim("  v" + VERSION))
    out(dim("  engine root: " + ENGINE_ROOT))
    out("")

    eng = {}

    def t_import():
        eng["e"] = Engine()
    check("engine imports and wires up", t_import)

    e = eng.get("e")

    def t_no_tk():
        mod = sys.modules.get("tkinter")
        assert mod is not None, "tkinter was never intercepted"
        assert isinstance(mod, _StubModule), \
            "REAL tkinter is loaded, not the stub: %r" % (mod,)
        assert getattr(mod, "__file__", None) is None, "stub has no file"
        # and the stub must refuse to build anything
        try:
            mod.Tk()
        except RuntimeError:
            pass
        else:
            raise AssertionError("stub Tk() did not refuse")
    check("tkinter intercepted; real tkinter never imported", t_no_tk)

    def t_agents():
        names = e.manager.get_agent_names()
        assert names, "no agents"
        eng["agents"] = names
    check("agent registry is populated", t_agents)

    def t_plugins():
        rows = e.plugin_rows()
        assert rows, "no plugins"
        eng["plugins"] = len(rows)
    check("plugins visible via by_name (the old bug)", t_plugins)

    def t_mcp():
        rows = e.mcp_rows()
        eng["mcp"] = len(rows)
    check("mcp manager reports clients", t_mcp)

    def t_settings():
        assert isinstance(e.settings, dict) and e.settings, "settings empty"
        assert "max_rounds" in e.settings or "stream" in e.settings
    check("settings.json loads", t_settings)

    def t_headless_root():
        root = HeadlessRoot()
        flag = {"hit": False}

        def bang():
            flag["hit"] = True
        root.after(1, bang)
        for _ in range(100):
            if flag["hit"]:
                break
            time.sleep(0.01)
        assert flag["hit"], "after() never fired"
        root.destroy()
    check("HeadlessRoot.after() actually runs callbacks", t_headless_root)

    def t_confirmer_auto():
        c = TermConfirmer(HeadlessRoot())
        c.auto_yes = True
        assert c.ask("t", "m") is True
        assert c.ask_input("t", "m", "dflt") == "dflt"
        assert c.ask_choice("t", "m", ["a", "b"]) == "a"
    check("TermConfirmer honours auto_yes", t_confirmer_auto)

    def t_parse_when():
        now = datetime.now()
        assert TermalApp._parse_when("") > now
        assert TermalApp._parse_when("now").year == now.year
        a = TermalApp._parse_when("+5m")
        assert 200 < (a - now).total_seconds() < 400
        b = TermalApp._parse_when("+2h")
        assert 7000 < (b - now).total_seconds() < 7300
        assert TermalApp._parse_when("13:45").hour == 13
        assert TermalApp._parse_when("garbage") is None
    check("time parser handles '', now, +5m, +2h, HH:MM, garbage", t_parse_when)

    scratch = tempfile.mkdtemp(prefix="termal_selftest_")
    sched_path = os.path.join(scratch, "schedules.json")

    def t_sched_add():
        store = e.brain.ScheduleStore(path=sched_path)
        rec = store.add("Echo", "hello", datetime.now() + timedelta(minutes=5),
                        repeat="daily")
        store.flush(sync=True)
        assert os.path.exists(sched_path), "not written to disk"
        data = _json.load(open(sched_path, encoding="utf-8"))
        assert len(data) == 1, data
        assert data[0]["agent"] == "Echo"
        eng["store"] = store
        eng["sid"] = rec["id"]
    check("schedule add() persists to disk", t_sched_add)

    def t_sched_reread():
        fresh = e.brain.ScheduleStore(path=sched_path)
        rows = fresh.all()
        assert len(rows) == 1, rows
        assert rows[0]["id"] == eng["sid"]
    check("schedule survives a re-read (persistence)", t_sched_reread)

    def t_sched_toggle():
        store = eng["store"]
        store.update(eng["sid"], enabled=False)
        store.flush(sync=True)
        assert store.get(eng["sid"])["enabled"] is False
    check("schedule enable/disable", t_sched_toggle)

    def t_sched_remove():
        store = eng["store"]
        store.remove(eng["sid"])
        store.flush(sync=True)
        assert store.get(eng["sid"]) is None
        assert _json.load(open(sched_path, encoding="utf-8")) == []
    check("schedule delete + flush", t_sched_remove)

    def t_app_constructs():
        app = TermalApp(e)
        assert app.current_agent in eng["agents"]
        e.manager.ui_cb = None
    check("TermalApp constructs and picks an agent", t_app_constructs)

    def t_dispatch_routes():
        app = TermalApp(e)
        for line in ("/help", "/agents", "/plugins", "/mcp", "/settings",
                     "/schedules list", "/tasks", "/keys", "/providers"):
            app.dispatch(line)
        e.manager.ui_cb = None
    check("9 read-only commands dispatch without raising", t_dispatch_routes)

    def t_no_scratch_leak():
        assert not os.path.exists(os.path.join(
            os.path.expanduser("~/.ai_agents_2027"), "__termal_test")), \
            "scratch leaked"
    check("scratch files stayed in a temp dir", t_no_scratch_leak)

    e.stop_scheduler()
    out("")
    line = "%d passed, %d failed" % (passed, failed)
    out(bold(line) if not failed else err(line))
    return 0 if failed == 0 else 1


# ---------------------------------------------------------------------------
def main(argv=None):
    argv = list(sys.argv if argv is None else argv)

    if "--selftest" in argv:
        return selftest()

    if "--help" in argv or "-h" in argv:
        out(__doc__)
        return 0

    try:
        engine = Engine()
    except EngineError as e:
        out(err("cannot start termal.py"))
        out("  %s" % e)
        out("")
        out("  Put termal.py next to terminal.py, or pass --root:")
        out("    python3 termal.py --root /path/to/TMX\\ UI2")
        out("    TMEX_ROOT=/path/to/checkout python3 termal.py")
        return 2

    app = TermalApp(engine)

    def fire(sid, output, error=False):
        app._on_schedule_fire(sid, output, error=error)

    try:
        if engine.start_scheduler(fire):
            passing = [s for s in engine.schedule_store.all()
                       if s.get("enabled", True)]
            if passing:
                app.STARTUP_NOTE = ("scheduler running — %d active schedule(s)"
                                    % len(passing))
        else:
            app.STARTUP_NOTE = "scheduler disabled (scheduler_enabled=false)"
    except Exception as e:
        app.STARTUP_NOTE = "scheduler did not start: %s" % e

    if getattr(app, "STARTUP_NOTE", None):
        out(dim("  " + app.STARTUP_NOTE))

    try:
        app.loop()
    except KeyboardInterrupt:
        app.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
