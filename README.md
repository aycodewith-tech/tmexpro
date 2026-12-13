# TMEXpro

An AI automation suite with four front-ends over one shared engine: a **browser
app** (recommended), a desktop GUI, a terminal-styled GUI, and a pure CLI.

Every agent, tool, plugin, MCP server, setting, provider, session, schedule and
template is driven through the same `AgentManager` / `PluginManager` /
`MCPManager` objects — so all entry points stay in sync automatically.


---
## Installation

```bash
git clone https://github.com/aycodewith-tech/tmexpro.git
cd tmexpro

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt   # or: pip install requests

# Optional extras
pip install aiohttp beautifulsoup4 playwright
playwright install chromium
```
---

## Start here 
 `python3 web.py` : for Windows, MAC, Linux
 `python3 termux.py` : for android or Termux users
 `python3 terminal.py` : for Windows, MAC, Linux, android or Termux users
 

`web.py` is the main app. It runs the full SMEX engine in-process and opens it in
a **Chrome app window**

```sh
python3 web.py
```

That single command starts a local server, finds a free port, launches Chrome as
a standalone app window, and drops you into the chat.

**Why it is the recommended entry point**

- **One dependency, not none.** `web.py` needs **Flask** (`python3 -m pip
  install flask`); everything else in the suite is standard library only. If
  Flask is missing, `web.py` exits immediately and tells you the install command.
  Verified with Flask 3.1.2 on Python 3.
- **Same engine, no fork.** `web.py` imports `brain.AgentManager`, `core`, and
  `plugins` and calls them directly. It does **not** reimplement agent logic,
  which is why the CLI, the desktop GUI and the browser app all behave
  identically.
- **Works where tkinter does not.** Termux, headless Linux, and locked-down
  machines that ship Python without Tk still get a full UI.
- **Nothing to install at the client end.** If Chrome is missing it falls back
  to pywebview, then to your default browser.

### `web.py` flags

```sh
python3 web.py                        # Chrome app window, auto port from 8765
python3 web.py --port 9000            # pin the starting port
python3 web.py --browser chrome       # force Chrome (default: auto)
python3 web.py --browser webview      # force pywebview, if installed
python3 web.py --browser default      # use the system default browser tab
python3 web.py --browser none         # serve only; print the URL, open nothing
python3 web.py --no-open              # start the server without launching a client
python3 web.py --debug                # verbose request logging
```

`--port` is a **starting** port, not a hard bind. If 8765 is taken it tries
8766, 8767, and so on up to 40 higher. The port actually chosen is printed on
startup — **read that line**, because it is the only notice you get that the port
shifted:

```
[web] TMEX 2027.5 serving on http://127.0.0.1:8766/
```

To force an exact port, free it first or pass one you know is available.

### What the browser app covers

Every window from the desktop GUI has a web equivalent, driven by the same
engine calls:

| Panel | What it drives |
|---|---|
| **Chat** | Agent picker, streamed replies, in-browser Allow/Deny for shell confirmations, Stop button, file upload |
| **Providers / Keys & Behavior** | Per-provider API keys, Test and Test All per model, all behaviour toggles and numeric settings |
| **Plugins & MCP** | Reload, drop-to-import `.py` plugins, MCP server list and status |
| **History & Templates** | Run history with timestamps and captured output, template save/apply |
| **Schedules** | Create, edit, run-now, enable/disable, delete |
| **Agents** | Add, edit, delete, with type-conditional fields |
| **Tasks & Perf** | Live task monitor and performance counters |

### File upload

The attach button (or drag-and-drop) sends the file to the local server, which
saves it to `~/.ai_agents_2027/web_uploads/` and hands the path to the agent as
part of your prompt. Nothing is uploaded off the machine — the server is bound
to `127.0.0.1`.

### Stopping a running agent

Press **■**. Each run gets its own cancel token, so Stop kills the run you are
looking at even if a schedule fired in the background and took the engine's
shared token. Live subprocesses receive SIGTERM, then SIGKILL if they ignore it.

---

## Other entry points

| File | Lines | What it is |
|---|---|---|
| `web.py` | 2,607 | **Main app. Browser front-end** — Chrome app window, DeepSeek-style chat UI, full settings/agents/schedules panels, file upload. |
| `smex.py` | 2,644 | Terminal-styled desktop window. Dark scanline aesthetic, block-art banner, button deck, slash-command line (`/run`, `/agent`, `/settings`, `/plugins`, `/mcp`), optional real-PTY shell tab. |
| `main.py` | 711 | Desktop GUI entry point. `main()`, `headless()`, `selftest()`. |
| `terminal.py` | 1,973 | Pure CLI / REPL companion. No GUI needed. |

## Engine modules

Shared by every entry point and not meant to be run directly:

| File | What it holds |
|---|---|
| `core.py` | Constants, theme, paths, `CancelToken`, `Session`, memory, the four stores. **No UI, no agent loop.** |
| `tools.py` | `FileTools`, `HttpTools`, `ProcessTools`, `WebTools`, `Clipboard`, `TermuxBridge`, `Launcher`, `SystemInfo`, … |
| `plugins.py` | `Plugin`, `PluginManager`, `MCPClient`, `MCPManager`, `RealtimeServer` |
| `brain.py` | LLM adapters, `call_llm_tools`, `AgentManager`, `Scheduler`, `TaskMonitor`, `ConfirmationBroker` |
| `ui.py` | `AIAgentApp` and every window/dialog/theme helper — **edit this to change the desktop look** |
| `tui.py` | Text-UI design system used by `terminal.py` |
| `ui_manager.py` | Management UI helpers |

Dependencies flow one way only: `core → tools → plugins → brain → ui → main`.
There are no backwards imports. `web.py` sits beside `main.py` and imports
downward into that chain; it is not imported by the engine.

---

## Requirements

- Python 3.8+ (verified on macOS 24.6, x86_64 with Python 3.13-class `sys.version`)
- **Flask** for `web.py` only: `python3 -m pip install flask` (verified: 3.1.2).
  It is the *only* third-party dependency in the project.
- Everything else — including `main.py`, `smex.py`, `terminal.py` — is standard
  library only, **no `pip install` required**
- A browser for `web.py`. Chrome is preferred and auto-detected at
  `/Applications/Google Chrome.app`; otherwise pywebview if installed, otherwise
  your default browser.
- `tkinter` for the desktop entry points (`main.py`, `smex.py` GUI mode). It
  ships with python.org builds on macOS and Windows. On Linux/Termux install it
  via your package manager, or use `web.py` / `terminal.py`, which need no GUI.

---

## Quick start

```sh
# Browser app — recommended
python3 web.py

# Desktop GUI
python3 main.py

# Terminal-styled desktop app
python3 smex.py

# Pure CLI, no GUI required
python3 terminal.py
```

### `main.py` flags

```sh
python3 main.py                     # GUI
python3 main.py --selftest          # offline check, 22 sections
python3 main.py --headless --agent "Auto-Pilot (Agentic)" --input "list /tmp"
```

### `smex.py` flags

```sh
python3 smex.py                     # terminal-styled window with button deck
python3 smex.py --shell-only        # just a PTY shell with a quick-command bar
python3 smex.py --headless --agent "Auto-Pilot (Agentic)" --input "list /tmp"
python3 smex.py --selftest          # offline checks, no API key needed
```

### `terminal.py` flags

```sh
python3 terminal.py                 # interactive REPL
python3 terminal.py --agent "..."   # start with a specific agent
python3 terminal.py --input "..."   # run one task and exit
python3 terminal.py --list-agents   # list agents and exit
python3 terminal.py --list-keys     # show key status and exit
python3 terminal.py --setup         # re-run the device profile wizard
```

---

## Shared data

Every entry point reads and writes the same location, so state carries across
whichever one you launch:

```
~/.ai_agents_2027/
├── settings.json       API keys + behaviour toggles
├── agents.json         agent definitions
├── schedules.json      scheduled tasks
├── mcp_servers.json    MCP server definitions
├── history.jsonl       run history (agent, command, success, timestamp)
├── memory/             conversation memory (*.json)
├── sessions/           saved sessions
├── plugins/            user plugins
├── audit.log           full audit trail, including captured output
└── web_uploads/        files uploaded through the browser app
```

`web.py` adds only `web_uploads/`. It writes nothing else of its own.

---

## Platform support

| Entry point | macOS | Windows | Linux | Termux |
|---|---|---|---|---|
| `web.py` | ✅ | ✅ | ✅ | ✅ |
| `main.py` (GUI) | ✅ | ✅ | ✅ | ✗ |
| `smex.py` (GUI mode) | ✅ | ✅ | ✅ | ✗ (needs tkinter) |
| `smex.py --shell-only` | ✅ | ✅ | ✅ | ✗ (needs tkinter) |
| `smex.py --headless` | ✅ | ✅ | ✅ | ✅ |
| `terminal.py` | ✅ | ✅ | ✅ | ✅ |

`web.py` is the only full interactive UI that runs on Termux, because the UI is
rendered by the browser rather than by Tk.

---

## Honest limitations

These are real and worth knowing before you file a bug:

- **`web.py` is a local server on `127.0.0.1`, not a hardened network service.**
  It has no authentication layer. It binds to loopback only — do not expose it on
  a LAN or put a reverse proxy in front of it without adding auth.
- **The look is an approximation of chat.deepseek.com**, not a pixel match. The
  layout, palette and interaction patterns follow it; it is not a clone.
- **Stopping a run that is parked on a confirmation prompt** dismisses the prompt
  rather than killing a thread mid-prompt. The run is then abandoned cleanly.
- **Run output is stored by the engine's audit log, not by `history.jsonl`.** The
  history store records only agent, command, success and timestamp, so the UI
  joins the two to show output. If you delete `audit.log`, historical output in
  the History panel goes with it.
- **`smex.py`'s window is not a terminal emulator.** It is *terminal-styled*.
  `TERM=dumb` semantics, no colour escapes, no cursor addressing. `vim`, `htop`
  and `less` render badly or not at all. `--shell-only` runs a genuine PTY, but
  it is a command runner, not a VT100 emulator.
- **Plugin readiness is global, not per-plugin.** The UI calls `is_ready()` on
  the manager, which reports overall state rather than the state of an individual
  named plugin.
- **Schedules need the scheduler enabled** before they will fire. Rows can be
  created and saved while it is off, but nothing runs until it is on.
- **`--selftest` exists on `main.py` and `smex.py`, not on `web.py`.** Anything
  that actually calls an LLM needs a valid API key.

---

## Verification

Two self-tests scan source text. Since the code lives across several modules,
they read a combined view of the sources rather than their own file. The
regexes and assertions are unchanged — this was necessary, not cosmetic.

```sh
python3 main.py --selftest    # 22 sections
python3 smex.py --selftest    # terminal edition checks
```

`web.py` has no selftest. To check it is serving, run it, read the
`serving on` line for the port, then:

```sh
curl -s http://127.0.0.1:8765/ | head
```

---

## Licence

MIT — see `LICENSE`.

Copyright (c) 2025 SMEX
