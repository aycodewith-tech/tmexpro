"""tools.py - tool implementations (files, http, process, web, desktop).
Extracted verbatim from appv2.py. Imports core only."""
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

from core import *  # noqa: F401,F403
import core
# ---------------------------------------------------------------------------
# Explicit private re-exports (star-import skips _names)
# ---------------------------------------------------------------------------
from core import (_BatchGroup, _DebouncedWriter, _HTTP_LOCK, _HTTP_SESSION,  # noqa: F401
                  _OS, _TriggerShim, _memory_save_now, _read_os_release,
                  _safe_filename, _sanitize_tool_name, _x11_env)


# =======================================================================
# SECTION: Tool implementations
# =======================================================================

# ---------------------------------------------------------------------------
# Resilient shell runner
# ---------------------------------------------------------------------------
def _run(cmd, timeout=60, cancel_token=None, cwd=None, env=None,
         shell=False, sandbox=False):
    if not cmd:
        return False, "(empty command)"
    try:
        if isinstance(cmd, str) and not shell:
            argv = shlex.split(cmd)
            use_shell = False
        elif isinstance(cmd, str) and shell:
            argv = cmd
            use_shell = True
        else:
            argv = list(cmd)
            use_shell = False

        if sandbox and has_tool("bwrap") and not use_shell:
            argv = ["bwrap", "--ro-bind", "/", "/",
                    "--dev", "/dev", "--proc", "/proc",
                    "--tmpfs", "/tmp", "--unshare-net",
                    "--die-with-parent", "--"] + argv

        proc = subprocess.Popen(
            argv, shell=use_shell,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True,
            executable="/bin/sh" if use_shell else None,
            start_new_session=True,
            cwd=cwd, env=env or _x11_env())
        if cancel_token:
            cancel_token.register(proc)
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                proc.kill()
            return False, f"Timeout ({timeout}s)"
        finally:
            if cancel_token:
                cancel_token.unregister(proc)
        out = out or ""
        if len(out) > 8000:
            out = out[:4000] + "\n…[truncated]…\n" + out[-4000:]
        return proc.returncode == 0, out
    except FileNotFoundError as e:
        return False, f"not found: {e}"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"

def safe_spawn(argv):
    try:
        if isinstance(argv, str):
            argv = shlex.split(argv)
        subprocess.Popen(list(argv),
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL,
                         start_new_session=True, env=_x11_env())
        return True, "spawned: " + " ".join(shlex_quote(a) for a in argv)
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"

# ---------------------------------------------------------------------------
# Launcher
# ---------------------------------------------------------------------------
class Launcher:
    # Ordered by host OS: macOS / Windows first, then Linux/Unix fallbacks.
    if sys.platform == "darwin":
        OPENERS = ["open"]
    elif os.name == "nt":
        OPENERS = ["explorer"]
    else:
        OPENERS = ["xdg-open", "gio open", "gnome-open", "kde-open5",
                   "termux-open", "mimeopen -n", "rifle", "handlr open"]
    DESKTOP_DIRS = [
        "/usr/share/applications",
        "/usr/local/share/applications",
        os.path.expanduser("~/.local/share/applications"),
        "/var/lib/flatpak/exports/share/applications",
        "/var/lib/snapd/desktop/applications",
    ]
    if is_termux():
        DESKTOP_DIRS.append(os.path.join(
            os.environ.get("PREFIX", ""), "share", "applications"))
    _cache = None
    _cache_time = 0
    # B5: TTL 30 s -> 300 s, stale-while-revalidate, parsed dicts persisted
    # per path so an unchanged .desktop file is never re-parsed.
    CACHE_TTL = 300
    _parsed = {}          # path -> (mtime_ns, size, entry-or-None)
    _refreshing = False
    _refresh_lock = threading.Lock()

    @classmethod
    def discover(cls, refresh=False):
        now = time.time()
        fresh = (cls._cache is not None
                 and now - cls._cache_time < cls.CACHE_TTL)
        if not refresh and fresh:
            return cls._cache
        if not refresh and cls._cache is not None:
            # Stale: hand back what we have and rebuild in the background.
            cls._refresh_async()
            return cls._cache
        entries = cls._scan()
        cls._cache = entries
        cls._cache_time = time.time()
        return entries

    @classmethod
    def _refresh_async(cls):
        with cls._refresh_lock:
            if cls._refreshing:
                return False
            cls._refreshing = True

        def _work():
            try:
                entries = cls._scan()
                cls._cache = entries
                cls._cache_time = time.time()
            except Exception as e:
                logging.warning(f"launcher refresh failed: {e}")
                cls._cache_time = time.time()      # avoid a refresh storm
            finally:
                with cls._refresh_lock:
                    cls._refreshing = False

        t = threading.Thread(target=_work, name="tmex-launcher",
                             daemon=True)
        t.start()
        return True

    @classmethod
    def _scan(cls):
        entries, seen = [], set()
        for d in cls.DESKTOP_DIRS:
            if not os.path.isdir(d):
                continue
            for p in glob.glob(os.path.join(d, "*.desktop")):
                try:
                    st = os.stat(p)
                    key = (st.st_mtime_ns, st.st_size)
                    cached = cls._parsed.get(p)
                    if cached is not None and cached[0] == key:
                        e = cached[1]
                    else:
                        e = cls._parse(p)
                        cls._parsed[p] = (key, e)
                    if not e or e["id"] in seen:
                        continue
                    seen.add(e["id"])
                    entries.append(e)
                except Exception:
                    continue
        return entries

    @classmethod
    def _parse(cls, path):
        data, in_entry = {}, False
        try:
            for line in open(path, encoding="utf-8", errors="replace"):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("[") and line.endswith("]"):
                    in_entry = (line == "[Desktop Entry]")
                    continue
                if not in_entry or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                data[k.strip()] = v.strip()
        except Exception:
            return None
        if data.get("Type") not in (None, "Application"):
            return None
        if data.get("Hidden", "").lower() == "true" or \
           data.get("NoDisplay", "").lower() == "true":
            return None
        if "Exec" not in data:
            return None
        return {"id": os.path.basename(path), "path": path,
                "name": data.get("Name", os.path.basename(path)),
                "exec": data.get("Exec", ""),
                "comment": data.get("Comment", ""),
                "keywords": data.get("Keywords", ""),
                "categories": data.get("Categories", ""),
                "terminal": data.get("Terminal", "false").lower() == "true",
                "try_exec": data.get("TryExec", "")}

    @staticmethod
    def _resolve_exec(exec_line, file_arg=None):
        tokens = re.findall(r'"[^"]*"|\S+', exec_line)
        out = []
        for tok in tokens:
            if tok.startswith('"') and tok.endswith('"'):
                tok = tok[1:-1]
            if tok in ("%f", "%F", "%u", "%U"):
                if file_arg:
                    out.append(file_arg)
                continue
            if tok in ("%i", "%c", "%k", "%d", "%D", "%n", "%N", "%v", "%m"):
                continue
            out.append(tok)
        if file_arg and not any(t in exec_line for t in ("%f", "%F", "%u", "%U")):
            out.append(file_arg)
        return out

    @classmethod
    def find(cls, query):
        if not query:
            return None
        q = query.lower().strip()
        best, best_score = None, -1
        for e in cls.discover():
            name = (e["name"] or "").lower()
            score = -1
            if q == name:
                score = 100
            elif q in name:
                score = 80
            elif name and name in q:
                score = 70
            elif q in (e["keywords"] or "").lower():
                score = 60
            elif q in (e["comment"] or "").lower():
                score = 40
            elif q in (e["categories"] or "").lower():
                score = 30
            elif e["id"].lower().startswith(q):
                score = 50
            if score > best_score:
                best_score, best = score, e
        return best

    @classmethod
    def launch_app(cls, query, file_arg=None):
        if not query:
            return False, "No app specified."
        entry = cls.find(query)
        if entry:
            return cls._launch_entry(entry, file_arg)
        if shutil.which(query.split()[0]):
            return safe_spawn([query] if isinstance(query, str) else query)
        if is_termux():
            return safe_spawn(["termux-open", file_arg or query])
        return cls.open_path(file_arg or query)

    @classmethod
    def _launch_entry(cls, entry, file_arg=None):
        te = entry.get("try_exec", "")
        if te and not shutil.which(te.split()[0]):
            return False, f"TryExec '{te}' missing"
        argv = cls._resolve_exec(entry["exec"], file_arg)
        if not argv:
            return False, f"Empty Exec in {entry['id']}"
        if entry.get("terminal"):
            for term in ("x-terminal-emulator", "xfce4-terminal",
                         "gnome-terminal", "konsole", "xterm"):
                if shutil.which(term):
                    if term in ("gnome-terminal", "xfce4-terminal"):
                        argv = [term, "--"] + argv
                    else:
                        argv = [term, "-e"] + argv
                    break
        ok, msg = safe_spawn(argv)
        return (True, f"Launched {entry['name']}") if ok else (False, msg)

    @classmethod
    def open_path(cls, path):
        """Open a file, folder, or URI with the platform's default handler."""
        if not path:
            return False, "No path/URI."
        path = os.path.expanduser(path)

        # macOS: `open` handles folders, files and URIs uniformly.
        if sys.platform == "darwin":
            if os.path.exists(path) or path.startswith(("http://", "https://")):
                ok, msg = safe_spawn(["open", path])
                if ok:
                    return True, f"opened: {path}"
                return False, f"open failed: {msg}"
            return False, f"Not found: {path}"

        # Windows: explorer for paths, os.startfile for files.
        if os.name == "nt":
            try:
                if os.path.exists(path):
                    if os.path.isdir(path):
                        os.startfile(path)  # noqa: S606
                    else:
                        os.startfile(path)  # noqa: S606
                else:
                    os.startfile(path)  # noqa: S606
                return True, f"opened: {path}"
            except Exception as e:
                return False, f"startfile failed: {e}"

        # Termux / Linux / other Unix
        if os.path.exists(path) or path.startswith(("http://", "https://")):
            errors = []
            for opener in cls.OPENERS:
                exe = opener.split()[0]
                if shutil.which(exe):
                    argv = shlex.split(opener) + [path]
                    ok, msg = safe_spawn(argv)
                    if ok:
                        return True, f"opened via {opener}: {path}"
                    errors.append(f"{opener}: {msg}")
            if is_termux() and os.path.isdir(path):
                ok, msg = safe_spawn(["am", "start", "-a",
                                      "android.intent.action.VIEW",
                                      "-d", f"file://{path}"])
                if ok:
                    return True, f"opened via am: {path}"
                errors.append(f"am: {msg}")
            return False, "No opener worked: " + "; ".join(errors)
        return False, f"Not found: {path}"

    @classmethod
    def launch_file(cls, path, app=None):
        if not path:
            return False, "No file."
        if not os.path.exists(path) and not path.startswith(("http://", "https://")):
            return False, f"Not found: {path}"
        if app:
            entry = cls.find(app)
            if entry:
                return cls._launch_entry(entry, path)
            if shutil.which(app.split()[0]):
                return safe_spawn([app, path])
            return False, f"App '{app}' not found."
        return cls.open_path(path)

    @classmethod
    def list_apps(cls, query="", limit=200):
        q = (query or "").lower().strip()
        entries = cls.discover()
        if not q:
            return entries[:limit]
        out = []
        for e in entries:
            hay = " ".join([e["name"].lower(), e["id"].lower(),
                            e["comment"].lower(), e["keywords"].lower(),
                            e["categories"].lower()])
            if q in hay:
                out.append(e)
                if len(out) >= limit:
                    break
        return out

# ---------------------------------------------------------------------------
# Desktop automation
# ---------------------------------------------------------------------------
class HumanDesktop:
    @staticmethod
    def _session():
        return SystemInfo.detect().get("session", "")

    @staticmethod
    def move_mouse(x, y):
        if has_tool("xdotool"):
            return _run(["xdotool", "mousemove", str(int(x)), str(int(y))])
        if has_tool("ydotool"):
            return _run(["ydotool", "mousemove", "--absolute",
                         "-x", str(int(x)), "-y", str(int(y))])
        return False, "no mouse tool (xdotool/ydotool)"

    @staticmethod
    def click(button=1, x=None, y=None, count=1):
        btn = {1: "1", "left": "1", 2: "3", "right": "3",
               3: "2", "middle": "2"}.get(button, "1")
        if has_tool("xdotool"):
            argv = ["xdotool"]
            if x is not None and y is not None:
                argv += ["mousemove", str(int(x)), str(int(y))]
            argv += ["click", "--repeat", str(int(count)), "--delay", "80", btn]
            return _run(argv)
        if has_tool("ydotool"):
            code = {"1": "0xC0", "2": "0xC1", "3": "0xC2"}.get(btn, "0xC0")
            ok, m = HumanDesktop.move_mouse(x, y) if x is not None else (True, "")
            if not ok:
                return False, m
            for _ in range(int(count)):
                _run(["ydotool", "click", code])
            return True, "clicked"
        return False, "no click tool"

    @staticmethod
    def double_click(x=None, y=None):
        return HumanDesktop.click("left", x, y, count=2)

    @staticmethod
    def right_click(x=None, y=None):
        return HumanDesktop.click("right", x, y)

    @staticmethod
    def scroll(direction="down", amount=3):
        if has_tool("xdotool"):
            btn = {"up": "4", "down": "5", "left": "6", "right": "7"}.get(
                direction, "5")
            return _run(["xdotool", "click", "--repeat", str(int(amount)),
                         "--delay", "40", btn])
        return False, "no scroll tool"

    @staticmethod
    def type_text(text, delay=40):
        if has_tool("xdotool"):
            return _run(["xdotool", "type", "--delay", str(int(delay)), text])
        if has_tool("ydotool"):
            return _run(["ydotool", "type", "--", text])
        if has_tool("termux-clipboard-set") and has_tool("termux-toast"):
            return False, "no typing tool; try clipboard_set + manual paste"
        return False, "no typing tool"

    @staticmethod
    def press_key(combo):
        if has_tool("xdotool"):
            return _run(["xdotool", "key", combo])
        if has_tool("ydotool"):
            return _run(["ydotool", "key", combo])
        return False, "no key tool"

    @staticmethod
    def list_windows():
        if has_tool("wmctrl"):
            ok, out = _run(["wmctrl", "-l"])
            return (out if ok else ""), (None if ok else out)
        if has_tool("swaymsg"):
            ok, out = _run(["swaymsg", "-t", "get_tree", "--raw"])
            return out if ok else "", (None if ok else out)
        return "(no window listing tool)", None

    @staticmethod
    def active_window():
        if has_tool("xdotool"):
            ok, out = _run(["xdotool", "getactivewindow", "getwindowname"])
            return out.strip() if ok else "", (None if ok else out)
        return "", "xdotool missing"

    @staticmethod
    def focus_window(title):
        if has_tool("wmctrl"):
            return _run(["wmctrl", "-a", title])
        return False, "wmctrl missing"

    @staticmethod
    def close_window(title):
        if has_tool("wmctrl"):
            return _run(["wmctrl", "-c", title])
        return False, "wmctrl missing"

    @staticmethod
    def screenshot(path=None):
        path = path or os.path.expanduser(
            f"~/screenshot_{int(time.time())}.png")
        candidates = [
            ("scrot", ["scrot", path]),
            ("grim", ["grim", path]),
            ("import", ["import", "-window", "root", path]),
            ("xfce4-screenshooter",
             ["xfce4-screenshooter", "-f", "-s", path]),
        ]
        for tool, argv in candidates:
            if has_tool(tool):
                ok, out = _run(argv)
                return (path if ok else None), (out if not ok else "saved")
        if has_tool("screencap"):
            ok, out = _run(["screencap", "-p", path])
            return (path if ok else None), (out if not ok else "saved")
        return None, "no screenshot tool"

    @staticmethod
    def read_screen_text():
        if not has_tool("tesseract"):
            title, _ = HumanDesktop.active_window()
            return title or "(OCR unavailable)"
        path = os.path.expanduser(f"~/ocr_{int(time.time())}.png")
        p, _ = HumanDesktop.screenshot(path)
        if not p:
            return "(screenshot failed)"
        ok, out = _run(["tesseract", p, "stdout"])
        try:
            os.remove(p)
        except Exception:
            pass
        return out.strip() if ok else "(OCR failed)"

# ---------------------------------------------------------------------------
# Clipboard / Termux
# ---------------------------------------------------------------------------
class Clipboard:
    @staticmethod
    def get():
        for argv in (["xclip", "-selection", "clipboard", "-o"],
                     ["xsel", "--clipboard", "--output"],
                     ["wl-paste", "-n"],
                     ["termux-clipboard-get"]):
            if has_tool(argv[0]):
                ok, out = _run(argv)
                if ok:
                    return out.strip()[:100000]
        return ""

    @staticmethod
    def set(text):
        for argv in (["xclip", "-selection", "clipboard"],
                     ["xsel", "--clipboard", "--input"],
                     ["wl-copy"],
                     ["termux-clipboard-set"]):
            if has_tool(argv[0]):
                try:
                    p = subprocess.Popen(argv, stdin=subprocess.PIPE,
                                         text=True, env=_x11_env())
                    p.communicate(text or "")
                    if p.returncode == 0:
                        return True, f"copied via {argv[0]}"
                except Exception:
                    continue
        return False, "no clipboard tool"

class TermuxBridge:
    @staticmethod
    def notify(title, text, priority="default"):
        if has_tool("termux-notification"):
            return _run(["termux-notification", "--title", title or "AI Agent",
                         "--content", text or "", "--priority", priority])
        if has_tool("notify-send"):
            return _run(["notify-send", title or "AI Agent", text or ""])
        return False, "no notification tool"

    @staticmethod
    def toast(text):
        if has_tool("termux-toast"):
            return _run(["termux-toast", text or ""])
        return False, "termux-toast missing"

    @staticmethod
    def tts(text):
        if has_tool("termux-tts-speak"):
            return _run(["termux-tts-speak", text or ""])
        if has_tool("espeak"):
            return _run(["espeak", text or ""])
        return False, "no TTS tool"

# ---------------------------------------------------------------------------
# File / HTTP / Process / Asserts
# ---------------------------------------------------------------------------
class FileTools:
    MAX_READ = 200_000

    @staticmethod
    def read_file(path, max_bytes=MAX_READ):
        try:
            p = os.path.expanduser(path)
            size = os.path.getsize(p)
            with open(p, encoding="utf-8", errors="replace") as f:
                data = f.read(max_bytes)
            if size > max_bytes:
                data += f"\n…[truncated at {max_bytes}]…"
            return True, data
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    @staticmethod
    def write_file(path, content, make_dirs=True):
        try:
            p = os.path.expanduser(path)
            if make_dirs:
                os.makedirs(os.path.dirname(os.path.abspath(p)) or ".",
                            exist_ok=True)
            atomic_write_text(p, content or "")
            return True, f"wrote {len((content or '').encode())} bytes to {p}"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    @staticmethod
    def patch_file(path, old, new, count=1):
        try:
            p = os.path.expanduser(path)
            data = open(p, encoding="utf-8").read()
            if old not in data:
                return False, "old block not found"
            updated = data.replace(old, new, count)
            atomic_write_text(p, updated)
            return True, f"patched {p} ({count}×)"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    @staticmethod
    def list_dir(path=".", recursive=False):
        try:
            p = os.path.expanduser(path)
            if recursive:
                out = []
                for root, _, files in os.walk(p):
                    for f in files:
                        out.append(os.path.join(root, f))
                return True, "\n".join(out[:2000])
            return True, "\n".join(sorted(os.listdir(p)))
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    @staticmethod
    def search_files(path, pattern, glob_pat="*", max_results=200):
        try:
            p = os.path.expanduser(path)
            rx = re.compile(pattern)
            hits = []
            for root, _, files in os.walk(p):
                for f in files:
                    if not glob.fnmatch.fnmatch(f, glob_pat):
                        continue
                    fp = os.path.join(root, f)
                    try:
                        for i, line in enumerate(
                                open(fp, encoding="utf-8", errors="replace"), 1):
                            if rx.search(line):
                                hits.append(f"{fp}:{i}: {line.rstrip()}")
                                if len(hits) >= max_results:
                                    return True, "\n".join(hits)
                    except Exception:
                        continue
            return True, "\n".join(hits) or "(no matches)"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

class HttpTools:
    @staticmethod
    def request(method, url, headers=None, params=None, data=None,
                json_body=None, timeout=30, max_preview=4000):
        if not REQUESTS_AVAILABLE:
            return False, "'requests' not installed"
        try:
            r = requests.request(method.upper(), url, headers=headers,
                                 params=params, data=data, json=json_body,
                                 timeout=timeout)
            body = r.text or ""
            if len(body) > max_preview:
                body = body[:max_preview] + "\n…[truncated]…"
            return True, f"HTTP {r.status_code}\n{body}"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

class ProcessTools:
    @staticmethod
    def list_procs(pattern="", limit=200):
        ok, out = _run(["ps", "-eo", "pid,comm,args"], timeout=10)
        if not ok:
            return False, out
        rx = re.compile(pattern, re.I) if pattern else None
        lines = []
        for line in out.splitlines():
            if rx and not rx.search(line):
                continue
            lines.append(line)
            if len(lines) >= limit:
                break
        return True, "\n".join(lines)

    @staticmethod
    def check_port(host, port, timeout=2.0):
        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                return True, f"{host}:{port} open"
        except Exception as e:
            return False, f"{host}:{port} closed: {type(e).__name__}"

    @staticmethod
    def kill_proc(pid, force=False):
        try:
            sig = signal.SIGKILL if force else signal.SIGTERM
            os.kill(int(pid), sig)
            return True, f"sent {sig.name} to pid {pid}"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

class Asserts:
    @staticmethod
    def assert_file(path, exists=True, contains=None, regex=None, min_size=None):
        p = os.path.expanduser(path)
        if exists and not os.path.exists(p):
            return False, f"file missing: {p}"
        if not exists and os.path.exists(p):
            return False, f"file unexpectedly exists: {p}"
        if not os.path.exists(p):
            return True, f"file absent as expected: {p}"
        if min_size is not None and os.path.getsize(p) < int(min_size):
            return False, f"file smaller than {min_size}: {p}"
        if contains is not None or regex is not None:
            data = open(p, encoding="utf-8", errors="replace").read()
            if contains is not None and contains not in data:
                return False, f"does not contain: {contains!r}"
            if regex is not None and not re.search(regex, data):
                return False, f"regex not matched: {regex}"
        return True, f"assert_file ok: {p}"

    @staticmethod
    def assert_cmd(command, expect_exit=0, contains=None, timeout=30,
                   cancel_token=None):
        ok, out = _run(command, timeout=timeout, shell=True,
                       cancel_token=cancel_token)
        if expect_exit is not None and (ok != (expect_exit == 0)):
            return False, f"exit mismatch (want {expect_exit}):\n{out[:400]}"
        if contains is not None and contains not in out:
            return False, f"output missing {contains!r}:\n{out[:400]}"
        return True, "assert_cmd ok"

    @staticmethod
    def assert_window(title_substr):
        out, _ = HumanDesktop.list_windows()
        ok = title_substr.lower() in (out or "").lower()
        return ok, f"window '{title_substr}': {'found' if ok else 'not found'}"

    @staticmethod
    def assert_http(url, expect_status=200, contains=None, timeout=20):
        if not REQUESTS_AVAILABLE:
            return False, "requests missing"
        try:
            r = http_get(url, timeout=timeout)
            if r.status_code != int(expect_status):
                return False, f"status {r.status_code} != {expect_status}"
            if contains is not None and contains not in (r.text or ""):
                return False, f"body missing {contains!r}"
            return True, f"HTTP {r.status_code} ok"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

# ---------------------------------------------------------------------------
# Web tools
# ---------------------------------------------------------------------------
class WebTools:
    UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

    @staticmethod
    def _resolve_ddg_href(href):
        if not href:
            return ""
        if href.startswith("//duckduckgo.com/l/"):
            qs = parse_qs(urlparse("https:" + href).query)
            return qs.get("uddg", [href])[0]
        if href.startswith("/l/"):
            qs = parse_qs(urlparse("https://duckduckgo.com" + href).query)
            return qs.get("uddg", [href])[0]
        return href

    @staticmethod
    def search(query, max_results=8):
        if not REQUESTS_AVAILABLE:
            return False, "'requests' not installed"
        if not query:
            return False, "empty query"
        try:
            r = http_post("https://html.duckduckgo.com/html/",
                              data={"q": query}, timeout=20,
                              headers={"User-Agent": WebTools.UA})
            r.raise_for_status()
            html = r.text
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"
        results = WebTools._parse_ddg(html, max_results)
        if not results:
            return True, "(no results)"
        out = []
        for i, item in enumerate(results, 1):
            out.append(f"{i}. {item['title']}\n   {item['url']}\n"
                       f"   {item['snippet'][:200]}")
        return True, "\n".join(out)

    @staticmethod
    def _parse_ddg(html, max_results):
        results = []
        if BS4_AVAILABLE:
            try:
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(html, "html.parser")
                for res in soup.select(".result, .web-result"):
                    a = res.select_one(".result__a, a.result__a")
                    if not a:
                        continue
                    url = WebTools._resolve_ddg_href(a.get("href", ""))
                    sn = res.select_one(".result__snippet")
                    results.append({
                        "title": a.get_text(strip=True),
                        "url": url,
                        "snippet": sn.get_text(strip=True) if sn else ""})
                    if len(results) >= max_results:
                        break
                if results:
                    return results
            except Exception:
                pass
        for m in re.finditer(
                r'<a[^>]+class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                html, re.S):
            url = WebTools._resolve_ddg_href(html_mod.unescape(m.group(1)))
            title = re.sub(r"<[^>]+>", "", m.group(2)).strip()
            results.append({"title": title, "url": url, "snippet": ""})
            if len(results) >= max_results:
                break
        return results

    @staticmethod
    def fetch(url, extract_links=True, max_chars=8000):
        if not REQUESTS_AVAILABLE:
            return False, "'requests' not installed"
        if not url:
            return False, "empty url"
        try:
            r = http_get(url, timeout=25,
                             headers={"User-Agent": WebTools.UA})
            r.raise_for_status()
            html = r.text
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"
        text, links = WebTools._html_to_text(html)
        if len(text) > max_chars:
            text = text[:max_chars] + f"\n…[truncated at {max_chars}]…"
        out = f"# {url}\n\n{text}"
        if extract_links and links:
            out += "\n\n## Links\n"
            for i, (ltxt, lurl) in enumerate(links[:50], 1):
                out += f"{i}. [{ltxt[:80]}]({lurl})\n"
        return True, out

    @staticmethod
    def _html_to_text(html):
        if BS4_AVAILABLE:
            try:
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(html, "html.parser")
                for tag in soup(["script", "style", "nav", "footer", "header",
                                 "aside", "noscript", "iframe", "form"]):
                    tag.decompose()
                parts = []
                for el in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6",
                                         "p", "li", "pre", "blockquote"]):
                    t = el.get_text(" ", strip=True)
                    if not t:
                        continue
                    n = el.name
                    if n.startswith("h"):
                        parts.append("#" * int(n[1]) + " " + t)
                    elif n == "li":
                        parts.append("- " + t)
                    elif n == "pre":
                        parts.append("```\n" + t + "\n```")
                    elif n == "blockquote":
                        parts.append("> " + t)
                    else:
                        parts.append(t)
                text = "\n\n".join(parts)
                links = []
                for a in soup.find_all("a", href=True):
                    txt = a.get_text(strip=True)
                    h = a["href"]
                    if txt and h.startswith(("http://", "https://", "/")):
                        links.append((txt, h))
                return html_mod.unescape(text), links
            except Exception:
                pass
        s = re.sub(r"<(script|style|nav|footer|header|aside|noscript)[^>]*>.*?</\1>",
                   "", html, flags=re.S | re.I)
        s = re.sub(r"<h([1-6])[^>]*>(.*?)</h\1>",
                   lambda m: "\n" + "#" * int(m.group(1)) + " "
                             + re.sub(r"<[^>]+>", "", m.group(2)),
                   s, flags=re.S | re.I)
        s = re.sub(r"<li[^>]*>", "\n- ", s, flags=re.I)
        s = re.sub(r"<p[^>]*>", "\n\n", s, flags=re.I)
        s = re.sub(r"<[^>]+>", " ", s)
        s = html_mod.unescape(s)
        s = re.sub(r"[ \t]+", " ", s)
        s = re.sub(r"\n{3,}", "\n\n", s)
        links = []
        for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
                             html, re.S | re.I):
            txt = re.sub(r"<[^>]+>", "", m.group(2)).strip()
            if txt:
                links.append((txt, m.group(1)))
        return s.strip(), links

# ---------------------------------------------------------------------------
# Optional headless browser (playwright)
# ---------------------------------------------------------------------------
class BrowserSession:
    _page = None
    _pw = None
    _browser = None
    _ctx = None

    @classmethod
    def available(cls):
        try:
            import playwright.sync_api  # noqa
            return True
        except ImportError:
            return False

    @classmethod
    def _ensure(cls):
        if cls._page is not None:
            return cls._page
        if not cls.available():
            return None
        try:
            from playwright.sync_api import sync_playwright
            cls._pw = sync_playwright().start()
            cls._browser = cls._pw.chromium.launch(headless=True)
            cls._ctx = cls._browser.new_context(user_agent=WebTools.UA)
            cls._page = cls._ctx.new_page()
            return cls._page
        except Exception as e:
            logging.warning(f"browser start failed: {e}")
            cls.close()
            return None

    @classmethod
    def action(cls, action, **kwargs):
        page = cls._ensure()
        if page is None:
            return False, ("playwright not installed "
                           "(pip install playwright && playwright install chromium)")
        try:
            if action == "goto":
                url = kwargs.get("url", "")
                if not url:
                    return False, "url required"
                page.goto(url, timeout=30000)
                return True, f"navigated to {url}"
            if action == "click_selector":
                sel = kwargs.get("selector", "")
                page.click(sel, timeout=10000)
                return True, f"clicked {sel}"
            if action == "fill_selector":
                sel = kwargs.get("selector", "")
                val = kwargs.get("value", "")
                page.fill(sel, val)
                return True, f"filled {sel}"
            if action == "press":
                sel = kwargs.get("selector", "body")
                key = kwargs.get("key", "")
                page.press(sel, key)
                return True, f"pressed {key}"
            if action == "wait_for":
                sel = kwargs.get("selector", "")
                page.wait_for_selector(sel, timeout=10000)
                return True, f"waited for {sel}"
            if action == "get_text":
                sel = kwargs.get("selector", "body")
                return True, page.inner_text(sel)[:8000]
            if action == "get_links":
                items = page.eval_on_selector_all(
                    "a[href]",
                    "els => els.map(e => ({t: (e.innerText||'').trim(), h: e.href}))")
                return True, "\n".join(
                    f"[{it['t'][:80]}]({it['h']})" for it in items[:50])
            if action == "screenshot":
                path = kwargs.get("path") or os.path.expanduser(
                    f"~/browser_{int(time.time())}.png")
                page.screenshot(path=path)
                return True, f"saved: {path}"
            return False, f"unknown browser_action: {action}"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    @classmethod
    def close(cls):
        try:
            if cls._ctx:
                cls._ctx.close()
        except Exception:
            pass
        try:
            if cls._browser:
                cls._browser.close()
        except Exception:
            pass
        try:
            if cls._pw:
                cls._pw.stop()
        except Exception:
            pass
        cls._page = cls._browser = cls._pw = cls._ctx = None

def _encode_image_for_vision(image_bytes, max_width=1024):
    """Resize + encode an image for sending to a vision model.

    Returns (base64_string, mime_type). Raises ValueError on failure.
    Uses PIL when available; otherwise returns the raw bytes if small enough.
    """
    if not image_bytes:
        raise ValueError("empty image data")

    if PIL_AVAILABLE:
        try:
            import io
            img = _PILImage.open(io.BytesIO(image_bytes))
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            if img.width > max_width:
                ratio = max_width / img.width
                new_h = max(1, int(img.height * ratio))
                img = img.resize((max_width, new_h), _PILImage.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            png_bytes = buf.getvalue()
            if len(png_bytes) <= 1_000_000:
                return (base64.b64encode(png_bytes).decode("ascii"),
                        "image/png")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85, optimize=True)
            return (base64.b64encode(buf.getvalue()).decode("ascii"),
                    "image/jpeg")
        except Exception as e:
            raise ValueError(f"Failed to encode image: {e}")

    # No PIL — send raw if small enough
    if len(image_bytes) > 1_500_000:
        raise ValueError(
            "Image too large and Pillow not installed. "
            "Run: pip install Pillow")
    return base64.b64encode(image_bytes).decode("ascii"), "image/png"

def _model_supports_vision(provider, model):
    """True if the model can accept image input."""
    if not provider or not model:
        return False
    return model in PROVIDER_META.get(provider, {}).get("vision_models", [])

def http_session():
    """A single pooled requests.Session for all outbound HTTP.

    Reusing connections removes a full TLS handshake (~100-300 ms) from
    every model turn, which is the cheapest real speed-up available here.
    """
    global _HTTP_SESSION
    if not REQUESTS_AVAILABLE:
        return None
    if _HTTP_SESSION is None:
        with _HTTP_LOCK:
            if _HTTP_SESSION is None:
                try:
                    s = requests.Session()
                    ad = requests.adapters.HTTPAdapter(
                        pool_connections=10, pool_maxsize=24, max_retries=0)
                    s.mount("https://", ad)
                    s.mount("http://", ad)
                    s.headers.update({"User-Agent":
                                      f"AIAgentManager/{VERSION}"})
                    _HTTP_SESSION = s
                except Exception:
                    return None
    return _HTTP_SESSION

def http_post(url, **kw):
    s = http_session()
    return s.post(url, **kw) if s is not None else requests.post(url, **kw)

def http_get(url, **kw):
    s = http_session()
    return s.get(url, **kw) if s is not None else requests.get(url, **kw)
