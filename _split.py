#!/usr/bin/env python3
"""
Line-exact splitter for appv2.py -> core/tools/plugins/brain/ui.
READ-ONLY on the source: it copies text slices verbatim, never rewrites logic.
Run with --check to only report coverage.
"""
import ast, os, sys

OUT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(OUT, "..", "appv2.py")

src = open(SRC, encoding="utf-8").read()
lines = src.splitlines(keepends=True)
tree = ast.parse(src)


def span(node):
    start = node.lineno
    if getattr(node, "decorator_list", None):
        start = min(d.lineno for d in node.decorator_list)
    return start, node.end_lineno


items = {}
imports_span = None
for node in tree.body:
    if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        items[node.name] = span(node)
    elif isinstance(node, (ast.Import, ast.ImportFrom)):
        s, e = span(node)
        imports_span = (min(imports_span[0], s), max(imports_span[1], e)) if imports_span else (s, e)
    elif isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for t in targets:
            if isinstance(t, ast.Name):
                items[t.id] = span(node)


def grab(name):
    s, e = items[name]
    i = s - 2
    while i >= 0 and lines[i].lstrip().startswith("#"):
        s = i + 1
        i -= 1
    return "".join(lines[s - 1:e])


CORE = ["VERSION", "THEME", "_OS", "UI_FONT", "UI_FONT_SMALL", "UI_FONT_BOLD",
        "UI_FONT_LARGE", "UI_FONT_TITLE", "MONO_FONT", "MONO_FONT_BOLD",
        "PROVIDER_META", "BASE_DIR", "CONFIG_FILE", "SETTINGS_FILE",
        "MEMORY_DIR", "TEMPLATES_FILE", "HISTORY_FILE", "AUDIT_FILE",
        "PLUGIN_DIR", "MCP_CONFIG", "SCHEDULES_FILE", "SESSIONS_FILE",
        "SESSIONS_DIR", "LOG_FILE", "DEBOUNCE_INTERVAL", "DEBOUNCE_SYNC_EVERY",
        "_HTTP_SESSION", "_HTTP_LOCK",
        "is_termux", "has_display", "_read_os_release", "_x11_env",
        "shlex_quote", "has_tool", "atomic_write_text", "atomic_write_json",
        "redact", "_safe_filename", "_sanitize_tool_name", "SystemInfo",
        "TaskCancelled", "CancelToken", "PerfMonitor", "DebouncedTicker",
        "_TriggerShim", "_BatchGroup", "_DebouncedWriter", "ConversationMemory",
        "Session", "SessionStore", "HistoryStore", "TemplateStore", "AuditLog",
        "_memory_save_now"]

TOOLS = ["_run", "safe_spawn", "Launcher", "HumanDesktop", "Clipboard",
         "TermuxBridge", "FileTools", "HttpTools", "ProcessTools", "Asserts",
         "WebTools", "BrowserSession", "_encode_image_for_vision",
         "_model_supports_vision", "http_session", "http_post", "http_get"]

PLUGINS = ["Plugin", "_ToolAdapter", "_DictTool", "_MethodTool",
           "PluginManager", "MCPClient", "MCPManager", "RealtimeServer",
           "CAPABILITIES", "MUTATING_TOOLS", "VERIFY_TOOLS"]

BRAIN = ["TOOL_SCHEMAS", "AGENTIC_SYSTEM_PROMPT", "WEB_RESEARCHER_SYSTEM_PROMPT",
         "DESTRUCTIVE_RE", "PERMANENT_ERR", "_openai_tools", "_anthropic_tools",
         "_gemini_tools", "LLMError", "call_llm_tools", "ConfirmationBroker",
         "TaskMonitor", "_notify_schedule_done", "ScheduleStore", "Scheduler",
         "AgentManager", "_compact_args"]

UI = ["apply_theme", "windowing_system", "_flash_topmost", "ensure_front",
      "present_modal", "wire_modal_close", "_fit_window",
      "_install_click_to_raise", "install_click_focus_fix",
      "install_frameless_focus", "_invoke", "_flash_pressed", "_dispatchable",
      "_replay_click", "_WS_CACHE", "_REPLAYING", "_INTERACTIVE_CLASSES",
      "mk_text", "mk_scrolled_text",
      "ScrollableFrame", "ProvidersWindow", "_test_key", "PluginsWindow",
      "AgentDialog", "HistoryWindow", "ScheduleDialog", "ScheduleWindow",
      "AIAgentApp", "flush_all_stores"]

MAIN = ["selftest", "_selftest_poller_chain", "_selftest_replay_no_invoke",
        "_selftest_debounce", "_selftest_broker_poll", "_selftest_tools_and_focus",
        "headless", "main"]

assigned = {}
for bucket, names in (("core", CORE), ("tools", TOOLS), ("plugins", PLUGINS),
                      ("brain", BRAIN), ("ui", UI), ("main", MAIN)):
    for n in names:
        if n not in items:
            print("MISSING:", n)
            continue
        if n in assigned:
            print("DUPLICATE:", n, assigned[n], bucket)
        assigned[n] = bucket

unassigned = [n for n in items if n not in assigned]
print("total top-level defs:", len(items), "assigned:", len(assigned))
print("unassigned:", unassigned)
if "--check" in sys.argv:
    sys.exit(0)

BASE_IMPORTS = """import os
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
"""

OPTIONAL = """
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
"""

TK = """
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
"""


PRIV = """# ---------------------------------------------------------------------------
# Explicit private re-exports (star-import skips _names)
# ---------------------------------------------------------------------------
from core import (_BatchGroup, _DebouncedWriter, _HTTP_LOCK, _HTTP_SESSION,  # noqa: F401
                  _OS, _TriggerShim, _memory_save_now, _read_os_release,
                  _safe_filename, _sanitize_tool_name, _x11_env)
"""
PRIV_TOOLS = """from tools import (_encode_image_for_vision, _model_supports_vision,  # noqa: F401
                   _run)
"""
PRIV_PLUGINS = """from plugins import (_DictTool, _MethodTool, _ToolAdapter)  # noqa: F401
"""
PRIV_BRAIN = """from brain import (_anthropic_tools, _compact_args, _gemini_tools,  # noqa: F401
                   _notify_schedule_done, _openai_tools)
"""
PRIV_UI = """from ui import (_HTTP_LOCK, _HTTP_SESSION, _INTERACTIVE_CLASSES,  # noqa: F401
                _REPLAYING, _WS_CACHE, _dispatchable, _fit_window,
                _flash_pressed, _flash_topmost, _install_click_to_raise,
                _invoke, _replay_click, _test_key)
"""
PRIV_MAIN = """from main import (_selftest_broker_poll, _selftest_debounce,  # noqa: F401
                  _selftest_poller_chain, _selftest_replay_no_invoke,
                  _selftest_tools_and_focus)
"""

# ---------------------------------------------------------------------------
# Source-scanning self-tests: the original checks read __file__. After the
# split the app text lives across six modules, so expose a combined view.
# Same text, same assertions - only the location changes.
# ---------------------------------------------------------------------------
SRC_VIEW = '''

def _combined_source():
    """Return the joined source of all UI2 modules.

    The original appv2.py self-tests regex-scan their own file. After the
    split, the code they describe lives across several modules, so they read
    this combined view instead. Content is unchanged - nothing is filtered.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    order = ("core.py", "tools.py", "plugins.py", "brain.py", "ui.py", "main.py")
    chunks = []
    for name in order:
        path = os.path.join(here, name)
        try:
            with open(path, encoding="utf-8") as fh:
                chunks.append(fh.read())
        except OSError:
            pass
    return "\\n".join(chunks)
'''

TOOLS_IMPORTS = PRIV
PLUGINS_IMPORTS = PRIV + "\nfrom tools import *  # noqa: F401,F403\nimport tools\n" + PRIV_TOOLS
BRAIN_IMPORTS = PLUGINS_IMPORTS + "from plugins import *  # noqa: F401,F403\nfrom tools import *  # noqa: F401,F403\n"
UI_IMPORTS = BRAIN_IMPORTS + "from plugins import *  # noqa: F401,F403\nfrom brain import *  # noqa: F401,F403\n"
MAIN_IMPORTS = UI_IMPORTS + "from brain import *  # noqa: F401,F403\n" + PRIV_BRAIN + "from ui import *  # noqa: F401,F403\nimport ui\n" + PRIV_UI


def section(bucket, names, title):
    parts = [f"\n\n# {'=' * 71}\n# SECTION: {title}\n# {'=' * 71}\n"]
    for n in names:
        if n in items:
            parts.append("\n" + grab(n))
    return "".join(parts)


# ------------------------------------------------------------------ core.py
core_header = ('"""core.py - shared nouns, constants, config paths, stores.\n'
               'Extracted verbatim from appv2.py. No UI widgets, no agent loop."""\n')
core_ns_imports = """
from collections import OrderedDict
"""
core_mkdirs = """

os.makedirs(BASE_DIR, exist_ok=True)
os.makedirs(MEMORY_DIR, exist_ok=True)
os.makedirs(PLUGIN_DIR, exist_ok=True)
os.makedirs(SESSIONS_DIR, exist_ok=True)

logging.basicConfig(filename=LOG_FILE, level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
"""

files = {}
files["core.py"] = (
    core_header
    + BASE_IMPORTS
    + core_ns_imports
    + OPTIONAL
    + section("core", [n for n in CORE if n in
                       ("VERSION", "THEME", "UI_FONT", "UI_FONT_SMALL",
                        "UI_FONT_BOLD", "UI_FONT_LARGE", "UI_FONT_TITLE",
                        "MONO_FONT", "MONO_FONT_BOLD", "PROVIDER_META")],
              "Constants / theme / provider metadata")
    + "\n\n_OS = platform.system()\nif _OS == \"Windows\":\n    _UI_FAMILY = \"Segoe UI\"\n    _MONO_FAMILY = \"Consolas\"\nelif _OS == \"Darwin\":\n    _UI_FAMILY = \"SF Pro Text\"\n    _MONO_FAMILY = \"Menlo\"\nelse:\n    _UI_FAMILY = \"DejaVu Sans\"\n    _MONO_FAMILY = \"DejaVu Sans Mono\"\n"
    + "\nUI_FONT        = (_UI_FAMILY, 10)\nUI_FONT_SMALL  = (_UI_FAMILY, 9)\nUI_FONT_BOLD   = (_UI_FAMILY, 10, \"bold\")\nUI_FONT_LARGE  = (_UI_FAMILY, 12, \"bold\")\nUI_FONT_TITLE  = (_UI_FAMILY, 16, \"bold\")\nMONO_FONT      = (_MONO_FAMILY, 9)\nMONO_FONT_BOLD = (_MONO_FAMILY, 9, \"bold\")\n"
)

# The font/theme block above must come from the ORIGINAL to stay verbatim.
# Rebuild core cleanly: constants come straight from source spans.
core_parts = [core_header, BASE_IMPORTS, core_ns_imports, OPTIONAL]
core_parts.append("\n\n# ---------------------------------------------------------------------\n"
                  "# Constants (verbatim from appv2.py)\n"
                  "# ---------------------------------------------------------------------\n")
core_parts.append(grab("VERSION"))
core_parts.append("\n")
core_parts.append(grab("THEME"))
core_parts.append("\n" + "".join(lines[items["_OS"][0] - 1:items["MONO_FONT_BOLD"][1]]))
core_parts.append("\n" + grab("PROVIDER_META"))
core_parts.append("\n" + grab("DEBOUNCE_INTERVAL"))
core_parts.append("\n" + grab("DEBOUNCE_SYNC_EVERY"))

core_parts.append("\n\n# ---------------------------------------------------------------------\n"
                  "# Paths (verbatim)\n"
                  "# ---------------------------------------------------------------------\n")
for k in ("BASE_DIR", "CONFIG_FILE", "SETTINGS_FILE", "MEMORY_DIR",
          "TEMPLATES_FILE", "HISTORY_FILE", "AUDIT_FILE", "PLUGIN_DIR",
          "MCP_CONFIG", "SCHEDULES_FILE", "SESSIONS_FILE", "SESSIONS_DIR",
          "LOG_FILE"):
    core_parts.append(grab(k) + "\n")
core_parts.append(core_mkdirs)
core_parts.append("\n" + grab("_HTTP_SESSION") + "\n" + grab("_HTTP_LOCK") + "\n")

core_parts.append(section("core", ["is_termux", "has_display", "_read_os_release",
                                   "_x11_env", "shlex_quote", "has_tool",
                                   "atomic_write_text", "atomic_write_json",
                                   "redact", "_safe_filename",
                                   "_sanitize_tool_name", "SystemInfo",
                                   "TaskCancelled", "CancelToken",
                                   "PerfMonitor", "DebouncedTicker",
                                   "_TriggerShim", "_BatchGroup",
                                   "_DebouncedWriter", "ConversationMemory",
                                   "Session", "SessionStore", "HistoryStore",
                                   "TemplateStore", "AuditLog",
                                   "_memory_save_now"],
                    "Helpers, run-state nouns, memory and stores"))
files["core.py"] = "".join(core_parts)

# ---------------------------------------------------------------- tools.py
files["tools.py"] = (
    '"""tools.py - tool implementations (files, http, process, web, desktop).\n'
    'Extracted verbatim from appv2.py. Imports core only."""\n'
    + BASE_IMPORTS + OPTIONAL
    + "\nfrom core import *  # noqa: F401,F403\nimport core\n"
    + TOOLS_IMPORTS
    + section("tools", TOOLS, "Tool implementations")
)

# -------------------------------------------------------------- plugins.py
files["plugins.py"] = (
    '"""plugins.py - plugin system, MCP client/manager, realtime server.\n'
    'Extracted verbatim from appv2.py. Imports core + tools."""\n'
    + BASE_IMPORTS + OPTIONAL
    + "\nfrom core import *  # noqa: F401,F403\nimport core\n"
    + PLUGINS_IMPORTS
    + section("plugins", PLUGINS, "Plugins / MCP / realtime")
)

# ---------------------------------------------------------------- brain.py
files["brain.py"] = (
    '"""brain.py - LLM adapters, agent loop, scheduler, monitor, broker.\n'
    'Extracted verbatim from appv2.py. Imports core, tools, plugins."""\n'
    + BASE_IMPORTS + OPTIONAL + TK
    + "\nfrom core import *  # noqa: F401,F403\nimport core\n"
    + BRAIN_IMPORTS
    + section("brain", BRAIN, "LLM + agent brain")
)

# ------------------------------------------------------------------- ui.py
files["ui.py"] = (
    '"""ui.py - tkinter interface: theme, windows, dialogs, main app.\n'
    'Extracted verbatim from appv2.py. The only file you should need to edit\n'
    'to change the look of the app."""\n'
    + BASE_IMPORTS + OPTIONAL + TK
    + "\nfrom core import *  # noqa: F401,F403\nimport core\n"
    + UI_IMPORTS
    + section("ui", UI, "Interface")
)

for name, text in files.items():
    with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
        f.write(text)
    print("wrote", name, len(text.splitlines()), "lines")

# ---------------------------------------------------------------- main.py
main_header = ('"""main.py - entry point for TMX UI2.\n\n'
               'Usage:\n'
               '    python3 main.py               # GUI\n'
               '    python3 main.py --selftest    # no-API sanity check\n'
               '    python3 main.py --headless --agent "Auto-Pilot (Agentic)" --input "..."\n\n'
               'Behaviour is identical to appv2.py: this file only re-threads the\n'
               'original entry functions through the split modules.\n"""\n')
main_text = (
    main_header
    + BASE_IMPORTS + OPTIONAL + TK
    + "\nfrom core import *  # noqa: F401,F403\nimport core\n"
    + MAIN_IMPORTS
    + section("main", MAIN, "Entry points (verbatim from appv2.py)")
    + SRC_VIEW
    + '\n\nif __name__ == "__main__":\n    main()\n'
)
with open(os.path.join(OUT, "main.py"), "w", encoding="utf-8") as f:
    f.write(main_text)
print("wrote main.py", len(main_text.splitlines()), "lines")
