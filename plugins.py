"""plugins.py - plugin system, MCP client/manager, realtime server.
Extracted verbatim from appv2.py. Imports core + tools."""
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

from tools import *  # noqa: F401,F403
import tools
from tools import (_encode_image_for_vision, _model_supports_vision,  # noqa: F401
                   _run)


# =======================================================================
# SECTION: Plugins / MCP / realtime
# =======================================================================

# ---------------------------------------------------------------------------
# Plugins
# ---------------------------------------------------------------------------
class Plugin:
    """Base class for TMEX plugins.

    Subclass this and set:
        name         short tool name (must be unique)
        description  what the tool does (shown to the model)
        schema       JSON Schema for the arguments
        run(args)    -> (ok: bool, result: str|dict)

    A plugin module may instead expose a module-level ``register()`` function
    returning a list of tool objects, or define classes with ``name`` and
    ``run`` attributes (duck typing). All three styles are supported.
    """
    name = ""
    description = ""
    schema = {"type": "object", "properties": {}, "required": []}
    capabilities = "read"

    def run(self, args):
        return False, "not implemented"

class _ToolAdapter:
    """Normalises any plugin-ish object into .name/.description/.schema/.run."""

    def __init__(self, obj, tool_meta=None):
        self._obj = obj
        self._meta = tool_meta or {}
        self.name = self._meta.get("name") or getattr(obj, "name", "") or ""
        self.description = (self._meta.get("description")
                            or getattr(obj, "description", ""))
        self.schema = (self._meta.get("schema")
                       or self._meta.get("parameters")
                       or getattr(obj, "schema", None)
                       or {"type": "object", "properties": {}, "required": []})

    def run(self, args):
        fn = getattr(self._obj, "run", None)
        if callable(fn):
            return fn(args or {})
        fn = getattr(self._obj, "execute", None)
        if callable(fn):
            return fn(args or {})
        # module-level registry objects that map arg->callable
        if callable(self._obj):
            return self._obj(args or {})
        return False, f"plugin '{self.name}' has no run() method"

class _DictTool:
    """Wraps a dict-style tool definition ({"name","run"} or {"func"})."""

    def __init__(self, meta):
        self._meta = meta

    def run(self, args):
        fn = self._meta.get("run") or self._meta.get("func")
        if callable(fn):
            return fn(args or {})
        return False, "no run function in tool definition"

class _MethodTool:
    """Dispatches to a named method on a multi-tool plugin instance."""

    def __init__(self, inst, method):
        self._inst = inst
        self._method = method

    def run(self, args):
        fn = getattr(self._inst, self._method, None)
        if callable(fn):
            return fn(args or {})
        return False, f"plugin method '{self._method}' not found"

class PluginManager:
    """Discovers and loads plugin modules from one or more directories."""

    def __init__(self, dirs=None):
        self.dirs = dirs or [PLUGIN_DIR]
        self.by_name = {}          # sanitized_name -> adapter
        self.name_map = {}         # sanitized_name -> original name (diagnostics)
        self.errors = []
        self.ready = False
        self._load_lock = threading.RLock()
        self.load_all()

    def load_all_async(self, on_ready=None):
        """B3: discover plugins off the startup critical path.

        Returns immediately with an empty registry; ``ready`` flips to True
        (and ``on_ready`` runs on the worker thread) when discovery finishes.
        Callers that touch Tk from ``on_ready`` must marshal to the GUI thread.
        """
        def _work():
            try:
                self.load_all()
            except Exception as e:
                logging.warning(f"plugin async load failed: {e}")
            finally:
                self.ready = True
                if on_ready is not None:
                    try:
                        on_ready(self)
                    except Exception as e:
                        logging.warning(f"plugin ready callback failed: {e}")

        t = threading.Thread(target=_work, name="tmex-plugins", daemon=True)
        t.start()
        return t

    def load_all(self):
        with self._load_lock:
            by_name, name_map, errors = {}, {}, []
            for d in self.dirs:
                if not os.path.isdir(d):
                    errors.append(f"missing dir: {d}")
                    continue
                for f in sorted(os.listdir(d)):
                    if not f.endswith(".py") or f.startswith("_"):
                        continue
                    try:
                        self._load_into(by_name, name_map, os.path.join(d, f))
                    except Exception as e:
                        msg = f"{f}: {type(e).__name__}: {e}"
                        errors.append(msg)
                        logging.warning(f"plugin load failed {msg}")
            # Publish atomically so a partially-filled registry is never seen.
            self.by_name = by_name
            self.name_map = name_map
            self.errors = errors
        self.ready = True
        logging.info(f"plugins loaded: {sorted(self.by_name)}")
        for e in self.errors:
            logging.warning(f"plugin issue: {e}")
        return self.by_name

    def _register(self, name, adapter, into=None, name_map=None):
        if not name:
            return
        by_name = self.by_name if into is None else into
        nmap = self.name_map if name_map is None else name_map
        original = name
        sanitized = _sanitize_tool_name(name)
        base, i = sanitized, 1
        while sanitized in by_name:           # avoid collisions after sanitizing
            sanitized = f"{base}_{i}"
            i += 1
        by_name[sanitized] = adapter
        nmap[sanitized] = original

    def _load_into(self, by_name, name_map, path):
        """Parse one plugin file into the given accumulator dicts.

        Discovery is accumulated off to the side and published in one go, so
        the GUI never observes a half-registered plugin during async load.
        """
        saved_by, saved_map = self.by_name, self.name_map
        self.by_name, self.name_map = by_name, name_map
        try:
            self._load(path)
        finally:
            self.by_name, self.name_map = saved_by, saved_map

    def _load(self, path):
        import importlib.util
        import inspect
        modname = f"ai_agents_plugin_{_safe_filename(path)}"
        spec = importlib.util.spec_from_file_location(modname, path)
        if spec is None or spec.loader is None:
            raise ImportError("cannot create module spec")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[modname] = mod
        spec.loader.exec_module(mod)

        registered_any = False

        # Style 1: module-level register() -> list of tool objects/dicts
        reg = getattr(mod, "register", None)
        if callable(reg):
            try:
                items = reg() or []
                for it in items:
                    if isinstance(it, dict):
                        name = it.get("name", "")
                        self._register(name, _ToolAdapter(
                            _DictTool(it), it))
                    else:
                        self._register(getattr(it, "name", ""),
                                       _ToolAdapter(it))
                    registered_any = True
            except Exception as e:
                logging.warning(f"{os.path.basename(path)} register() failed: {e}")

        # Style 2: module-level TOOLS list of dicts
        tools = getattr(mod, "TOOLS", None)
        if isinstance(tools, (list, tuple)):
            for t in tools:
                if isinstance(t, dict) and t.get("name"):
                    self._register(t["name"], _ToolAdapter(
                        _DictTool(t), t))
                    registered_any = True

        # Style 3: classes (Plugin subclasses OR duck-typed)
        for _, obj in inspect.getmembers(mod, inspect.isclass):
            if obj.__module__ != mod.__name__:
                continue
            if obj is Plugin:
                continue
            has_run = callable(getattr(obj, "run", None)) or \
                callable(getattr(obj, "execute", None))
            if not has_run:
                continue
            try:
                inst = obj()
            except Exception as e:
                logging.warning(
                    f"{os.path.basename(path)}: cannot instantiate "
                    f"{obj.__name__}: {e}")
                continue
            # A class may expose multiple tools via a .tools list
            tl = getattr(inst, "tools", None)
            if isinstance(tl, (list, tuple)) and tl:
                for meta in tl:
                    if not isinstance(meta, dict):
                        continue
                    tname = meta.get("name", "")
                    if not tname:
                        continue
                    adapter = _ToolAdapter(
                        _MethodTool(inst, meta.get("_method", tname)),
                        {"name": tname,
                         "description": meta.get("description", ""),
                         "schema": meta.get("schema")
                         or meta.get("parameters") or inst.schema})
                    self._register(tname, adapter)
                    registered_any = True
            else:
                name = getattr(inst, "name", "") or obj.__name__
                self._register(name, _ToolAdapter(inst))
                registered_any = True

        if not registered_any:
            raise ValueError(
                "no plugins found (need a Plugin subclass, register(), "
                "TOOLS list, or a class with run())")

    def tool_schemas(self):
        return [{"name": sanitized,
                 "description": adapter.description,
                 "parameters": adapter.schema}
                for sanitized, adapter in self.by_name.items()]

    def call(self, name, args):
        p = self.by_name.get(name)
        if not p:
            return False, f"plugin '{name}' not registered"
        try:
            res = p.run(args or {})
            if isinstance(res, tuple) and len(res) == 2:
                return res
            return True, res
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

# ---------------------------------------------------------------------------
# MCP client (stdio)
# ---------------------------------------------------------------------------
class MCPClient:
    def __init__(self, name, command, args=None, env=None):
        self.name = name
        self.command = command
        self.args = args or []
        self.env = env or {}
        self._proc = None
        self._id = 0
        self._lock = threading.Lock()
        self._tools = []

    def _start(self):
        if self._proc and self._proc.poll() is None:
            return
        env = os.environ.copy()
        env.update({k: str(v) for k, v in self.env.items()})
        self._proc = subprocess.Popen(
            [self.command] + self.args,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, env=env,
            bufsize=1, start_new_session=True)

    def _rpc(self, method, params=None, timeout=30):
        """Send a JSON-RPC request and wait at most ``timeout`` seconds.

        ``readline()`` is a blocking read: on a server that accepts the
        connection but never answers (a hung MCP process, a wrapper that
        sleeps), the old code blocked forever and ``deadline`` was never
        reached.  A short select() makes the documented timeout real, which
        is what lets an unreachable server degrade gracefully instead of
        freezing startup or a worker thread.
        """
        with self._lock:
            self._start()
            if self._proc is None or self._proc.stdin is None:
                return None, "server unavailable"
            self._id += 1
            rid = self._id
            req = {"jsonrpc": "2.0", "id": rid, "method": method,
                   "params": params or {}}
            try:
                self._proc.stdin.write(json.dumps(req) + "\n")
                self._proc.stdin.flush()
            except Exception as e:
                return None, f"write failed: {e}"
            deadline = time.time() + timeout
            fd = None
            try:
                fd = self._proc.stdout.fileno()
            except Exception:
                fd = None
            while time.time() < deadline:
                if fd is not None:
                    try:
                        import select
                        ready, _, _ = select.select(
                            [fd], [], [], max(0.0, deadline - time.time()))
                        if not ready:
                            break            # timeout, not "keep waiting"
                    except Exception:
                        fd = None            # select unsupported: fall back
                line = self._proc.stdout.readline()
                if not line:
                    return None, "server closed"
                try:
                    resp = json.loads(line)
                except Exception:
                    continue
                if resp.get("id") == rid:
                    if "error" in resp:
                        return None, json.dumps(resp["error"])
                    return resp.get("result"), None
            return None, "timeout"

    def initialize(self):
        # Short handshake budget: a server that cannot answer in 10 s is
        # treated as unavailable so it never stalls a run or the UI.
        return self._rpc("initialize", {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "ai-agent-manager", "version": VERSION}},
            timeout=10)

    def list_tools(self):
        res, err = self._rpc("tools/list", timeout=10)
        if err:
            return []
        self._tools = res.get("tools", []) if res else []
        return self._tools

    def call_tool(self, name, arguments):
        res, err = self._rpc("tools/call",
                             {"name": name, "arguments": arguments or {}})
        if err:
            return False, err
        try:
            content = res.get("content", [])
            if isinstance(content, list):
                parts = [c.get("text", "") if isinstance(c, dict) else str(c)
                         for c in content]
                return True, "\n".join(parts) or json.dumps(res)
            return True, json.dumps(res)
        except Exception:
            return True, json.dumps(res)

    def close(self):
        try:
            if self._proc and self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=2)
                except Exception:
                    self._proc.kill()
        except Exception:
            pass

class MCPManager:
    def __init__(self, config_path=MCP_CONFIG):
        self.config_path = config_path
        self.clients = {}
        self._tool_index = {}     # sanitized_name -> (client, orig_tool, meta)
        self._orig_names = {}     # sanitized_name -> original prefixed (diagnostics)
        self.ready = False
        self._starting = False
        self._lock = threading.RLock()
        self.load()

    def load_async(self, on_ready=None):
        """B3: connect to MCP servers without blocking startup.

        An unreachable server can hold the old code hostage for its whole
        handshake timeout; doing it on a daemon thread means the window is
        up in <500 ms and tools simply appear when (if) the server answers.
        Each client enforces its own timeout, so this always terminates.
        """
        def _work():
            try:
                self.load()
            except Exception as e:
                logging.warning(f"MCP async load failed: {e}")
            finally:
                self.ready = True
                if on_ready is not None:
                    try:
                        on_ready(self)
                    except Exception as e:
                        logging.warning(f"MCP ready callback failed: {e}")

        t = threading.Thread(target=_work, name="tmex-mcp", daemon=True)
        t.start()
        return t

    def load(self):
        """Synchronous load.  When called from the background loader this
        exits immediately: ``tools_ready()`` only reports True once the
        servers have actually connected (or failed), never mid-handshake."""
        if not os.path.exists(self.config_path):
            self.ready = True
            return
        try:
            cfg = json.load(open(self.config_path, encoding="utf-8"))
        except Exception as e:
            logging.warning(f"MCP config failed: {e}")
            self.ready = True
            return
        self._starting = True
        index, orig_names, clients = {}, {}, {}
        for name, spec in (cfg.get("mcpServers") or {}).items():
            if not isinstance(spec, dict):
                continue
            if os.environ.get("TMEX_FAST_START"):
                # Skip servers whose executable is missing instead of
                # waiting for a handshake timeout on a doomed connection.
                exe = spec.get("command", "")
                if exe and not (has_tool(exe) or os.path.isabs(exe)
                                and os.path.exists(exe)):
                    logging.info(f"MCP server '{name}' skipped (no {exe})")
                    continue
            try:
                client = MCPClient(name, spec.get("command", ""),
                                   spec.get("args", []),
                                   spec.get("env", {}))
                client.initialize()
                tools = client.list_tools()
                clients[name] = client
                for t in tools:
                    original = f"{name}.{t.get('name', '')}"
                    sanitized = _sanitize_tool_name(original)
                    base, i = sanitized, 1
                    while sanitized in index:
                        sanitized = f"{base}_{i}"
                        i += 1
                    index[sanitized] = (client, t.get("name", ""), t)
                    orig_names[sanitized] = original
            except Exception as e:
                logging.warning(f"MCP start failed for {name}: {e}")
        with self._lock:
            self.clients.update(clients)
            self._tool_index.update(index)
            self._orig_names.update(orig_names)
            self._starting = False
        self.ready = True
        logging.info(f"MCP ready: {len(clients)} server(s), "
                     f"{len(index)} tool(s)")

    def is_ready(self):
        """True once discovery finished (not merely started)."""
        return bool(self.ready) and not self._starting

    def tool_schemas(self):
        out = []
        with self._lock:
            items = list(self._tool_index.items())
        for prefixed, (_, orig, meta) in items:
            schema = meta.get("inputSchema") or {"type": "object",
                                                  "properties": {},
                                                  "required": []}
            out.append({"name": prefixed,
                        "description": meta.get("description", ""),
                        "parameters": schema})
        return out

    def call(self, prefixed, args):
        with self._lock:
            entry = self._tool_index.get(prefixed)
        if not entry:
            return False, f"MCP tool '{prefixed}' unknown"
        client, orig, _ = entry
        return client.call_tool(orig, args)

    def close(self):
        for c in self.clients.values():
            c.close()

# ---------------------------------------------------------------------------
# Real-time server (optional)
# ---------------------------------------------------------------------------
class RealtimeServer:
    def __init__(self, manager, port=8765):
        self.manager = manager
        self.port = port
        self.token = hashlib.sha256(os.urandom(32)).hexdigest()[:24]
        self.subscribers = []
        self._thread = None

    def start(self):
        if not AIOHTTP_AVAILABLE:
            logging.warning("aiohttp not installed — realtime server disabled")
            return False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return True

    def _run(self):
        try:
            import asyncio
            from aiohttp import web, WSMsgType

            manager = self.manager
            token = self.token
            subs = self.subscribers

            async def broadcast(evt):
                dead = []
                for ws in subs:
                    try:
                        await ws.send_json(evt)
                    except Exception:
                        dead.append(ws)
                for d in dead:
                    try:
                        subs.remove(d)
                    except ValueError:
                        pass

            async def ws_handler(request):
                if request.headers.get("X-Token") != token:
                    return web.json_response({"error": "unauthorized"},
                                             status=401)
                ws = web.WebSocketResponse()
                await ws.prepare(request)
                subs.append(ws)
                async for msg in ws:
                    if msg.type == WSMsgType.TEXT:
                        try:
                            data = json.loads(msg.data)
                        except Exception:
                            continue
                        if data.get("type") == "run":
                            manager.run_agent(
                                data.get("agent", ""),
                                data.get("input", ""),
                                lambda out: asyncio.create_task(
                                    broadcast({"type": "output",
                                               "data": out})))
                        elif data.get("type") == "cancel":
                            manager.cancel_current()
                return ws

            async def http_run(request):
                if request.headers.get("X-Token") != token:
                    return web.json_response({"error": "unauthorized"},
                                             status=401)
                data = await request.json()
                result = {"output": None}
                done = threading.Event()

                def cb(out):
                    result["output"] = out
                    done.set()

                manager.run_agent(data.get("agent", ""),
                                  data.get("input", ""), cb)
                done.wait(timeout=300)
                return web.json_response(result)

            app = web.Application()
            app.router.add_get("/ws", ws_handler)
            app.router.add_post("/run", http_run)
            web.run_app(app, host="127.0.0.1", port=self.port,
                        print=None, handle_signals=False)
        except Exception as e:
            logging.warning(f"realtime server failed: {e}")

CAPABILITIES = {
    "read_file": "read", "list_dir": "read", "list_procs": "read",
    "read_screen": "read", "clipboard_get": "read",
    "assert_file": "read", "assert_window": "read",
    "write_file": "write", "patch_file": "write",
    "clipboard_set": "write", "screenshot": "write",
    "http_request": "net", "open_url": "net", "assert_http": "net",
    "web_search": "net", "web_fetch": "net", "browser_action": "net",
    "shell": "exec", "assert_cmd": "exec", "kill_proc": "privileged",
    "move_mouse": "desktop", "click": "desktop", "double_click": "desktop",
    "right_click": "desktop", "scroll": "desktop", "scroll_at": "desktop",
    "type": "desktop", "key": "desktop", "focus": "desktop",
    "launch": "desktop", "launch_app": "desktop", "open_file": "desktop",
    "wait": "read", "termux_notify": "write", "termux_tts": "write",
    "task_complete": "read", "ask_user": "read",
    # Previously unmapped — these silently defaulted to "read", which let
    # type_text / press_key bypass the confirmation gate entirely.
    "search_files": "read", "list_windows": "read", "check_port": "net",
    "notify": "write", "type_text": "desktop", "press_key": "desktop",
    # Vision tools
    "see_screen": "read", "view_image": "read",
}

MUTATING_TOOLS = {"write_file", "patch_file", "shell", "click", "type_text",
                  "press_key", "clipboard_set", "browser_action"}

VERIFY_TOOLS = {"assert_file", "assert_cmd", "assert_http", "assert_window",
                "read_screen", "read_file", "list_windows", "list_dir",
                "see_screen", "view_image"}
