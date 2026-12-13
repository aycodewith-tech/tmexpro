"""core.py - shared nouns, constants, config paths, stores.
Extracted verbatim from appv2.py. No UI widgets, no agent loop."""
import os
import sys
import re
import json
import time
import uuid
import queue
import shlex
import shutil
import signal
import socket
import base64
import hashlib
import threading
import subprocess
import webbrowser
import glob
import tempfile
import argparse
import platform
import logging
import html as html_mod
from datetime import datetime, timedelta
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from collections import OrderedDict

# ---------------------------------------------------------------------------
# Optional deps (identical semantics to the original module)
# ---------------------------------------------------------------------------
try:
    import requests
    REQUESTS_AVAILABLE = True
except ImportError:
    REQUESTS_AVAILABLE = False

try:
    import Tka11y  # noqa
    ACCESSIBILITY_ENABLED = True
except ImportError:
    ACCESSIBILITY_ENABLED = False

try:
    import aiohttp  # noqa
    AIOHTTP_AVAILABLE = True
except ImportError:
    AIOHTTP_AVAILABLE = False

try:
    import bs4  # noqa
    BS4_AVAILABLE = True
except ImportError:
    BS4_AVAILABLE = False

try:
    from PIL import Image as _PILImage
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False


# ---------------------------------------------------------------------
# Constants (verbatim from appv2.py)
# ---------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
VERSION = "2027.5"

THEME = {
    "bg": "#0e1116", "panel": "#161b22", "panel_alt": "#1c2230",
    "border": "#2a3140", "text": "#e6edf3", "text_dim": "#8b949e",
    "accent": "#58a6ff", "accent_hi": "#79c0ff", "success": "#3fb950",
    "warning": "#d29922", "danger": "#f85149", "purple": "#bc8cff",
    # Transcript role colours -- must stay mutually distinct or the
    # transcript reads as one uniform block of white.
    "user": "#7ee2b0",       # mint   : what you typed
    "agent": "#79c8ff",      # blue   : agent response
    "reasoning": "#8f7fd4",  # violet : agent reasoning
}

_OS = platform.system()
if _OS == "Windows":
    _UI_FAMILY = "Segoe UI"
    _MONO_FAMILY = "Consolas"
elif _OS == "Darwin":
    _UI_FAMILY = "SF Pro Text"
    _MONO_FAMILY = "Menlo"
else:
    _UI_FAMILY = "DejaVu Sans"
    _MONO_FAMILY = "DejaVu Sans Mono"

UI_FONT        = (_UI_FAMILY, 10)
UI_FONT_SMALL  = (_UI_FAMILY, 9)
UI_FONT_BOLD   = (_UI_FAMILY, 10, "bold")
UI_FONT_LARGE  = (_UI_FAMILY, 12, "bold")
UI_FONT_TITLE  = (_UI_FAMILY, 16, "bold")
MONO_FONT      = (_MONO_FAMILY, 9)
MONO_FONT_BOLD = (_MONO_FAMILY, 9, "bold")

PROVIDER_META = {
    "openai": {"label": "OpenAI", "default_model": "gpt-4o-mini",
               "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1",
                          "o4-mini", "o3-mini"],
               "vision_models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini",
                                 "gpt-4.1", "gpt-4-turbo", "gpt-4-vision-preview",
                                 "o1", "o3"],
               "key_url": "https://platform.openai.com/api-keys",
               "key_env": "OPENAI_API_KEY", "adapter": "openai"},
    "anthropic": {"label": "Anthropic", "default_model": "claude-sonnet-4-5",
                  "models": ["claude-sonnet-4-5", "claude-opus-4-1",
                             "claude-haiku-4-5", "claude-3-5-sonnet-latest"],
                  "vision_models": ["claude-sonnet-4-5", "claude-opus-4-1",
                                    "claude-haiku-4-5", "claude-3-5-sonnet-latest",
                                    "claude-3-5-sonnet-20241022",
                                    "claude-3-opus-20240229"],
                  "key_url": "https://console.anthropic.com/settings/keys",
                  "key_env": "ANTHROPIC_API_KEY", "adapter": "anthropic"},
    "gemini": {"label": "Google Gemini", "default_model": "gemini-2.0-flash",
               "models": ["gemini-2.0-flash", "gemini-1.5-flash-latest",
                          "gemini-1.5-pro-latest", "gemini-2.5-flash-preview-05-20"],
               "vision_models": ["gemini-2.0-flash", "gemini-1.5-flash-latest",
                                 "gemini-1.5-pro-latest",
                                 "gemini-2.5-flash-preview-05-20",
                                 "gemini-1.5-flash", "gemini-1.5-pro"],
               "key_url": "https://aistudio.google.com/app/apikey",
               "key_env": "GEMINI_API_KEY", "adapter": "gemini"},
    "deepseek": {"label": "DeepSeek", "default_model": "deepseek-chat",
                 "models": ["deepseek-chat", "deepseek-reasoner"],
                 "vision_models": [],
                 "key_url": "https://platform.deepseek.com/api_keys",
                 "key_env": "DEEPSEEK_API_KEY", "adapter": "openai",
                 "base_url": "https://api.deepseek.com/chat/completions"},
    "groq": {"label": "Groq", "default_model": "llama-3.3-70b-versatile",
             "models": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant",
                        "mixtral-8x7b-32768"],
             "vision_models": ["llama-3.2-90b-vision-preview",
                               "llama-3.2-11b-vision-preview"],
             "key_url": "https://console.groq.com/keys",
             "key_env": "GROQ_API_KEY", "adapter": "openai",
             "base_url": "https://api.groq.com/openai/v1/chat/completions"},
    "openrouter": {"label": "OpenRouter", "default_model": "openai/gpt-4o-mini",
                   "models": ["openai/gpt-4o-mini", "anthropic/claude-3.5-sonnet",
                              "google/gemini-flash-1.5", "deepseek/deepseek-chat"],
                   "vision_models": ["openai/gpt-4o-mini", "openai/gpt-4o",
                                     "anthropic/claude-3.5-sonnet",
                                     "google/gemini-flash-1.5",
                                     "google/gemini-pro-1.5"],
                   "key_url": "https://openrouter.ai/keys",
                   "key_env": "OPENROUTER_API_KEY", "adapter": "openai",
                   "base_url": "https://openrouter.ai/api/v1/chat/completions"},
    "mistral": {"label": "Mistral", "default_model": "mistral-small-latest",
                "models": ["mistral-small-latest", "mistral-large-latest",
                           "open-mistral-nemo"],
                "vision_models": ["pixtral-12b-2409", "pixtral-large-latest"],
                "key_url": "https://console.mistral.ai/api-keys/",
                "key_env": "MISTRAL_API_KEY", "adapter": "openai",
                "base_url": "https://api.mistral.ai/v1/chat/completions"},
}

# ---------------------------------------------------------------------------
# Deferred / debounced work (performance pass)
# ---------------------------------------------------------------------------
# Every persistent store used to rewrite its whole JSON file on *every*
# mutation: a single agentic run could cause dozens of full-file writes
# (session -> memory -> history -> audit ...), each ending in an fsync+rename.
# The helpers below collapse those bursts into one write per interval and
# keep the on-disk format byte-for-byte identical.
#
# Design notes
#   • A ticker is a plain ``threading.Timer``.  It does not touch Tk, so it
#     works identically in the GUI, in --headless mode and in the self-test.
#     Stores holding the Tk root can pass ``scheduler=root.after``.
#   • ``close()`` on a store always flushes synchronously, so a debounced
#     write can never be lost on exit.
#   • Spurious wakeups are not a concern: one timer per dirty period.
DEBOUNCE_INTERVAL = 0.5           # seconds - "one write per 500 ms"

DEBOUNCE_SYNC_EVERY = 30.0        # seconds between forced fsyncs


# ---------------------------------------------------------------------
# Paths (verbatim)
# ---------------------------------------------------------------------
BASE_DIR = os.path.expanduser("~/.ai_agents_2027")

CONFIG_FILE = os.path.join(BASE_DIR, "agents.json")

SETTINGS_FILE = os.path.join(BASE_DIR, "settings.json")

MEMORY_DIR = os.path.join(BASE_DIR, "memory")

TEMPLATES_FILE = os.path.join(BASE_DIR, "templates.json")

HISTORY_FILE = os.path.join(BASE_DIR, "history.json")

AUDIT_FILE = os.path.join(BASE_DIR, "audit.log")

PLUGIN_DIR = os.path.join(BASE_DIR, "plugins")

MCP_CONFIG = os.path.join(BASE_DIR, "mcp_servers.json")

SCHEDULES_FILE = os.path.join(BASE_DIR, "schedules.json")

SESSIONS_FILE = os.path.join(BASE_DIR, "sessions.json")

SESSIONS_DIR = os.path.join(BASE_DIR, "sessions")

LOG_FILE = os.path.join(BASE_DIR, "app.log")



os.makedirs(BASE_DIR, exist_ok=True)
os.makedirs(MEMORY_DIR, exist_ok=True)
os.makedirs(PLUGIN_DIR, exist_ok=True)
os.makedirs(SESSIONS_DIR, exist_ok=True)

logging.basicConfig(filename=LOG_FILE, level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")

# ---------------------------------------------------------------------------
# Shared HTTP connection pool (keep-alive = lower latency per LLM call)
# ---------------------------------------------------------------------------
_HTTP_SESSION = None

_HTTP_LOCK = threading.Lock()



# =======================================================================
# SECTION: Helpers, run-state nouns, memory and stores
# =======================================================================

# ---------------------------------------------------------------------------
# SystemInfo
# ---------------------------------------------------------------------------
def is_termux():
    return ("com.termux" in os.environ.get("PREFIX", "")
            or os.path.exists("/data/data/com.termux"))

def has_display():
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))

def _read_os_release():
    for p in ("/etc/os-release", "/usr/lib/os-release"):
        if os.path.exists(p):
            try:
                d = {}
                for line in open(p, encoding="utf-8", errors="replace"):
                    if "=" in line:
                        k, v = line.split("=", 1)
                        d[k.strip()] = v.strip().strip('"')
                return d
            except Exception:
                pass
    return {}

def _x11_env():
    env = os.environ.copy()
    if "DISPLAY" in env:
        return env
    for i in range(10):
        if os.path.exists(f"/tmp/.X11-unix/X{i}"):
            env["DISPLAY"] = f":{i}"
            return env
    if is_termux():
        env["DISPLAY"] = ":0"
    return env

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def shlex_quote(s):
    return shlex.quote(s)

def has_tool(name):
    return shutil.which(name) is not None

def atomic_write_text(path, text, mode=None, sync=False):
    """Write ``text`` atomically (temp file + rename).

    ``sync=False`` (default) skips fsync: the rename still guarantees readers
    never see a half-written file, which is the property we actually rely on.
    Hot-path stores (memory, sessions, history, schedules) leave it off and
    fsync only at explicit flush points; settings / API-key writes pass
    ``sync=True`` because losing them loses credentials.
    """
    d = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text or "")
            f.flush()
            if sync:
                try:
                    os.fsync(f.fileno())
                except Exception:
                    pass
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except Exception:
                pass
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except Exception:
                pass

def atomic_write_json(path, data, mode=None, sync=False):
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False),
                      mode=mode, sync=sync)

def redact(text):
    if not text:
        return text
    return re.sub(r"(sk-[A-Za-z0-9_\-]{8,}|ghp_\w{20,}|xoxb-\w{10,}|"
                  r"AKIA[0-9A-Z]{16})", "[REDACTED]", str(text))

def _safe_filename(name):
    return re.sub(r"[^\w\-.]", "_", name) or "agent"

def _sanitize_tool_name(name):
    """Coerce a tool name to the pattern required by OpenAI/Anthropic/Gemini:
    ^[a-zA-Z0-9_-]+$.  Plugins/MCP servers often expose names containing '.',
    '/', or spaces — those are valid internally but rejected by the API."""
    s = re.sub(r"[^a-zA-Z0-9_-]", "_", str(name or ""))
    return s or "tool"

class SystemInfo:
    _cache = None

    @classmethod
    def detect(cls, refresh=False):
        if cls._cache and not refresh:
            return cls._cache

        session = os.environ.get("XDG_SESSION_TYPE", "").lower()
        if not session and os.environ.get("WAYLAND_DISPLAY"):
            session = "wayland"
        if not session and os.environ.get("DISPLAY"):
            session = "x11"

        pkg_mgr = next((p for p in ("apt", "dnf", "pacman", "zypper", "apk",
                                    "pkg", "brew", "nix-env")
                        if shutil.which(p)), "")

        tool_names = ["xdotool", "ydotool", "wmctrl", "swaymsg", "hyprctl",
                      "scrot", "import", "grim", "xclip", "xsel", "wl-copy",
                      "tesseract", "ffmpeg", "termux-api", "termux-notification",
                      "termux-toast", "termux-tts-speak", "termux-clipboard-get",
                      "termux-clipboard-set", "termux-battery-status",
                      "termux-camera-photo", "termux-sms-list", "termux-sensor",
                      "screencap", "bubblewrap", "firejail", "podman", "docker",
                      "git", "node", "npm", "python3"]

        info = {
            "os": platform.system(),
            "release": platform.release(),
            "arch": platform.machine(),
            "distro": _read_os_release().get("PRETTY_NAME", ""),
            "desktop": os.environ.get("XDG_CURRENT_DESKTOP", ""),
            "session": session or "tty",
            "display": os.environ.get("DISPLAY", ""),
            "wayland": os.environ.get("WAYLAND_DISPLAY", ""),
            "termux": is_termux(),
            "android": "ANDROID_ROOT" in os.environ or is_termux(),
            "is_root": (os.geteuid() == 0) if hasattr(os, "geteuid") else False,
            "pkg_mgr": pkg_mgr,
            "tools": {t: bool(shutil.which(t)) for t in tool_names},
        }
        cls._cache = info
        return info

    @classmethod
    def display_short(cls):
        i = cls.detect()
        return (f"{i['distro'] or i['os']} · {i['session']} · "
                f"{i['desktop'] or '-'} · "
                f"{'root' if i['is_root'] else 'user'} · "
                f"{i['pkg_mgr'] or '-'}")

# ---------------------------------------------------------------------------
# Cancel
# ---------------------------------------------------------------------------
class TaskCancelled(Exception):
    pass

class CancelToken:
    def __init__(self):
        self._flag = threading.Event()
        self._procs = []
        self._lock = threading.Lock()

    def cancel(self):
        self._flag.set()
        with self._lock:
            for p in list(self._procs):
                try:
                    if p.poll() is None:
                        try:
                            os.killpg(os.getpgid(p.pid), signal.SIGTERM)
                        except Exception:
                            p.terminate()
                except Exception:
                    pass

    def reset(self):
        self._flag.clear()
        with self._lock:
            self._procs = []

    def is_cancelled(self):
        return self._flag.is_set()

    def check(self):
        if self._flag.is_set():
            raise TaskCancelled()

    def register(self, proc):
        with self._lock:
            self._procs.append(proc)

    def unregister(self, proc):
        with self._lock:
            try:
                self._procs.remove(proc)
            except ValueError:
                pass

# ---------------------------------------------------------------------------
# Perf
# ---------------------------------------------------------------------------
class PerfMonitor:
    def __init__(self, window=200):
        self.window = window
        self.actions = OrderedDict()
        self.llm_calls = 0
        self.llm_ms = 0.0
        self.llm_tokens_in = 0
        self.llm_tokens_out = 0
        self.lock = threading.Lock()

    def record_action(self, name, ms, ok):
        with self.lock:
            dq = self.actions.setdefault(name, [])
            dq.append((time.time(), ms, ok))
            if len(dq) > self.window:
                del dq[: len(dq) - self.window]

    def record_llm(self, ms, tin=0, tout=0):
        with self.lock:
            self.llm_calls += 1
            self.llm_ms += ms
            self.llm_tokens_in += int(tin or 0)
            self.llm_tokens_out += int(tout or 0)

    def summary(self):
        with self.lock:
            rows = []
            for name, dq in self.actions.items():
                if not dq:
                    continue
                total = len(dq)
                ok = sum(1 for _, _, o in dq if o)
                avg = sum(ms for _, ms, _ in dq) / total
                rows.append((name, ok / total, avg, total))
            llm_avg = (self.llm_ms / self.llm_calls) if self.llm_calls else 0
            return {"actions": rows, "llm_calls": self.llm_calls,
                    "llm_avg_ms": llm_avg, "tokens_in": self.llm_tokens_in,
                    "tokens_out": self.llm_tokens_out}

    def reset(self):
        with self.lock:
            self.actions.clear()
            self.llm_calls = 0
            self.llm_ms = 0.0
            self.llm_tokens_in = 0
            self.llm_tokens_out = 0

class DebouncedTicker:
    """One-shot cancellable timer used to coalesce repeated work."""

    __slots__ = ("interval", "_timer", "_lock", "_scheduler")

    def __init__(self, interval=DEBOUNCE_INTERVAL, scheduler=None):
        self.interval = interval
        self._scheduler = scheduler
        self._timer = None
        self._lock = threading.Lock()

    def schedule(self, fn):
        """Arm the timer unless it is already armed.  Returns True if armed."""
        with self._lock:
            if self._timer is not None:
                try:
                    if self._timer.is_alive():
                        return False
                except Exception:
                    pass
            t = threading.Timer(self.interval, self._fire, args=(fn,))
            t.daemon = True
            self._timer = t
        try:
            t.start()
        except Exception:
            with self._lock:
                self._timer = None
            return False
        return True

    def _fire(self, fn):
        with self._lock:
            self._timer = None
        try:
            fn()
        except Exception as e:                       # never kill the timer stack
            logging.warning(f"debounced task failed: {e}")

    def cancel(self):
        with self._lock:
            t, self._timer = self._timer, None
        if t is not None:
            try:
                t.cancel()
            except Exception:
                pass

    def pending(self):
        with self._lock:
            try:
                return self._timer is not None and self._timer.is_alive()
            except Exception:
                return self._timer is not None

class _TriggerShim:
    """Stand-in for the ticker while a _BatchGroup is active."""

    __slots__ = ("_store",)

    def __init__(self, store):
        self._store = store

    def schedule(self, fn):
        grp = getattr(self._store, "_batch_group", None)
        if grp is not None:
            grp.note(self._store)
            return True
        return self._store._ticker.schedule(fn)

    def cancel(self):
        pass

class _BatchGroup:
    """Temporarily suspend per-store timers inside one thread.

    Used by the self-test to prove that a burst of mutations produces a
    single write per store.  Not used on the normal code path, where a
    store with no root is simply left dirty until an explicit flush.
    """

    def __init__(self, store):
        self.store = store
        self._saved = None

    def __enter__(self):
        self._saved = self.store._ticker
        self.store._ticker = _TriggerShim(self.store)
        self.store._batch_group = self
        return self

    def note(self, store):
        return None

    def __exit__(self, *exc):
        self.store._ticker = self._saved
        self.store._batch_group = None
        self.store._flush()
        return False

class _DebouncedWriter:
    """Shared debounce + flush bookkeeping for the JSON stores.

    Subclasses (mixed into the real store classes - the public classes are
    NOT redefined) provide ``_write_now()`` which performs the actual atomic
    write and is always called with ``self.lock`` held.
    """

    #: seconds a dirty store may stay unwritten
    _debounce_interval = DEBOUNCE_INTERVAL
    #: seconds between forced fsyncs of a store that keeps changing
    _sync_every = DEBOUNCE_SYNC_EVERY

    # -- init -------------------------------------------------------------
    def _init_debounce(self, name=None):
        self._dirty = False
        self._batch_group = None
        self._flush_lock = threading.RLock()
        self._ticker = DebouncedTicker(self._debounce_interval)
        self._last_sync = 0.0
        self._name = name or type(self).__name__

    # -- state ------------------------------------------------------------
    def _dirty_flag(self):
        return bool(getattr(self, "_dirty", False))

    def _mark_dirty(self):
        """Record a mutation and arm the coalescing timer."""
        self._dirty = True
        try:
            self._ticker.schedule(self._flush)
        except Exception:
            self._flush()                    # no timer available: write now

    def _flush(self):
        """Synchronously write pending state (called from the timer)."""
        with self._flush_lock:
            if not self._dirty:
                return False
            now = time.time()
            want_sync = (now - self._last_sync) >= self._sync_every
            self._dirty = False
            ok = False
            try:
                lock = getattr(self, "lock", None)
                if lock is not None:
                    with lock:
                        self._write_now(sync=want_sync)
                else:
                    self._write_now(sync=want_sync)
                ok = True
            except Exception as e:
                self._dirty = True                     # retry on next tick
                logging.warning(f"{self._name} flush failed: {e}")
                try:
                    self._ticker.schedule(self._flush)
                except Exception:
                    pass
            if ok and want_sync:
                self._last_sync = now
            return ok

    def flush(self, sync=True):
        """Public: write now.  ``sync`` forces an fsync (exit / user save)."""
        with self._flush_lock:
            if not self._dirty:
                return False
            self._dirty = False
            try:
                lock = getattr(self, "lock", None)
                if lock is not None:
                    with lock:
                        self._write_now(sync=sync)
                else:
                    self._write_now(sync=sync)
                if sync:
                    self._last_sync = time.time()
                return True
            except Exception as e:
                self._dirty = True
                logging.warning(f"{self._name} flush failed: {e}")
                return False

    def close(self):
        """Flush on exit so a debounced write is never lost."""
        try:
            self._ticker.cancel()
        except Exception:
            pass
        return self.flush(sync=True)

    # -- batch group helper ----------------------------------------------
    def _group(self):
        return _BatchGroup(self)

    def _suspend(self):
        """Redirect timer-fired flushes to the active _BatchGroup."""
        return _TriggerShim(self)

# ---------------------------------------------------------------------------
# Memory / history / templates
# ---------------------------------------------------------------------------
class ConversationMemory(_DebouncedWriter):
    MAX_MESSAGES = 60

    def __init__(self, agent_name, max_messages=None):
        self.agent_name = agent_name
        self.max_messages = max_messages or self.MAX_MESSAGES
        self.messages = []
        self.lock = threading.Lock()
        self._init_debounce("ConversationMemory")
        self._load()

    def _path(self):
        os.makedirs(MEMORY_DIR, exist_ok=True)
        return os.path.join(MEMORY_DIR, _safe_filename(self.agent_name) + ".json")

    def _load(self):
        p = self._path()
        if os.path.exists(p):
            try:
                data = json.load(open(p, encoding="utf-8"))
                if isinstance(data, list):
                    self.messages = data[-self.max_messages:]
            except Exception:
                pass

    # -- persistence (B2: coalesced, no fsync on the hot path) -----------
    def _write_now(self, sync=False):
        atomic_write_json(self._path(), self.messages[-self.max_messages:],
                          sync=sync)

    def save(self):
        """Record a mutation; the actual write is debounced to one per 500 ms."""
        self._mark_dirty()

    def save_now(self):
        """Explicit synchronous save (user action / app exit)."""
        self._dirty = True
        return self._flush()

    def add(self, role, content):
        with self.lock:
            self.messages.append({
                "role": role, "content": content or "",
                "ts": datetime.now().isoformat(timespec="seconds")})
            if len(self.messages) > self.max_messages:
                self.messages = self.messages[-self.max_messages:]
        self.save()

    def get_messages(self):
        with self.lock:
            return list(self.messages)

    def clear(self):
        with self.lock:
            self.messages = []
        self.save()

    def count(self):
        with self.lock:
            return len(self.messages)

# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------
class Session:
    """One conversation thread: a named, independent message history."""

    def __init__(self, sid, title="", agent="", created=None, updated=None,
                 messages=None):
        self.id = sid
        self.title = title or "New session"
        self.agent = agent or ""
        self.created = created or datetime.now().isoformat(timespec="seconds")
        self.updated = updated or self.created
        self.messages = list(messages or [])
        self._preview_cache = None
        self._display_cache = None

    def to_dict(self):
        return {"id": self.id, "title": self.title, "agent": self.agent,
                "created": self.created, "updated": self.updated,
                "messages": self.messages[-ConversationMemory.MAX_MESSAGES:]}

    @classmethod
    def from_dict(cls, d):
        return cls(d.get("id", ""), d.get("title", ""), d.get("agent", ""),
                   d.get("created"), d.get("updated"),
                   d.get("messages") or [])

    # -- B6: memoised preview / display ----------------------------------
    def _invalidate_view_cache(self):
        self._preview_cache = None
        self._display_cache = None

    def _preview_key(self):
        # Keyed on message count + updated stamp: any add() changes both.
        return (len(self.messages), self.updated)

    def add(self, role, content):
        self.messages.append({
            "role": role, "content": content or "",
            "ts": datetime.now().isoformat(timespec="seconds")})
        if len(self.messages) > ConversationMemory.MAX_MESSAGES:
            self.messages = self.messages[-ConversationMemory.MAX_MESSAGES:]
        self.updated = datetime.now().isoformat(timespec="seconds")
        self._invalidate_view_cache()

    def preview(self):
        """Memoised: only rescanned when len(messages)/updated changes."""
        if self._preview_cache is not None and \
                self._preview_cache[0] == self._preview_key():
            return self._preview_cache[1]
        text = ""
        for m in reversed(self.messages):
            if m.get("role") == "user" and (m.get("content") or "").strip():
                text = " ".join(str(m["content"]).split())[:48]
                break
        self._preview_cache = (self._preview_key(), text)
        return text

    def display(self):
        """Built from the memoised preview - no message re-iteration."""
        key = (self._preview_key(), self.title)
        if self._display_cache is not None and self._display_cache[0] == key:
            return self._display_cache[1]
        mark = f"{self.title}"
        p = self.preview()
        if p:
            mark += f"  ·  {p}"
        n = len(self.messages)
        if n:
            mark += f"  ({n})"
        self._display_cache = (key, mark)
        return mark

class SessionStore(_DebouncedWriter):
    """Persists sessions to ~/.ai_agents_2027/sessions.json (+ per-session files)."""

    def __init__(self, path=SESSIONS_FILE, sessions_dir=SESSIONS_DIR):
        self.path = path
        self.dir = sessions_dir
        self.sessions = {}
        self.order = []
        self.current_id = ""
        self.lock = threading.RLock()
        self._init_debounce("SessionStore")
        self._load()
        if not self.order:
            self.create(title="Main")

    # -- persistence -------------------------------------------------------
    def _load(self):
        os.makedirs(self.dir, exist_ok=True)
        data = None
        if os.path.exists(self.path):
            try:
                data = json.load(open(self.path, encoding="utf-8"))
            except Exception as e:
                logging.warning(f"sessions load failed: {e}")
        if not isinstance(data, dict):
            data = {}
        self.current_id = data.get("current") or ""
        for d in (data.get("sessions") or []):
            try:
                ses = Session.from_dict(d)
                if not ses.id:
                    continue
                self.sessions[ses.id] = ses
                self.order.append(ses.id)
            except Exception as e:
                logging.warning(f"bad session entry: {e}")
        if self.current_id not in self.sessions:
            self.current_id = self.order[0] if self.order else ""

    def _write_now(self, sync=False):
        payload = {"current": self.current_id,
                   "sessions": [self.sessions[i].to_dict()
                                for i in self.order if i in self.sessions]}
        atomic_write_json(self.path, payload, sync=sync)

    def save(self):
        """Mark dirty; the write is coalesced to at most one per 500 ms.

        Switching sessions only touches memory - no disk write happens until
        a real mutation or the debounce timer fires.
        """
        self._mark_dirty()

    def save_now(self):
        """Explicit synchronous save (user pressed Save / app exit)."""
        self._dirty = True
        return self._flush()

    # -- CRUD --------------------------------------------------------------
    def create(self, title="", agent="", activate=True):
        sid = _safe_filename(
            datetime.now().strftime("s%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6])
        ses = Session(sid, title or "New session", agent)
        with self.lock:
            self.sessions[sid] = ses
            self.order.append(sid)
            if activate or not self.current_id:
                self.current_id = sid
        self.save()
        return ses

    def get(self, sid):
        return self.sessions.get(sid)

    def current(self):
        return self.sessions.get(self.current_id)

    def set_current(self, sid):
        """Switch the active session.

        Updates the in-memory pointer and marks the store dirty; the write
        rides the 500 ms debounce, so rapid switching never hammers the disk.
        """
        if sid in self.sessions:
            self.current_id = sid
            self.save()
            return True
        return False

    def rename(self, sid, title):
        ses = self.sessions.get(sid)
        if not ses:
            return False
        ses.title = (title or "").strip() or "Untitled"
        ses.updated = datetime.now().isoformat(timespec="seconds")
        self.save()
        return True

    def delete(self, sid):
        with self.lock:
            if sid not in self.sessions:
                return False
            self.sessions.pop(sid, None)
            if sid in self.order:
                self.order.remove(sid)
            if self.current_id == sid:
                self.current_id = self.order[0] if self.order else ""
        if not self.order:
            self.create(title="Main")
        self.save()
        return True

    def list(self):
        return [self.sessions[i] for i in self.order if i in self.sessions]

    def clear(self, sid):
        ses = self.sessions.get(sid)
        if not ses:
            return False
        ses.messages = []
        ses.updated = datetime.now().isoformat(timespec="seconds")
        self.save()
        return True

class HistoryStore(_DebouncedWriter):
    MAX = 300

    def __init__(self, path=HISTORY_FILE):
        self.path = path
        self.entries = []
        self.lock = threading.RLock()
        self._init_debounce("HistoryStore")
        self._load()

    def _load(self):
        if os.path.exists(self.path):
            try:
                self.entries = json.load(open(self.path, encoding="utf-8"))[-self.MAX:]
            except Exception:
                pass

    def _write_now(self, sync=False):
        atomic_write_json(self.path, self.entries, sync=sync)
        self._writes = getattr(self, "_writes", 0) + 1

    def save(self):
        self._mark_dirty()

    def add(self, agent, command, success):
        with self.lock:
            self.entries.append({"agent": agent, "command": command,
                                 "success": success,
                                 "ts": datetime.now().isoformat(timespec="seconds")})
            if len(self.entries) > self.MAX:
                self.entries = self.entries[-self.MAX:]
        # B7: no per-entry fsync - a burst of runs collapses into one write.
        self.save()

    def get_recent(self, limit=20):
        return list(reversed(self.entries[-limit:]))

class TemplateStore:
    def __init__(self, path=TEMPLATES_FILE):
        self.path = path
        self.templates = []
        self._load()

    def _load(self):
        if os.path.exists(self.path):
            try:
                self.templates = json.load(open(self.path, encoding="utf-8"))
            except Exception:
                pass
        if not self.templates:
            self.templates = [
                {"name": "Open Firefox and search",
                 "text": "Open Firefox and search for latest Linux news"},
                {"name": "Screenshot and save",
                 "text": "Take a screenshot and save it"},
                {"name": "List open windows",
                 "text": "List all open windows on my desktop"},
                {"name": "Type hello",
                 "text": "Type 'Hello World' into the current window"},
                {"name": "Disk usage",
                 "text": "Run 'df -h' and tell me what's most full"},
                {"name": "Web research",
                 "text": "Search the web for the latest Python 3.13 release notes and summarize the top results"},
            ]
            self.save()

    def save(self):
        try:
            # User-initiated settings write: keep the durability fsync.
            atomic_write_json(self.path, self.templates, sync=True)
        except Exception:
            pass

    def add(self, name, text):
        self.templates.append({"name": name, "text": text})
        self.save()

    def remove(self, idx):
        if 0 <= idx < len(self.templates):
            self.templates.pop(idx)
            self.save()

# ---------------------------------------------------------------------------
# Audit log + capabilities
# ---------------------------------------------------------------------------
class AuditLog:
    """Append-only audit trail written by a single background thread.

    ``write()`` only serialises the record (cheap, lock-protected) and drops
    it on a queue, so a slow/network disk can never stall the agent loop.
    Ordering is preserved because exactly one writer thread drains the queue.
    """
    _lock = threading.Lock()
    _queue = queue.Queue(maxsize=10000)
    _worker = None
    _stopped = False

    @classmethod
    def _ensure_worker(cls):
        if cls._worker is not None and cls._worker.is_alive():
            return
        if cls._stopped:
            return
        t = threading.Thread(target=cls._drain, name="tmex-audit",
                             daemon=True)
        cls._worker = t
        t.start()

    @classmethod
    def _drain(cls):
        buf = []
        last = time.time()
        while True:
            try:
                timeout = 1.0
                try:
                    buf.append(cls._queue.get(timeout=timeout))
                except queue.Empty:
                    pass
                # Drain in batches: one open/write/close per ~256 records or
                # per second, whichever comes first.
                while len(buf) < 256:
                    try:
                        buf.append(cls._queue.get_nowait())
                    except queue.Empty:
                        break
                if buf:
                    cls._flush_buf(buf)
                    buf = []
                    last = time.time()
                elif time.time() - last > 5:
                    last = time.time()
            except Exception as e:            # pragma: no cover - defensive
                logging.warning(f"audit writer: {e}")
                time.sleep(0.5)

    @classmethod
    def _flush_buf(cls, buf):
        if not buf:
            return
        try:
            os.makedirs(os.path.dirname(AUDIT_FILE), exist_ok=True)
            with open(AUDIT_FILE, "a", encoding="utf-8") as f:
                f.write("".join(line + "\n" for line in buf))
        except Exception as e:
            logging.warning(f"audit write failed: {e}")

    @classmethod
    def flush(cls, timeout=2.0):
        """Block until queued records hit the file (used on exit)."""
        deadline = time.time() + timeout
        while not cls._queue.empty() and time.time() < deadline:
            time.sleep(0.01)

    @classmethod
    def write(cls, kind, action, args, ok, note=""):
        try:
            with cls._lock:
                line = json.dumps({
                    "ts": datetime.now().isoformat(timespec="seconds"),
                    "kind": kind, "action": action,
                    "args": redact(json.dumps(args, default=str))[:2000],
                    "ok": bool(ok), "note": redact(note)[:500],
                }, default=str)
            cls._ensure_worker()
            try:
                cls._queue.put_nowait(line)
            except queue.Full:
                # Under extreme pressure keep the trail instead of blocking:
                # drop the oldest queued record.
                try:
                    cls._queue.get_nowait()
                    cls._queue.put_nowait(line)
                except Exception:
                    pass
        except Exception as e:
            logging.warning(f"audit write failed: {e}")

def _memory_save_now(self):
    """Write this memory to disk immediately (user pressed Save / app exit)."""
    self._dirty = True
    return self._flush()
