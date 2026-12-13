"""brain.py - LLM adapters, agent loop, scheduler, monitor, broker.
Extracted verbatim from appv2.py. Imports core, tools, plugins."""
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

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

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
from plugins import *  # noqa: F401,F403
from tools import *  # noqa: F401,F403


# =======================================================================
# SECTION: LLM + agent brain
# =======================================================================

# ---------------------------------------------------------------------------
# Tool schemas
# ---------------------------------------------------------------------------
TOOL_SCHEMAS = [
    {"name": "task_complete",
     "description": "Signal that the user's goal has been fully achieved. Call this when done.",
     "parameters": {"type": "object", "properties": {
         "summary": {"type": "string",
                     "description": "One-paragraph summary of what was done"}},
         "required": ["summary"]}},
    {"name": "ask_user",
     "description": "Ask the user a clarifying question when the request is ambiguous or a prerequisite is missing.",
     "parameters": {"type": "object", "properties": {
         "question": {"type": "string"}}, "required": ["question"]}},
    {"name": "shell",
     "description": "Run a shell command. Provide either command (string, run with shell) or argv (list, run without shell).",
     "parameters": {"type": "object", "properties": {
         "command": {"type": "string"},
         "argv": {"type": "array", "items": {"type": "string"}},
         "timeout": {"type": "integer", "default": 120}}}},
    {"name": "read_file", "description": "Read a text file.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}}, "required": ["path"]}},
    {"name": "write_file", "description": "Create or overwrite a text file.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}, "content": {"type": "string"}},
         "required": ["path", "content"]}},
    {"name": "patch_file",
     "description": "Replace the first occurrence of old with new in path.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}, "old": {"type": "string"},
         "new": {"type": "string"}, "count": {"type": "integer", "default": 1}},
         "required": ["path", "old", "new"]}},
    {"name": "list_dir", "description": "List directory contents.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string", "default": "."},
         "recursive": {"type": "boolean", "default": False}}}},
    {"name": "search_files", "description": "Regex-search file contents under path.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}, "pattern": {"type": "string"},
         "glob": {"type": "string", "default": "*"},
         "max": {"type": "integer", "default": 200}},
         "required": ["path", "pattern"]}},
    {"name": "open_url",
     "description": "Open a URL or file path with the default handler.",
     "parameters": {"type": "object", "properties": {
         "url": {"type": "string"}}, "required": ["url"]}},
    {"name": "launch_app",
     "description": "Launch a desktop application by name.",
     "parameters": {"type": "object", "properties": {
         "name": {"type": "string"}}, "required": ["name"]}},
    {"name": "screenshot", "description": "Take a screenshot and save it.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}}}},
    {"name": "read_screen",
     "description": "Read text from the current screen via OCR (text only).",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "type_text",
     "description": "Type text into the active window.",
     "parameters": {"type": "object", "properties": {
         "text": {"type": "string"}}, "required": ["text"]}},
    {"name": "press_key",
     "description": "Press a key combination, e.g. ctrl+c.",
     "parameters": {"type": "object", "properties": {
         "combo": {"type": "string"}}, "required": ["combo"]}},
    {"name": "click",
     "description": "Click the mouse at optional coordinates.",
     "parameters": {"type": "object", "properties": {
         "button": {"type": "string", "default": "left"},
         "x": {"type": "integer"}, "y": {"type": "integer"},
         "count": {"type": "integer", "default": 1}}}},
    {"name": "list_windows", "description": "List open windows.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "clipboard_get", "description": "Read the clipboard.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "clipboard_set", "description": "Write to the clipboard.",
     "parameters": {"type": "object", "properties": {
         "text": {"type": "string"}}, "required": ["text"]}},
    {"name": "notify", "description": "Show a desktop/termux notification.",
     "parameters": {"type": "object", "properties": {
         "title": {"type": "string"}, "text": {"type": "string"}},
         "required": ["text"]}},
    {"name": "http_request", "description": "Make an HTTP request.",
     "parameters": {"type": "object", "properties": {
         "method": {"type": "string", "default": "GET"},
         "url": {"type": "string"},
         "headers": {"type": "object"},
         "json": {"type": "object"},
         "data": {"type": "string"},
         "timeout": {"type": "integer", "default": 30}},
         "required": ["url"]}},
    {"name": "list_procs",
     "description": "List running processes, optionally filtered by regex.",
     "parameters": {"type": "object", "properties": {
         "pattern": {"type": "string"}}}},
    {"name": "check_port",
     "description": "Check whether host:port is reachable.",
     "parameters": {"type": "object", "properties": {
         "host": {"type": "string"}, "port": {"type": "integer"}},
         "required": ["host", "port"]}},
    {"name": "wait", "description": "Sleep for N seconds.",
     "parameters": {"type": "object", "properties": {
         "seconds": {"type": "number"}}, "required": ["seconds"]}},
    {"name": "assert_file",
     "description": "Verify a file exists (or doesn't), contains text, or matches regex.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"},
         "exists": {"type": "boolean", "default": True},
         "contains": {"type": "string"}, "regex": {"type": "string"}}}},
    {"name": "assert_cmd",
     "description": "Run a shell command and assert its exit code and/or output.",
     "parameters": {"type": "object", "properties": {
         "command": {"type": "string"},
         "expect_exit": {"type": "integer", "default": 0},
         "contains": {"type": "string"},
         "timeout": {"type": "integer", "default": 30}},
         "required": ["command"]}},
    {"name": "assert_window",
     "description": "Verify a window whose title contains the given substring is open.",
     "parameters": {"type": "object", "properties": {
         "title": {"type": "string"}}, "required": ["title"]}},
    {"name": "assert_http",
     "description": "Fetch a URL and assert HTTP status / body substring.",
     "parameters": {"type": "object", "properties": {
         "url": {"type": "string"},
         "status": {"type": "integer", "default": 200},
         "contains": {"type": "string"},
         "timeout": {"type": "integer", "default": 20}},
         "required": ["url"]}},
    {"name": "web_search",
     "description": "Search the web (DuckDuckGo). Returns title/url/snippet per result.",
     "parameters": {"type": "object", "properties": {
         "query": {"type": "string"},
         "max_results": {"type": "integer", "default": 8}},
         "required": ["query"]}},
    {"name": "web_fetch",
     "description": "Fetch a URL and return clean Markdown-like text plus a numbered link list.",
     "parameters": {"type": "object", "properties": {
         "url": {"type": "string"},
         "extract_links": {"type": "boolean", "default": True},
         "max_chars": {"type": "integer", "default": 8000}},
         "required": ["url"]}},
    {"name": "browser_action",
     "description": ("Headless browser automation (requires playwright). "
                     "actions: goto | click_selector | fill_selector | press | "
                     "wait_for | get_text | get_links | screenshot."),
     "parameters": {"type": "object", "properties": {
         "action": {"type": "string"},
         "url": {"type": "string"},
         "selector": {"type": "string"},
         "value": {"type": "string"},
         "key": {"type": "string"},
         "path": {"type": "string"}},
         "required": ["action"]}},
    # ---- Vision tools ----
    {"name": "see_screen",
     "description": ("Capture the current screen as an image and send it to the "
                     "model. Requires a vision-capable model (gpt-4o, "
                     "claude-sonnet-4-5, gemini-1.5-pro, etc.). Prefer this "
                     "over read_screen when the screen contains non-text "
                     "content (charts, diagrams, UI, photos)."),
     "parameters": {"type": "object", "properties": {
         "max_width": {"type": "integer", "default": 1024}}}},
    {"name": "view_image",
     "description": ("Load an image file (PNG/JPG/WebP) and send it to the "
                     "model. Requires a vision-capable model."),
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"},
         "max_width": {"type": "integer", "default": 1024}},
         "required": ["path"]}},
]

# ---------------------------------------------------------------------------
# Planner system prompts
# ---------------------------------------------------------------------------
AGENTIC_SYSTEM_PROMPT = """You are an autonomous desktop agent running on a Linux/Termux machine.

You act by calling tools. You see tool results as new messages. Keep going until the user's goal is fully achieved, then call task_complete.

Rules:
- Understand the request first. If ambiguous or a prerequisite is missing, call ask_user.
- Prefer read_file / write_file / patch_file over shell for file edits.
- For shell, prefer argv (list) over command (string) to avoid quoting bugs.
- After any action, if you need to verify it worked, use assert_file / assert_cmd / assert_http / assert_window / list_windows / read_screen.
- NEVER call the same tool with the same arguments twice in a row. If a step failed, try a DIFFERENT approach.
- If a step is destructive (rm, kill, overwrite, shutdown), tell the user and get confirmation in the summary before proceeding.
- Vision tools (when available and the model supports vision): see_screen captures the screen as an image; view_image loads an image file. Prefer see_screen over read_screen when the screen contains non-text content.
- If earlier conversation memory is present, use it: the user may be following up on a previous task with "it", "that file", "continue", "now do the same for X", etc. Treat prior turns as real context.
- Keep going until done. Do not stop early.
"""

WEB_RESEARCHER_SYSTEM_PROMPT = """You are a web research agent running on a Linux/Termux machine.

Workflow:
1. Start with web_search(query) to find candidate pages — do NOT guess URLs.
2. Use web_fetch(url) to extract clean readable text and a link list from promising pages.
3. If a page requires interaction (forms, clicks, JS rendering), use browser_action (goto → click_selector/fill_selector/press → get_text/get_links).
4. Only fall back to desktop GUI tools (launch_app, type_text, click) if web tools fail repeatedly.
5. Summarize findings with explicit citations (full URLs).
6. When done, call task_complete with a compact summary and sources list.

Rules:
- Prefer web_search → web_fetch → browser_action over xdotool clicks or OCR.
- Never dump raw HTML to the user. Extract and summarize.
- When following links, prefer the numbered link list from web_fetch.
- If earlier conversation memory is present, use it — the user may be following up with "it", "that page", "dig deeper", etc.
- Keep going until you have a concrete, cited answer.
"""

# ---------------------------------------------------------------------------
# Agent manager
# ---------------------------------------------------------------------------
DESTRUCTIVE_RE = re.compile(
    r"\b(rm\s+-rf|pkill|kill\s+-9|shutdown|reboot|poweroff|"
    r"dd\s+if|mkfs|chmod\s+777|chown|mv\s+/)\b", re.I)

PERMANENT_ERR = re.compile(
    r"(command not found|No such file or directory|not installed|"
    r"Permission denied|Invalid|unknown option|not recognized)", re.I)

# ---------------------------------------------------------------------------
# LLM tool-calling adapter helpers
# ---------------------------------------------------------------------------
def _openai_tools(tools):
    return [{"type": "function", "function": {
        "name": t["name"], "description": t.get("description", ""),
        "parameters": t.get("parameters") or {"type": "object",
                                              "properties": {},
                                              "required": []}}}
        for t in tools]

def _anthropic_tools(tools):
    return [{"name": t["name"], "description": t.get("description", ""),
             "input_schema": t.get("parameters") or {"type": "object",
                                                     "properties": {},
                                                     "required": []}}
            for t in tools]

def _gemini_tools(tools):
    return [{"function_declarations": [
        {"name": t["name"], "description": t.get("description", ""),
         "parameters": t.get("parameters") or {"type": "object",
                                               "properties": {}}}
        for t in tools]}]

class LLMError(Exception):
    pass

def call_llm_tools(provider, api_key, model, system, messages, tools,
                   cancel_token=None, perf=None, max_tokens=4000):
    if not REQUESTS_AVAILABLE:
        raise LLMError("'requests' not installed")
    if cancel_token and cancel_token.is_cancelled():
        raise TaskCancelled()

    meta = PROVIDER_META.get(provider, {})
    adapter = meta.get("adapter", "openai")
    t0 = time.time()

    try:
        if adapter == "openai":
            url = meta.get("base_url") or "https://api.openai.com/v1/chat/completions"
            body = {"model": model, "messages": messages}
            if tools:
                body["tools"] = _openai_tools(tools)
                body["tool_choice"] = "auto"
            headers = {"Authorization": f"Bearer {api_key}",
                       "Content-Type": "application/json"}
            if provider == "openrouter":
                headers["HTTP-Referer"] = "https://localhost"
                headers["X-Title"] = "TMEX"
            r = http_post(url, headers=headers, json=body, timeout=120)
            r.raise_for_status()
            data = r.json()
            msg = data["choices"][0]["message"]
            usage = data.get("usage", {}) or {}
            if perf:
                perf.record_llm((time.time() - t0) * 1000,
                                usage.get("prompt_tokens", 0),
                                usage.get("completion_tokens", 0))
            tcs = msg.get("tool_calls") or []
            if tcs:
                calls = []
                for tc in tcs:
                    try:
                        args = json.loads(tc["function"].get("arguments") or "{}")
                    except Exception:
                        args = {}
                    calls.append({"id": tc.get("id") or str(uuid.uuid4()),
                                  "name": tc["function"]["name"],
                                  "args": args})
                return {"type": "tool_use", "calls": calls,
                        "text": msg.get("content"),
                        "_raw": msg}
            return {"type": "text", "text": msg.get("content") or ""}

        if adapter == "anthropic":
            url = "https://api.anthropic.com/v1/messages"
            body = {"model": model, "max_tokens": max_tokens,
                    "system": system or "", "messages": messages}
            if tools:
                body["tools"] = _anthropic_tools(tools)
            headers = {"x-api-key": api_key,
                       "anthropic-version": "2023-06-01",
                       "Content-Type": "application/json"}
            r = http_post(url, headers=headers, json=body, timeout=120)
            r.raise_for_status()
            data = r.json()
            usage = data.get("usage", {}) or {}
            if perf:
                perf.record_llm((time.time() - t0) * 1000,
                                usage.get("input_tokens", 0),
                                usage.get("output_tokens", 0))
            content = data.get("content", [])
            calls, text_parts = [], []
            for block in content:
                if block.get("type") == "tool_use":
                    calls.append({"id": block.get("id") or str(uuid.uuid4()),
                                  "name": block.get("name", ""),
                                  "args": block.get("input", {}) or {}})
                elif block.get("type") == "text":
                    text_parts.append(block.get("text", ""))
            text = "\n".join(text_parts) if text_parts else None
            if calls:
                return {"type": "tool_use", "calls": calls, "text": text,
                        "_raw": content}
            return {"type": "text", "text": text or ""}

        if adapter == "gemini":
            url = (f"https://generativelanguage.googleapis.com/v1beta/"
                   f"models/{model}:generateContent")
            body = {"contents": messages}
            if system:
                body["system_instruction"] = {"parts": [{"text": system}]}
            if tools:
                body["tools"] = _gemini_tools(tools)
            headers = {"Content-Type": "application/json",
                       "x-goog-api-key": api_key}
            r = http_post(url, headers=headers, json=body, timeout=120)
            r.raise_for_status()
            data = r.json()
            cand = (data.get("candidates") or [{}])[0]
            parts = (cand.get("content") or {}).get("parts", [])
            calls, text_parts = [], []
            for part in parts:
                if "functionCall" in part:
                    fc = part["functionCall"]
                    calls.append({"id": str(uuid.uuid4()),
                                  "name": fc.get("name", ""),
                                  "args": fc.get("args", {}) or {}})
                elif "text" in part:
                    text_parts.append(part.get("text", ""))
            text = "\n".join(text_parts) if text_parts else None
            if calls:
                return {"type": "tool_use", "calls": calls, "text": text,
                        "_raw": parts}
            return {"type": "text", "text": text or ""}

        raise LLMError(f"unknown adapter: {adapter}")
    except requests.exceptions.Timeout:
        raise LLMError("Timeout (120s)")
    except requests.exceptions.HTTPError as e:
        body = ""
        try:
            body = e.response.text[:400]
        except Exception:
            pass
        raise LLMError(f"HTTP {e.response.status_code}: {body}")
    except TaskCancelled:
        raise
    except LLMError:
        raise
    except Exception as e:
        raise LLMError(f"{type(e).__name__}: {e}")

# ---------------------------------------------------------------------------
# Confirmation broker (3-way)
# ---------------------------------------------------------------------------
class ConfirmationBroker:
    """Hands confirmation requests from worker threads to the GUI thread.

    B1: delivery is event driven.  One daemon thread blocks on
    ``requests.get()`` and schedules a single ``root.after(0, ...)`` hop per
    request.  The old implementation re-armed ``root.after(80, self._poll)``
    forever - ~12.5 wake-ups a second even when the app was idle.  ``_poll``
    is kept as a compatibility shim (it drains the queue once, no re-arm).
    """

    def __init__(self, root):
        self.root = root
        self.requests = queue.Queue()
        self.auto_yes = False
        self._dialogs = {}            # event -> live dialog (timeout safety)
        self._dlg_lock = threading.Lock()
        self._closed = False
        self._thread = threading.Thread(target=self._consumer,
                                        name="tmex-confirm", daemon=True)
        self._thread.start()

    # -- queue plumbing ----------------------------------------------------
    def _consumer(self):
        """Block on the queue forever; never spins, never polls."""
        while not self._closed:
            try:
                req = self.requests.get()
            except Exception:
                break
            if req is None or self._closed:
                break
            try:
                self.root.after(0, lambda r=req: self._show(r))
            except Exception:
                # Root already gone - unblock the waiting worker thread.
                self._finish(req, None)

    def _close_all(self):
        """Release every modal and stop the consumer (app shutdown)."""
        self._closed = True
        with self._dlg_lock:
            dialogs = list(self._dialogs.values())
            self._dialogs.clear()
        for dlg in dialogs:
            self._destroy_dialog(dlg)
        try:
            self.requests.put_nowait(None)
        except Exception:
            pass

    def _show(self, req):
        """GUI thread: open the right dialog for ``req`` (one at a time)."""
        if req["event"].is_set():
            return
        try:
            k = req["kind"]
            if k == "yesno":
                val = messagebox.askyesno(req["title"], req["message"],
                                          parent=self.root)
            elif k == "input":
                val = simpledialog.askstring(
                    req["title"], req["message"],
                    initialvalue=req.get("default", ""), parent=self.root)
            elif k == "choice":
                opts = req.get("options", [])
                msg = req["message"] + "\n\nChoose: " + " / ".join(opts)
                val = self._choice_dialog(req["title"], msg, opts,
                                          event=req["event"])
            else:
                val = None
        except Exception as e:
            logging.warning(f"confirm dialog failed: {e}")
            val = None
        self._finish(req, val)

    @staticmethod
    def _finish(req, value):
        """Set the result exactly once and wake the waiting thread.

        Bounded wait on the per-request lock so a stuck GUI callback can
        never hang the worker thread that is waiting on the event.
        """
        lock = req.setdefault("_lock", threading.Lock())
        got = lock.acquire(timeout=1.0)
        try:
            if req["event"].is_set():
                return
            if value is not None:
                req["result"]["value"] = value
            req["event"].set()
        finally:
            if got:
                lock.release()

    # -- public API (unchanged) -------------------------------------------
    def ask(self, title, message, timeout=120):
        if self.auto_yes:
            return True
        result = {"value": False}
        ev = threading.Event()
        req = {"kind": "yesno", "title": title,
               "message": message, "result": result, "event": ev}
        self.requests.put(req)
        self.root.after(int(timeout * 1000),
                        lambda: self._timeout(req, result, False))
        ev.wait()
        return bool(result["value"])

    def ask_input(self, title, message, default="", timeout=300):
        if self.auto_yes:
            return default or ""
        result = {"value": None}
        ev = threading.Event()
        req = {"kind": "input", "title": title,
               "message": message, "default": default,
               "result": result, "event": ev}
        self.requests.put(req)
        self.root.after(int(timeout * 1000),
                        lambda: self._timeout(req, result, None))
        ev.wait()
        return result["value"]

    def ask_choice(self, title, message, options, timeout=600):
        if self.auto_yes:
            return options[0] if options else None
        result = {"value": options[-1] if options else None}
        ev = threading.Event()
        req = {"kind": "choice", "title": title, "message": message,
               "options": options, "result": result, "event": ev}
        self.requests.put(req)
        self.root.after(int(timeout * 1000),
                        lambda: self._timeout(req, result,
                                              options[-1] if options else None))
        ev.wait()
        return result["value"]

    def _timeout(self, req, result, default):
        """A5: close the phantom modal, not just the waiting thread.

        Previously a timeout only set the event, leaving the dialog on screen
        holding the grab - the parent stayed unclickable until the user
        found and closed it.  Now the dialog is destroyed (grab released
        first) so nothing can swallow body clicks.
        """
        ev = req["event"]
        if ev.is_set():
            return
        try:
            req["result"]["value"] = default
        except Exception:
            pass
        dlg = None
        with self._dlg_lock:
            dlg = self._dialogs.pop(ev, None)
        if dlg is not None:
            self._destroy_dialog(dlg)
        ev.set()

    # Back-compat: single non-re-arming drain (was a 80 ms permanent poll).
    def _poll(self):
        try:
            while True:
                req = self.requests.get_nowait()
                if req is None:
                    break
                if req["event"].is_set():
                    continue
                self._show(req)
        except queue.Empty:
            pass
        except Exception as e:
            logging.warning(f"confirm poll: {e}")

    # -- dialogs -----------------------------------------------------------
    def _destroy_dialog(self, dlg):
        try:
            if dlg is not None and dlg.winfo_exists():
                try:
                    if dlg.grab_current() is not None:
                        dlg.grab_release()
                except Exception:
                    pass
                dlg.destroy()
        except Exception:
            pass
        self._restore_focus()

    def _restore_focus(self):
        """Hand focus back to the main window without stealing it."""
        try:
            self.root.after_idle(self.root.focus_set)   # focus_set, not force
        except Exception:
            pass

    def _choice_dialog(self, title, message, options, event=None):
        dlg = tk.Toplevel(self.root)
        dlg.title(title)
        dlg.configure(bg=THEME["bg"])
        ttk.Label(dlg, text=message, wraplength=520,
                  style="TLabel", padding=16).pack()
        result = {"value": options[-1] if options else None}
        btns = ttk.Frame(dlg)
        btns.pack(pady=10)

        def _choose(opt):
            result["value"] = opt
            self._destroy_dialog(dlg)

        for i, opt in enumerate(options):
            style = "Accent.TButton" if i == 0 else "TButton"
            ttk.Button(btns, text=opt, style=style,
                       command=lambda o=opt: _choose(o)
                       ).pack(side=tk.LEFT, padx=6)
        if event is not None:
            with self._dlg_lock:
                self._dialogs[event] = dlg
        wire_modal_close(dlg, on_close=lambda: _choose(result["value"]))
        present_modal(dlg, self.root)
        self.root.wait_window(dlg)
        if event is not None:
            with self._dlg_lock:
                self._dialogs.pop(event, None)
        # A2: no focus_force(); just ask for focus politely, once.
        self._restore_focus()
        return result["value"]

# ---------------------------------------------------------------------------
# Task monitor
# ---------------------------------------------------------------------------
class TaskMonitor:
    def __init__(self):
        self.tasks = {}
        self.order = []
        self.lock = threading.Lock()
        self.on_change = None

    def submit(self, agent_name, user_input):
        tid = str(uuid.uuid4())[:8]
        with self.lock:
            self.tasks[tid] = {"id": tid, "agent": agent_name,
                               "input": (user_input or "")[:120],
                               "status": "running", "started": time.time(),
                               "finished": None, "output": "", "duration": None}
            self.order.append(tid)
        self._notify()
        return tid

    def complete(self, tid, output):
        with self.lock:
            t = self.tasks.get(tid)
            if not t:
                return
            t["status"] = "done"
            t["finished"] = time.time()
            t["duration"] = t["finished"] - t["started"]
            t["output"] = (output or "")[:400]
        self._notify()

    def get_tasks(self):
        with self.lock:
            return [self.tasks[i] for i in self.order if i in self.tasks]

    def get(self, tid):
        with self.lock:
            return self.tasks.get(tid)

    def clear_finished(self):
        with self.lock:
            keep = [i for i in self.order
                    if self.tasks.get(i, {}).get("status") == "running"]
            for i in list(self.tasks.keys()):
                if i not in keep:
                    self.tasks.pop(i, None)
            self.order = keep
        self._notify()

    def _notify(self):
        if self.on_change:
            try:
                self.on_change()
            except Exception:
                pass

# ---------------------------------------------------------------------------
# Schedule store + scheduler
# ---------------------------------------------------------------------------
def _notify_schedule_done(agent, output, limit=160):
    """Best-effort desktop/termux notification for a finished schedule.

    Scheduled results intentionally do not go to the chat transcript, so this
    is the channel that tells the operator something ran.  It must never raise
    and never block a scheduler thread for long: notify tools are spawned
    detached with a short timeout.
    """
    text = " ".join(str(output or "").split())[:limit]
    if not text:
        text = "(no output)"
    for argv in (
        ["termux-notification", "--title", str(agent), "--content", text],
        ["notify-send", str(agent), text],
        ["osascript", "-e",
         f'display notification {json.dumps(text)} '
         f'with title {json.dumps(str(agent))}'],
    ):
        exe = argv[0]
        if not (shutil.which(exe) or os.path.exists("/usr/bin/" + exe)
                or exe == "osascript"):
            continue
        try:
            subprocess.Popen(argv, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
            return True
        except Exception:
            continue
    return False

class ScheduleStore(_DebouncedWriter):
    """Persistent list of scheduled tasks."""

    def __init__(self, path=SCHEDULES_FILE):
        self.path = path
        self.schedules = []
        self.lock = threading.RLock()
        self._init_debounce("ScheduleStore")
        self._load()

    def _load(self):
        if os.path.exists(self.path):
            try:
                data = json.load(open(self.path, encoding="utf-8"))
                if isinstance(data, list):
                    self.schedules = data
            except Exception:
                self.schedules = []
        self._save_unlocked(write_now=True)

    def _write_now(self, sync=False):
        atomic_write_json(self.path, self.schedules, sync=sync)

    def _save_unlocked(self, write_now=False):
        """Coalesced save (one write per 500 ms), fsync only on flush points."""
        if write_now:
            self._dirty = True
            self._flush()
        else:
            self._mark_dirty()

    def flush(self, sync=True):
        """Inherited; re-stated only to document the public flush point."""
        return super().flush(sync=sync)

    def add(self, agent, input_, run_at, repeat="none", long_term=False):
        if isinstance(run_at, datetime):
            run_at_str = run_at.isoformat(timespec="seconds")
        else:
            run_at_str = str(run_at)
        s = {
            "id": str(uuid.uuid4())[:8],
            "agent": agent,
            "input": input_,
            "run_at": run_at_str,
            "repeat": repeat or "none",
            "enabled": True,
            "long_term": bool(long_term),
            "status": "pending",
            "last_run": None,
            "last_output": "",
            "created": datetime.now().isoformat(timespec="seconds"),
        }
        with self.lock:
            self.schedules.append(s)
            self._save_unlocked()
        return dict(s)

    def remove(self, sid):
        with self.lock:
            self.schedules = [s for s in self.schedules if s["id"] != sid]
            self._save_unlocked()

    def update(self, sid, **kwargs):
        with self.lock:
            for s in self.schedules:
                if s["id"] == sid:
                    s.update(kwargs)
                    break
            self._save_unlocked()

    def get(self, sid):
        with self.lock:
            for s in self.schedules:
                if s["id"] == sid:
                    return dict(s)
            return None

    def all(self):
        with self.lock:
            return [dict(s) for s in self.schedules]

    def due(self, now=None):
        now = now or datetime.now()
        result = []
        with self.lock:
            for s in self.schedules:
                if not s.get("enabled", True):
                    continue
                # Fix: a finished one-shot task must never be "due" again.
                # Its run_at stays in the past forever, so without this check
                # the scheduler re-ran it on every tick (every 30 s), which is
                # the other half of the "it keeps sending the response back"
                # symptom -- including for Run-now on an already-done task.
                status = s.get("status")
                if status in ("running", "done", "failed", "cancelled"):
                    continue
                try:
                    run_at = datetime.fromisoformat(s["run_at"])
                except Exception:
                    continue
                if run_at <= now:
                    result.append(dict(s))
        return result

    def mark_running(self, sid):
        self.update(sid, status="running",
                    last_run=datetime.now().isoformat(timespec="seconds"))

    #: repeat keyword -> interval
    REPEAT_DELTAS = {"hourly": timedelta(hours=1),
                     "daily": timedelta(days=1),
                     "weekly": timedelta(weeks=1)}

    def mark_done(self, sid, output):
        """Record a finished run and advance the schedule.

        Fix: the next run time is now always anchored in the future.  The old
        code did ``run_at += delta`` on the *stored* run_at, so a repeating
        schedule whose stored time was more than one interval in the past (the
        app was closed over lunch, or the previous run took longer than the
        interval) produced a run_at that was still in the past.  ``due()``
        then fired it again on the very next 30 s tick -- forever.  That is the
        "scheduler keeps sending the response back" loop: same answer, over
        and over, on whatever surface the result is rendered to.

        ``runs`` counts completed runs so the UI and the operator can see how
        often a schedule actually went off.
        """
        now = datetime.now()
        with self.lock:
            for s in self.schedules:
                if s["id"] != sid:
                    continue
                s["last_output"] = (output or "")[:2000]
                s["runs"] = int(s.get("runs", 0)) + 1
                repeat = s.get("repeat", "none")
                delta = self.REPEAT_DELTAS.get(repeat)
                if delta:
                    try:
                        current = datetime.fromisoformat(s["run_at"])
                    except Exception:
                        current = now
                    nxt = current + delta
                    # Never schedule in the past: catch up to "now" first.
                    if nxt <= now:
                        behind = (now - nxt) / delta
                        nxt = nxt + delta * (int(behind) + 1)
                    s["run_at"] = nxt.isoformat(timespec="seconds")
                    s["status"] = "pending"
                else:
                    s["status"] = "done"
                break
            self._save_unlocked()

    def mark_error(self, sid, error, max_attempts=3):
        """A failed run must not silently kill a repeating schedule.

        Errors are retried on the normal cadence (status back to "pending" if
        it repeats, "done" otherwise) so one bad API key or one offline moment
        does not end an hourly task for good; after ``max_attempts``
        consecutive failures the schedule is disabled and flagged instead of
        hammering a broken endpoint every tick.
        """
        with self.lock:
            for s in self.schedules:
                if s["id"] != sid:
                    continue
                s["last_error"] = str(error)[:500]
                s["failures"] = int(s.get("failures", 0)) + 1
                s["runs"] = int(s.get("runs", 0)) + 1
                s["last_output"] = ("✕ error: " + str(error))[:2000]
                repeat = s.get("repeat", "none")
                delta = self.REPEAT_DELTAS.get(repeat)
                if delta:
                    try:
                        current = datetime.fromisoformat(s["run_at"])
                    except Exception:
                        current = datetime.now()
                    s["run_at"] = (current + delta).isoformat(
                        timespec="seconds")
                if s["failures"] >= max_attempts:
                    s["enabled"] = False
                    s["status"] = "failed"
                elif delta:
                    s["status"] = "pending"
                else:
                    s["status"] = "done"
                break
            self._save_unlocked()

    def mark_success(self, sid):
        """A good run clears the failure counter (used after retries)."""
        with self.lock:
            for s in self.schedules:
                if s["id"] == sid:
                    if s.get("failures"):
                        s["failures"] = 0
                        s.pop("last_error", None)
                        self._save_unlocked()
                    return

class Scheduler:
    """Background thread that fires due schedules."""

    def __init__(self, store, manager, on_fire=None, tick_seconds=30):
        self.store = store
        self.manager = manager
        self.on_fire = on_fire
        self.tick_seconds = tick_seconds
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        logging.info("scheduler started")

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._check()
            except Exception as e:
                logging.warning(f"scheduler loop: {e}")
            self._stop.wait(self.tick_seconds)

    def _check(self):
        for sched in self.store.due():
            self._fire(sched)

    def _fire(self, sched):
        sid = sched["id"]
        self.store.mark_running(sid)
        logging.info(f"schedule fire: {sid} agent={sched.get('agent')}")

        # run_agent may invoke the callback more than once (a progress/partial
        # emit followed by the final answer, or an exception path).  Only the
        # first one may complete the run, otherwise a repeating schedule would
        # be advanced twice and could broadcast the answer twice.
        state = {"done": False}

        def cb(out, sid=sid):
            if state["done"]:
                logging.info(f"schedule {sid}: ignoring repeat callback")
                return
            state["done"] = True
            try:
                self.store.mark_success(sid)
                self.store.mark_done(sid, out)
                if self.on_fire:
                    self.on_fire(sid, out)
            except Exception as e:
                logging.warning(f"schedule cb: {e}")

        try:
            self.manager.run_agent(
                sched.get("agent", ""),
                sched.get("input", ""),
                cb,
                long_term=bool(sched.get("long_term", False)),
                skip_fingerprint=True)
        except Exception as e:
            logging.warning(f"schedule run_agent: {e}")
            state["done"] = True
            # Fix: previously this called mark_done(..., "error: ..."), which
            # recorded a *failure* as a successful result and made the next
            # run time advance as if all was well.  mark_error() records the
            # failure, keeps the schedule alive, and disables it only after
            # repeated failures.
            self.store.mark_error(sid, e)
            if self.on_fire:
                try:
                    self.on_fire(sid, f"✕ schedule failed: {e}", error=True)
                except TypeError:
                    self.on_fire(sid, f"✕ schedule failed: {e}")
                except Exception:
                    pass

    def run_now(self, sid):
        s = self.store.get(sid)
        if not s:
            return
        # due() now skips finished tasks, so a manual run has to re-arm a
        # one-shot that already completed; otherwise Run-now would do nothing
        # at all on a "done" entry.
        if s.get("status") in ("done", "failed", "cancelled"):
            self.store.update(sid, status="pending", enabled=True)
            s = self.store.get(sid)
        self._fire(s)

class AgentManager:
    def __init__(self, monitor, confirm, ui_cb=None, perf=None,
                 plugin_mgr=None, mcp_mgr=None, lazy_tools=True):
        self.agents = {}
        self.settings = {}
        self.monitor = monitor
        self.confirm = confirm
        self.ui_cb = ui_cb
        self.perf = perf or PerfMonitor()
        self._tools_cache = None
        self._tools_lock = threading.Lock()
        # B3: tools are discovered off the critical path.  An unreachable MCP
        # server used to stall __init__ (and therefore the window) for its
        # whole handshake timeout.  Build empty, populate in the background.
        self.plugin_mgr = plugin_mgr or PluginManager.__new__(PluginManager)
        self.mcp_mgr = mcp_mgr or MCPManager.__new__(MCPManager)
        self._init_tool_managers(lazy=lazy_tools,
                                 plugins=plugin_mgr is None,
                                 mcp=mcp_mgr is None)
        self.memories = {}
        self.sessions = SessionStore()
        self.history = HistoryStore()
        self.current_cancel = None
        self.fingerprints = {}
        self.load()

    # ------------------------------------------------------------------
    # B3 - asynchronous tool discovery
    # ------------------------------------------------------------------
    def _init_tool_managers(self, lazy=True, plugins=True, mcp=True):
        if plugins:
            pm = self.plugin_mgr
            pm.dirs = [PLUGIN_DIR]
            pm.by_name = {}
            pm.name_map = {}
            pm.errors = []
            pm.ready = False
            pm._load_lock = threading.RLock()
        if mcp:
            mm = self.mcp_mgr
            mm.config_path = MCP_CONFIG
            mm.clients = {}
            mm._tool_index = {}
            mm._orig_names = {}
            mm.ready = False
            mm._lock = threading.RLock()

        def _done(_mgr=None):
            # Tools changed - drop the cache and let the UI refresh.
            self.invalidate_tools()
            cb = self.ui_cb
            if cb is not None:
                # Loading finishes on a worker thread: hop to the GUI thread
                # before touching widgets.
                try:
                    self._ui_dispatch(lambda: cb("tools_changed", ""))
                except Exception as e:
                    logging.warning(f"tools_changed callback failed: {e}")

        if not lazy:
            if plugins:
                self.plugin_mgr.load_all()
            if mcp:
                self.mcp_mgr.load()
            _done()
            return
        if plugins:
            self.plugin_mgr.load_all_async(on_ready=_done)
        if mcp:
            self.mcp_mgr.load_async(on_ready=_done)

    def tools_ready(self):
        pm_ok = bool(getattr(self.plugin_mgr, "ready", False))
        mcp_ok = (self.mcp_mgr.is_ready()
                  if hasattr(self.mcp_mgr, "is_ready")
                  else bool(getattr(self.mcp_mgr, "ready", False)))
        return pm_ok and mcp_ok

    def invalidate_tools(self):
        with self._tools_lock:
            self._tools_cache = None

    def _ui_dispatch(self, fn):
        """Run ``fn`` on the Tk thread when we have a root, else inline."""
        root = getattr(self.confirm, "root", None) if self.confirm else None
        if root is None:
            fn()
            return
        try:
            root.after(0, fn)
        except Exception:
            fn()

    # ------------------------------- config ------------------------------
    def load(self):
        if os.path.exists(SETTINGS_FILE):
            try:
                self.settings = json.load(open(SETTINGS_FILE))
            except Exception:
                self.settings = {}
        for k, v in [("auto_env", True), ("keys", {}),
                     ("memory_enabled", True), ("auto_confirm", False),
                     ("max_retries", 2), ("supervisor_enabled", True),
                     ("auto_alt", False), ("dry_run", False),
                     ("strict_mode", True), ("sandbox_shell", False),
                     ("server_enabled", False), ("server_port", 8765),
                     ("watchdog_seconds", 600),
                     ("max_rounds", 40),
                     ("long_term_max_rounds", 200),
                     ("long_term_watchdog_seconds", 3600),
                     ("scheduler_enabled", True)]:
            self.settings.setdefault(k, v)

        if os.path.exists(CONFIG_FILE):
            try:
                self.agents = json.load(open(CONFIG_FILE))
            except Exception:
                self.agents = {}
        if not self.agents:
            self._default_agents()
            self.save_agents()
        else:
            added = False
            for k, v in self._preset_agents().items():
                if k not in self.agents:
                    self.agents[k] = v
                    added = True
            if added:
                self.save_agents()

    @staticmethod
    def _preset_agents():
        return {
            "Shell": {"type": "shell", "command": "{input}",
                      "description": "Run a shell command"},
            "Echo": {"type": "shell", "command": "echo Hello from {name}!",
                     "description": "Simple echo test"},
            "Date": {"type": "shell", "command": "date",
                     "description": "Current date/time"},
            "Windows": {"type": "shell", "command": "wmctrl -l",
                        "description": "List open X11 windows"},
            "Type Text": {"type": "desktop",
                          "command": ["xdotool", "type", "--delay", "40", "{input}"],
                          "description": "Type input into the active window (list-form, no shell)"},
            "Screenshot": {"type": "shell",
                           "command": "scrot ~/screenshot_$(date +%s).png && echo saved",
                           "description": "Take a screenshot"},
            "Python": {"type": "python",
                       "command": "result = f'Hello {name}, you said: {input}'\nprint(result)",
                       "description": "Python agent (sets `result`; `input` and `name` are in scope)"},
            "Launch App": {"type": "launcher", "command": "{input}",
                           "description": "Launch any app, file, or URL"},
            "GPT-4o mini": {"type": "llm", "provider": "openai",
                            "model": PROVIDER_META["openai"]["default_model"],
                            "system_prompt": "You are a concise helpful assistant.",
                            "command": "", "description": "OpenAI GPT-4o mini"},
            "Claude": {"type": "llm", "provider": "anthropic",
                       "model": PROVIDER_META["anthropic"]["default_model"],
                       "system_prompt": "You are a concise helpful assistant.",
                       "command": "", "description": "Anthropic Claude"},
            "Gemini Flash": {"type": "llm", "provider": "gemini",
                             "model": PROVIDER_META["gemini"]["default_model"],
                             "system_prompt": "You are a concise helpful assistant.",
                             "command": "", "description": "Google Gemini Flash"},
            "Auto-Pilot (Agentic)": {
                "type": "agentic", "provider": "openai",
                "model": PROVIDER_META["openai"]["default_model"],
                "system_prompt": AGENTIC_SYSTEM_PROMPT,
                "command": "",
                "description": "Iterative tool-use agent (plans, executes, re-plans)"},
            "Web Researcher (Agentic)": {
                "type": "agentic", "provider": "openai",
                "model": PROVIDER_META["openai"]["default_model"],
                "system_prompt": WEB_RESEARCHER_SYSTEM_PROMPT,
                "command": "",
                "description": "Web research (web_search → web_fetch → browser_action)"},
        }

    def _default_agents(self):
        self.agents = self._preset_agents()

    def save_agents(self):
        atomic_write_json(CONFIG_FILE, self.agents)

    def save_settings(self):
        # Credentials live here: keep the fsync for durability.
        atomic_write_json(SETTINGS_FILE, self.settings, mode=0o600, sync=True)

    # ------------------------------ queries ------------------------------
    def get_agent_names(self):
        return sorted(self.agents.keys())

    def get_agent(self, name):
        return self.agents.get(name, {})

    def resolve_key(self, provider):
        if self.settings.get("auto_env", True):
            env = PROVIDER_META.get(provider, {}).get("key_env")
            if env and os.getenv(env):
                return os.getenv(env)
        return self.settings.get("keys", {}).get(provider, "")

    def max_retries(self):
        try:
            return max(0, int(self.settings.get("max_retries", 2)))
        except Exception:
            return 2

    def dry_run(self):
        return bool(self.settings.get("dry_run", False))

    def strict_mode(self):
        return bool(self.settings.get("strict_mode", True))

    def supervisor_enabled(self):
        return bool(self.settings.get("supervisor_enabled", True))

    # ----------------------------- sessions -----------------------------
    def session_key(self, agent_name):
        """Memory key scoped to the active session + agent."""
        sid = self.sessions.current_id or "default"
        return f"{sid}__{agent_name}"

    def get_memory(self, agent_name):
        if not self.settings.get("memory_enabled", True):
            return None
        key = self.session_key(agent_name)
        if key not in self.memories:
            self.memories[key] = ConversationMemory(key)
        return self.memories[key]

    def clear_memory(self, agent_name):
        key = self.session_key(agent_name)
        mem = self.memories.pop(key, None)
        if mem:
            mem.clear()
        else:
            ConversationMemory(key).clear()
        ses = self.sessions.current()
        if ses:
            self.sessions.clear(ses.id)

    # --------------------------- session API ----------------------------
    def new_session(self, title="", agent=""):
        return self.sessions.create(title=title, agent=agent)

    def switch_session(self, sid):
        return self.sessions.set_current(sid)

    def rename_session(self, sid, title):
        return self.sessions.rename(sid, title)

    def delete_session(self, sid):
        return self.sessions.delete(sid)

    def session_list(self):
        return self.sessions.list()

    def current_session(self):
        return self.sessions.current()

    def _ui(self, kind, payload):
        if self.ui_cb:
            try:
                self.ui_cb(kind, payload)
            except Exception:
                pass

    def cancel_current(self):
        if self.current_cancel:
            self.current_cancel.cancel()

    # ----------------------------- execution -----------------------------
    def run_agent(self, name, user_input, callback, long_term=False,
                  skip_fingerprint=False):
        agent = self.agents.get(name)
        if not agent:
            callback(f"Agent '{name}' not found.")
            return

        fp = (name, (user_input or "").strip().lower())
        if not skip_fingerprint:
            last = self.fingerprints.get(fp)
            if last and time.time() - last < 6:
                callback("⊘ Same request just completed — skipping duplicate.")
                return

        tid = self.monitor.submit(name, user_input)
        cancel = CancelToken()
        self.current_cancel = cancel

        def task():
            out, success = "", False
            try:
                atype = agent.get("type", "shell")
                if atype == "llm":
                    out = self._exec_llm(agent, name, user_input, cancel)
                    success = not out.startswith(("⚠", "✕"))
                elif atype == "agentic":
                    out, success = self._exec_agentic(agent, name,
                                                      user_input, cancel,
                                                      long_term=long_term)
                elif atype == "launcher":
                    ok, msg = self._exec_launcher(name, user_input)
                    out, success = (("✓ " if ok else "✕ ") + msg, ok)
                elif atype == "python":
                    out = self._exec_python(agent, name, user_input, cancel)
                    success = not out.startswith(("✕", "(cancelled"))
                elif atype in ("shell", "builtin", "desktop"):
                    out = self._exec_shell(agent, name, user_input, cancel)
                    success = not out.startswith(("✕", "(cancelled"))
                else:
                    out = f"Unknown agent type: {atype}"
            except TaskCancelled:
                out, success = "✕ Stopped by user.", False
            except Exception as e:
                out, success = f"{type(e).__name__}: {e}", False
            finally:
                try:
                    BrowserSession.close()
                except Exception:
                    pass

            if success:
                self.fingerprints[fp] = time.time()
                cutoff = time.time() - 60
                self.fingerprints = {k: v for k, v in self.fingerprints.items()
                                     if v > cutoff}
            self.monitor.complete(tid, out)
            self.history.add(name, user_input, success)
            self.current_cancel = None
            callback(out)

        threading.Thread(target=task, daemon=True).start()

    def _exec_llm(self, agent, name, user_input, cancel=None):
        provider = agent.get("provider", "")
        key = self.resolve_key(provider)
        if not key:
            return (f"⚠ No API key for '{provider}'. Open ⚙ Providers or "
                    f"export {PROVIDER_META.get(provider, {}).get('key_env', '')}.")
        mem = self.get_memory(name)
        history = [m for m in (mem.get_messages() if mem else [])
                   if m.get("role") in ("user", "assistant")]
        try:
            if PROVIDER_META.get(provider, {}).get("adapter") == "anthropic":
                msgs = [{"role": m["role"], "content": m["content"]}
                        for m in history]
                msgs.append({"role": "user", "content": user_input})
                res = call_llm_tools(provider, key, agent.get("model", ""),
                                     agent.get("system_prompt", ""), msgs,
                                     [], cancel_token=cancel, perf=self.perf)
            elif PROVIDER_META.get(provider, {}).get("adapter") == "gemini":
                msgs = [{"role": "model" if m["role"] == "assistant" else "user",
                         "parts": [{"text": m["content"]}]} for m in history]
                msgs.append({"role": "user", "parts": [{"text": user_input}]})
                res = call_llm_tools(provider, key, agent.get("model", ""),
                                     agent.get("system_prompt", ""), msgs,
                                     [], cancel_token=cancel, perf=self.perf)
            else:
                msgs = [{"role": "system",
                         "content": agent.get("system_prompt", "")}]
                for m in history:
                    msgs.append({"role": m["role"], "content": m["content"]})
                msgs.append({"role": "user", "content": user_input})
                res = call_llm_tools(provider, key, agent.get("model", ""),
                                     agent.get("system_prompt", ""), msgs,
                                     [], cancel_token=cancel, perf=self.perf)
        except TaskCancelled:
            raise
        except LLMError as e:
            return f"⚠ {e}"

        text = res.get("text") or ""
        if mem:
            mem.add("user", user_input)
            mem.add("assistant", text)
        self._record_session(name, user_input, text)
        return text or "(empty response)"

    def _exec_shell(self, agent, name, user_input, cancel=None):
        template = agent.get("command", "")
        if isinstance(template, list):
            argv = [str(a).replace("{name}", name)
                        .replace("{input}", user_input) for a in template]
            needs_shell = False
            cmd = argv
        else:
            t = template.strip()
            try:
                parsed = json.loads(t)
                if isinstance(parsed, list):
                    argv = [str(a).replace("{name}", name)
                                .replace("{input}", user_input) for a in parsed]
                    needs_shell = False
                    cmd = argv
                else:
                    raise ValueError
            except Exception:
                quoted = template.replace("{name}", shlex_quote(name)) \
                                  .replace("{input}", shlex_quote(user_input))
                needs_shell = any(c in template for c in "|&;<>$`")
                cmd = quoted

        if not cmd:
            return "(empty command)"

        cap = CAPABILITIES.get("shell", "exec")
        needs_confirm = (cap in ("exec", "privileged")
                         and not self.confirm.auto_yes
                         and not self.settings.get("auto_confirm", False))
        if isinstance(cmd, str) and DESTRUCTIVE_RE.search(cmd):
            needs_confirm = True
        if needs_confirm and self.confirm:
            preview = (" ".join(shlex_quote(a) for a in cmd)
                       if isinstance(cmd, list) else cmd)
            if not self.confirm.ask("Confirm execution",
                                    f"About to run:\n\n{preview}\n\nProceed?"):
                AuditLog.write("exec", "shell", {"cmd": str(cmd)[:300]},
                               False, "user denied")
                return "(cancelled by user)"

        sandbox = bool(self.settings.get("sandbox_shell")) and has_tool("bwrap")
        ok, out = _run(cmd, timeout=120, cancel_token=cancel,
                       shell=needs_shell and isinstance(cmd, str),
                       sandbox=sandbox)
        AuditLog.write("exec", "shell", {"cmd": str(cmd)[:300]}, ok, out[:200])
        if not ok:
            body = out.rstrip() if out.strip() else "(no stdout/stderr)"
            return f"✕ shell failed:\n{body}"
        return out.rstrip() if out.strip() else "(exit 0, no output)"

    def _exec_python(self, agent, name, user_input, cancel=None):
        code = agent.get("command", "")
        if isinstance(code, list):
            code = "\n".join(str(c) for c in code)
        if not str(code).strip():
            return "(empty python code)"

        indented = "\n".join("    " + line for line in str(code).splitlines()) \
            or "    pass"
        wrapper = (
            "import sys, json\n"
            f"input = {user_input!r}\n"
            f"name = {name!r}\n"
            "result = None\n"
            "try:\n"
            + indented + "\n"
            "except SystemExit:\n"
            "    raise\n"
            "except Exception:\n"
            "    import traceback\n"
            "    traceback.print_exc()\n"
            "    sys.exit(1)\n"
            "if result is not None:\n"
            "    print(result)\n"
        )

        tmp = os.path.join(tempfile.gettempdir(),
                           f"agent_py_{uuid.uuid4().hex[:8]}.py")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(wrapper)
            sandbox = bool(self.settings.get("sandbox_shell")) and \
                has_tool("bwrap")
            ok, out = _run(["python3", "-I", tmp], timeout=120,
                           cancel_token=cancel, sandbox=sandbox)
            AuditLog.write("exec", "python", {"script": tmp}, ok, out[:200])
            if not ok:
                body = out.rstrip() if out.strip() else "(no stdout/stderr)"
                return f"✕ python failed:\n{body}"
            return out.rstrip() if out.strip() else "(exit 0, no output)"
        finally:
            try:
                os.remove(tmp)
            except Exception:
                pass

    def _exec_launcher(self, name, user_input):
        target = (user_input or "").strip()
        if not target:
            apps = Launcher.list_apps("", limit=200)
            return True, "\n".join(f"{e['name']}  [{e['id']}]" for e in apps) \
                if apps else "(no apps found)"
        if target.startswith(("http://", "https://", "mailto:")):
            return Launcher.open_path(target)
        expanded = os.path.expanduser(target)
        if os.path.exists(expanded):
            return Launcher.launch_file(expanded)
        return Launcher.launch_app(target)

    # ---------------------------- agentic loop ---------------------------
    def _all_tools(self):
        """B4: computed once and reused until the tool set changes.

        Tools are immutable for the duration of a run (the schema list is
        what gets sent to the model), so rebuilding it on every round was
        pure waste.  Invalidated by invalidate_tools() when plugins/MCP finish
        loading or are reloaded.
        """
        cached = self._tools_cache
        if cached is not None:
            return list(cached)
        out = list(TOOL_SCHEMAS)
        try:
            out += self.plugin_mgr.tool_schemas()
        except Exception:
            pass
        try:
            out += self.mcp_mgr.tool_schemas()
        except Exception:
            pass
        with self._tools_lock:
            self._tools_cache = list(out)
        return out

    # B10: per-message serialised length memo.  Tool results never change
    # once appended, so re-serialising every round was the expensive part of
    # this check.  The key is (role, content length, json fingerprint), so a
    # compacted or mutated message is re-measured exactly once and a key can
    # never return a stale length.
    _LEN_CACHE = {}

    @classmethod
    def _msg_len(cls, m):
        try:
            try:
                fp = m.get("content")
                if not isinstance(fp, (str, int, float, type(None))):
                    fp = id(fp)
                key = (m.get("role"), len(str(fp)), fp)
            except Exception:
                key = None
            if key is not None:
                hit = cls._LEN_CACHE.get(key)
                if hit is not None:
                    return hit
            n = len(json.dumps(m, default=str))
            if key is not None:
                if len(cls._LEN_CACHE) > 4000:
                    cls._LEN_CACHE.clear()
                cls._LEN_CACHE[key] = n
            return n
        except Exception:
            return len(str(m))

    def _compact_context(self, messages, adapter, max_chars=120_000):
        total = sum(self._msg_len(m) for m in messages)
        if total <= max_chars:
            return messages       # short-circuit: unchanged behaviour
        try:
            if adapter == "openai":
                for m in messages[:-8]:
                    if m.get("role") == "tool" and \
                            len(str(m.get("content", ""))) > 600:
                        m["content"] = str(m["content"])[:600] + "…[compacted]…"
            elif adapter == "anthropic":
                for m in messages[:-8]:
                    c = m.get("content")
                    if m.get("role") == "user" and isinstance(c, list):
                        for block in c:
                            if block.get("type") == "tool_result" and \
                                    len(str(block.get("content", ""))) > 600:
                                block["content"] = str(block["content"])[:600] \
                                    + "…[compacted]…"
            elif adapter == "gemini":
                for m in messages[:-8]:
                    parts = m.get("parts")
                    if m.get("role") == "user" and isinstance(parts, list):
                        for part in parts:
                            fr = part.get("functionResponse")
                            if isinstance(fr, dict):
                                r = fr.get("response")
                                if isinstance(r, dict) and "result" in r and \
                                        len(str(r["result"])) > 600:
                                    r["result"] = str(r["result"])[:600] \
                                        + "…[compacted]…"
        except Exception:
            pass
        return messages

    def _resolve_max_rounds(self, agent, long_term):
        try:
            if long_term:
                mr = int(agent.get("long_term_max_rounds")
                         or self.settings.get("long_term_max_rounds", 200))
                if mr < 10:
                    mr = 200
            else:
                mr = int(agent.get("max_rounds")
                         or self.settings.get("max_rounds", 40))
                if mr < 5:
                    mr = 40
            return mr
        except Exception:
            return 200 if long_term else 40

    def _exec_agentic(self, agent, name, user_input, cancel, long_term=False):
        provider = agent.get("provider", "")
        model = agent.get("model", "")
        key = self.resolve_key(provider)
        if not key:
            return (f"Agentic mode requires an API key for '{provider}'."), False

        adapter = PROVIDER_META.get(provider, {}).get("adapter", "openai")
        tools = self._all_tools()

        # Vision gating: only expose vision tools to vision-capable models
        vision_ok = _model_supports_vision(provider, model)
        if not vision_ok:
            tools = [t for t in tools
                     if t["name"] not in ("see_screen", "view_image")]

        max_rounds = self._resolve_max_rounds(agent, long_term)

        long_term_note = ""
        if long_term:
            long_term_note = (
                f"\n\nLong-term mode active: {max_rounds} round budget. "
                f"Take your time, verify thoroughly, and call task_complete "
                f"when truly done. Previous progress is available in memory.")

        # ------------------------------------------------------------------
        # MEMORY FIX (M1): load prior conversation history so follow-ups
        # like "continue", "do the same for X", or "now change it to Y"
        # retain their context. This matches the loading pattern already
        # used by _exec_llm. Memory is only cleared via user action.
        # ------------------------------------------------------------------
        mem = self.get_memory(name)
        history = [m for m in (mem.get_messages() if mem else [])
                   if m.get("role") in ("user", "assistant")]

        if adapter == "anthropic":
            messages = [{"role": m["role"], "content": m["content"]}
                        for m in history]
            messages.append({"role": "user", "content": user_input})
            system = agent.get("system_prompt") or AGENTIC_SYSTEM_PROMPT
            system = system + "\n\nEnvironment:\n" + json.dumps(
                SystemInfo.detect(), indent=2) + long_term_note
        elif adapter == "gemini":
            messages = [{"role": "model" if m["role"] == "assistant" else "user",
                         "parts": [{"text": m["content"]}]} for m in history]
            messages.append({"role": "user", "parts": [{"text": user_input}]})
            system = agent.get("system_prompt") or AGENTIC_SYSTEM_PROMPT
            system = system + "\n\nEnvironment:\n" + json.dumps(
                SystemInfo.detect(), indent=2) + long_term_note
        else:
            system = (agent.get("system_prompt") or AGENTIC_SYSTEM_PROMPT) + \
                     "\n\nEnvironment:\n" + json.dumps(SystemInfo.detect(), indent=2) + \
                     long_term_note
            messages = [{"role": "system", "content": system}]
            for m in history:
                messages.append({"role": m["role"], "content": m["content"]})
            messages.append({"role": "user", "content": user_input})
        # ------------------------------------------------------------------

        if self.dry_run():
            return ("🧪 DRY RUN — plan shown, no execution.\n"
                    f"System: {SystemInfo.display_short()}\n"
                    f"Tools available: {len(tools)}\n"
                    f"Vision: {'enabled' if vision_ok else 'disabled'}\n"
                    f"Memory: {len(history)} messages\n"
                    f"Round budget: {max_rounds}"
                    + (" (long-term)" if long_term else "")), True

        results = []
        completed_signatures = set()
        fail_streak = {}
        pending_mutations = 0
        supervisor_rounds = 0
        last_text = ""
        ctx = {"provider": provider, "model": model}

        for round_ in range(max_rounds):
            if cancel.is_cancelled():
                raise TaskCancelled()

            messages = self._compact_context(messages, adapter)

            # Round-budget nudge near the end
            if max_rounds > 15 and round_ in (max_rounds - 10, max_rounds - 5):
                nudge = (f"You are on round {round_ + 1} of {max_rounds}. "
                         f"Wrap up now: call task_complete with what you have, "
                         f"or ask_user if blocked.")
                if adapter == "anthropic":
                    if messages and messages[-1].get("role") == "user" and \
                            isinstance(messages[-1].get("content"), list):
                        messages[-1]["content"].append(
                            {"type": "text", "text": nudge})
                    else:
                        messages.append({"role": "user", "content": nudge})
                elif adapter == "gemini":
                    if messages and messages[-1].get("role") == "user" and \
                            isinstance(messages[-1].get("parts"), list):
                        messages[-1]["parts"].append({"text": nudge})
                    else:
                        messages.append({"role": "user",
                                         "parts": [{"text": nudge}]})
                else:
                    messages.append({"role": "user", "content": nudge})

            self._ui("phase", f"Thinking (round {round_ + 1}/{max_rounds})…")
            try:
                resp = call_llm_tools(provider, key, model, system,
                                      messages, tools,
                                      cancel_token=cancel, perf=self.perf)
            except LLMError as e:
                return f"✕ LLM error: {e}", False

            text = resp.get("text")
            if text:
                last_text = text
                self._ui("stream", text)

            if resp["type"] == "text":
                summary = text or "(model returned no text)"
                self._finalize_memory(name, user_input, summary, results)
                return summary, True

            # Append assistant turn (provider-specific)
            if adapter == "openai":
                assistant_msg = {"role": "assistant",
                                 "content": text or "",
                                 "tool_calls": [
                                     {"id": c["id"], "type": "function",
                                      "function": {"name": c["name"],
                                                   "arguments": json.dumps(c["args"])}}
                                     for c in resp["calls"]]}
                messages.append(assistant_msg)
            elif adapter == "anthropic":
                assistant_content = []
                if text:
                    assistant_content.append({"type": "text", "text": text})
                for c in resp["calls"]:
                    assistant_content.append({"type": "tool_use",
                                              "id": c["id"],
                                              "name": c["name"],
                                              "input": c["args"]})
                messages.append({"role": "assistant",
                                 "content": assistant_content})
            elif adapter == "gemini":
                parts = []
                if text:
                    parts.append({"text": text})
                for c in resp["calls"]:
                    parts.append({"functionCall": {"name": c["name"],
                                                   "args": c["args"]}})
                messages.append({"role": "model", "parts": parts})

            pending_vision = []

            for call in resp["calls"]:
                cname = call["name"]
                cargs = call["args"]
                self._ui("step", (round_ + 1, max_rounds,
                                  f"{cname}({_compact_args(cargs)})", "running"))

                if cname == "task_complete":
                    if self.supervisor_enabled() and pending_mutations > 0 \
                            and supervisor_rounds < 1:
                        supervisor_rounds += 1
                        self._append_tool_result(
                            messages, adapter, call,
                            f"Supervisor: {pending_mutations} mutating "
                            f"action(s) executed without verification. "
                            f"Before completing, verify the final state using "
                            f"assert_file, assert_cmd, assert_http, "
                            f"assert_window, read_screen, or read_file. "
                            f"Then call task_complete again.")
                        continue
                    summary = cargs.get("summary", text or "Task complete.")
                    self._finalize_memory(name, user_input, summary, results)
                    return summary, True

                if cname == "ask_user":
                    q = cargs.get("question", "Please clarify.")
                    ans = self.confirm.ask_input("Agent needs input", q) or ""
                    tool_result = f"User replied: {ans}"
                    self._append_tool_result(messages, adapter, call, tool_result)
                    continue

                sig = (cname, json.dumps(cargs, sort_keys=True))
                if sig in completed_signatures:
                    tool_result = ("Already completed earlier — "
                                   "avoid repeating identical calls.")
                    self._append_tool_result(messages, adapter, call, tool_result)
                    continue

                ok, out = self._dispatch_tool(call, cancel, context=ctx)

                if ok and isinstance(out, dict) and "_vision" in out:
                    v = out["_vision"]
                    results.append((cname, True,
                                    v.get("summary", "image")[:200]))
                    self._ui("step", (round_ + 1, max_rounds,
                                      f"{cname}", "ok"))
                    if adapter == "openai":
                        messages.append({
                            "role": "tool", "tool_call_id": call["id"],
                            "content": v.get("summary", "Image captured")})
                        pending_vision.append(v)
                    else:
                        self._append_tool_result(messages, adapter, call, out)
                    if cname in VERIFY_TOOLS and pending_mutations > 0:
                        pending_mutations = 0
                    continue

                results.append((cname, ok, str(out)[:500]))
                self._ui("step", (round_ + 1, max_rounds,
                                  f"{cname}", "ok" if ok else "fail"))

                if ok:
                    fail_streak.pop(cname, None)
                else:
                    entry = fail_streak.setdefault(
                        cname, {"count": 0, "last_args": None})
                    sig_s = json.dumps(cargs, sort_keys=True)
                    if entry["last_args"] != sig_s:
                        entry["count"] += 1
                        entry["last_args"] = sig_s
                    if entry["count"] >= 3:
                        fail_streak.pop(cname, None)
                        completed_signatures.add(sig)
                        self._append_tool_result(
                            messages, adapter, call,
                            f"⚠ CIRCUIT BREAKER: '{cname}' has failed "
                            f"{entry['count']} times with different arguments. "
                            f"You MUST change strategy: try a different tool "
                            f"or call ask_user.")
                        continue

                if not ok and PERMANENT_ERR.search(str(out)):
                    options = (["Retry", "Cancel"] if self.strict_mode()
                               else ["Retry", "Skip", "Cancel"])
                    choice = self.confirm.ask_choice(
                        f"Step failed: {cname}",
                        f"{cname} failed:\n{str(out)[:600]}",
                        options)
                    if choice == "Retry":
                        ok, out = self._dispatch_tool(call, cancel,
                                                       context=ctx)
                        results.append((cname, ok, str(out)[:500]))
                    elif choice == "Cancel":
                        raise TaskCancelled()
                    else:
                        tool_result = f"[SKIPPED by user] {out}"
                        self._append_tool_result(messages, adapter, call,
                                                 tool_result)
                        continue

                if ok:
                    completed_signatures.add(sig)
                    if cname in MUTATING_TOOLS:
                        pending_mutations += 1
                    if cname in VERIFY_TOOLS and pending_mutations > 0:
                        pending_mutations = 0

                tool_result = out if ok else f"ERROR: {out}"
                self._append_tool_result(messages, adapter, call, tool_result)

            if pending_vision and adapter == "openai":
                content = [{"type": "text",
                            "text": "Attached image(s) from the tool result:"}]
                for v in pending_vision:
                    content.append({
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{v['mime']};base64,{v['b64']}"
                        },
                    })
                messages.append({"role": "user", "content": content})

        if last_text.strip():
            summary = (last_text.strip()
                       + f"\n\n_Stopped at max rounds ({max_rounds}) — "
                       f"partial result._")
            self._finalize_memory(name, user_input, summary, results)
            return summary, True
        return f"✕ Reached max rounds ({max_rounds}) without task_complete.", False

    def _dispatch_tool(self, call, cancel, context=None):
        name = call["name"]
        args = call.get("args") or {}
        # Unknown tools (plugins / MCP) must not inherit "read" — that would
        # let them skip the confirmation gate. Fail safe.
        cap = CAPABILITIES.get(name, "write")

        if cap in ("exec", "privileged", "write") and not self.confirm.auto_yes \
                and not self.settings.get("auto_confirm", False):
            if cap == "privileged" or (cap == "exec" and name != "shell"):
                preview = json.dumps(args, default=str)[:600]
                if not self.confirm.ask(f"Allow {cap}?",
                                        f"{name}\n{preview}"):
                    AuditLog.write(cap, name, args, False, "denied by policy")
                    return False, "denied by capability policy"

        t0 = time.time()
        try:
            if name in self.plugin_mgr.by_name:
                ok, out = self.plugin_mgr.call(name, args)
            elif "." in name and name in self.mcp_mgr._tool_index:
                ok, out = self.mcp_mgr.call(name, args)
            else:
                ok, out = self._dispatch_core(name, args, cancel,
                                              context=context)
        except TaskCancelled:
            raise
        except Exception as e:
            ok, out = False, f"{type(e).__name__}: {e}"
        finally:
            self.perf.record_action(name, (time.time() - t0) * 1000, ok)
            if cap in ("exec", "privileged"):
                log_out = str(out)
                if isinstance(out, dict) and "_vision" in out:
                    log_out = out["_vision"].get("summary", "(image)")
                AuditLog.write(cap, name, args, ok, log_out[:300])
        return ok, out

    def _dispatch_core(self, name, args, cancel, context=None):
        ctx = context or {}

        if name == "shell":
            argv = args.get("argv")
            if argv and isinstance(argv, list):
                return _run([str(a) for a in argv],
                            timeout=int(args.get("timeout", 120)),
                            cancel_token=cancel)
            return _run(args.get("command", ""),
                        timeout=int(args.get("timeout", 120)),
                        cancel_token=cancel, shell=True)
        if name == "read_file":
            return FileTools.read_file(args.get("path", ""))
        if name == "write_file":
            return FileTools.write_file(args.get("path", ""),
                                        args.get("content", ""))
        if name == "patch_file":
            return FileTools.patch_file(args.get("path", ""),
                                        args.get("old", ""),
                                        args.get("new", ""),
                                        args.get("count", 1))
        if name == "list_dir":
            return FileTools.list_dir(args.get("path", "."),
                                      args.get("recursive", False))
        if name == "search_files":
            return FileTools.search_files(args.get("path", "."),
                                          args.get("pattern", ""),
                                          args.get("glob", "*"),
                                          args.get("max", 200))
        if name == "open_url":
            return Launcher.open_path(args.get("url", ""))
        if name == "launch_app":
            return Launcher.launch_app(args.get("name", ""))
        if name == "screenshot":
            p = args.get("path") or os.path.expanduser(
                f"~/screenshot_{int(time.time())}.png")
            out, msg = HumanDesktop.screenshot(p)
            return bool(out), msg if not out else f"saved: {p}"
        if name == "read_screen":
            return True, HumanDesktop.read_screen_text()
        if name == "type_text":
            return HumanDesktop.type_text(args.get("text", ""))
        if name == "press_key":
            return HumanDesktop.press_key(args.get("combo", ""))
        if name == "click":
            btn = args.get("button", "left")
            if btn in ("left", "right", "middle"):
                return HumanDesktop.click(btn, args.get("x"), args.get("y"),
                                          args.get("count", 1))
            return HumanDesktop.click(int(btn), args.get("x"),
                                      args.get("y"), args.get("count", 1))
        if name == "list_windows":
            out, err = HumanDesktop.list_windows()
            return (err is None), (out if err is None else err)
        if name == "clipboard_get":
            return True, Clipboard.get()
        if name == "clipboard_set":
            return Clipboard.set(args.get("text", ""))
        if name == "notify":
            return TermuxBridge.notify(args.get("title", "AI Agent"),
                                       args.get("text", ""))
        if name == "http_request":
            return HttpTools.request(
                args.get("method", "GET"), args.get("url", ""),
                headers=args.get("headers"),
                json_body=args.get("json"),
                data=args.get("data"),
                timeout=args.get("timeout", 30))
        if name == "list_procs":
            return ProcessTools.list_procs(args.get("pattern", ""))
        if name == "check_port":
            return ProcessTools.check_port(args.get("host", "127.0.0.1"),
                                           args.get("port", 0))
        if name == "wait":
            secs = float(args.get("seconds", 1))
            end = time.time() + secs
            while time.time() < end:
                if cancel:
                    cancel.check()
                time.sleep(min(0.15, max(0.0, end - time.time())))
            return True, "waited"
        if name == "assert_file":
            return Asserts.assert_file(
                args.get("path", ""), args.get("exists", True),
                args.get("contains"), args.get("regex"))
        if name == "assert_cmd":
            return Asserts.assert_cmd(args.get("command", ""),
                                      args.get("expect_exit", 0),
                                      args.get("contains"),
                                      args.get("timeout", 30),
                                      cancel_token=cancel)
        if name == "assert_window":
            return Asserts.assert_window(args.get("title", ""))
        if name == "assert_http":
            return Asserts.assert_http(args.get("url", ""),
                                       args.get("status", 200),
                                       args.get("contains"),
                                       args.get("timeout", 20))
        if name == "web_search":
            return WebTools.search(args.get("query", ""),
                                   args.get("max_results", 8))
        if name == "web_fetch":
            return WebTools.fetch(args.get("url", ""),
                                  args.get("extract_links", True),
                                  args.get("max_chars", 8000))
        if name == "browser_action":
            return BrowserSession.action(
                args.get("action", ""),
                url=args.get("url", ""),
                selector=args.get("selector", ""),
                value=args.get("value", ""),
                key=args.get("key", ""),
                path=args.get("path"))

        if name == "see_screen":
            provider = ctx.get("provider", "")
            model = ctx.get("model", "")
            if not _model_supports_vision(provider, model):
                return False, (
                    f"Model '{model}' does not support vision. "
                    f"Use a vision-capable model such as gpt-4o, "
                    f"claude-sonnet-4-5, or gemini-1.5-pro.")
            p, msg = HumanDesktop.screenshot()
            if not p:
                return False, f"screenshot failed: {msg}"
            try:
                with open(p, "rb") as f:
                    raw = f.read()
                b64, mime = _encode_image_for_vision(
                    raw, int(args.get("max_width", 1024)))
                return True, {
                    "_vision": {
                        "b64": b64, "mime": mime,
                        "summary": "Screen captured as image",
                    }
                }
            except Exception as e:
                return False, f"encode failed: {e}"
            finally:
                try:
                    os.remove(p)
                except Exception:
                    pass

        if name == "view_image":
            provider = ctx.get("provider", "")
            model = ctx.get("model", "")
            if not _model_supports_vision(provider, model):
                return False, (
                    f"Model '{model}' does not support vision. "
                    f"Use a vision-capable model such as gpt-4o, "
                    f"claude-sonnet-4-5, or gemini-1.5-pro.")
            path = os.path.expanduser(args.get("path", ""))
            if not path:
                return False, "path is required"
            if not os.path.exists(path):
                return False, f"file not found: {path}"
            try:
                with open(path, "rb") as f:
                    raw = f.read()
                b64, mime = _encode_image_for_vision(
                    raw, int(args.get("max_width", 1024)))
                return True, {
                    "_vision": {
                        "b64": b64, "mime": mime,
                        "summary": f"Image loaded: {path}",
                    }
                }
            except Exception as e:
                return False, f"encode failed: {e}"

        return False, f"unknown tool: {name}"

    @staticmethod
    def _append_tool_result(messages, adapter, call, result):
        if isinstance(result, dict) and "_vision" in result:
            v = result["_vision"]
            b64 = v.get("b64", "")
            mime = v.get("mime", "image/png")
            summary = v.get("summary", "image")

            if adapter == "anthropic":
                messages.append({
                    "role": "user",
                    "content": [{
                        "type": "tool_result",
                        "tool_use_id": call["id"],
                        "content": [
                            {"type": "text", "text": summary},
                            {"type": "image",
                             "source": {
                                 "type": "base64",
                                 "media_type": mime,
                                 "data": b64,
                             }},
                        ],
                    }],
                })
                return

            if adapter == "gemini":
                messages.append({
                    "role": "user",
                    "parts": [
                        {"functionResponse": {
                            "name": call["name"],
                            "response": {"result": summary}}},
                        {"inlineData": {"mimeType": mime, "data": b64}},
                    ],
                })
                return

            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": summary})
            messages.append({"role": "user", "content": [
                {"type": "text", "text": "Image attached:"},
                {"type": "image_url", "image_url": {
                    "url": f"data:{mime};base64,{b64}"}},
            ]})
            return

        if adapter == "openai":
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": str(result)[:8000]})
        elif adapter == "anthropic":
            messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": call["id"],
                 "content": str(result)[:8000]}]})
        elif adapter == "gemini":
            messages.append({"role": "user", "parts": [
                {"functionResponse": {"name": call["name"],
                                      "response": {"result": str(result)[:8000]}}}]})

    def _finalize_memory(self, name, user_input, summary, results):
        mem = self.get_memory(name)
        if mem:
            mem.add("user", user_input)
            mem.add("assistant", summary)
        self._record_session(name, user_input, summary)

    def _record_session(self, agent_name, user_input, reply):
        """Mirror the exchange into the active session (for the session list)."""
        try:
            ses = self.sessions.current()
            if not ses:
                return
            ses.add("user", user_input)
            ses.add("assistant", reply)
            if not ses.agent:
                ses.agent = agent_name
            if ses.title in ("", "New session", "Main"):
                t = " ".join(str(user_input).split())[:40]
                if t:
                    ses.title = t
            self.sessions.save()
        except Exception as e:
            logging.warning(f"session record failed: {e}")

def _compact_args(args):
    try:
        s = json.dumps(args, default=str)
        return s if len(s) < 80 else s[:77] + "…"
    except Exception:
        return str(args)[:80]
