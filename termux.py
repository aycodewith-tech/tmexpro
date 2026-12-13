"""termux.py - Termux (Android) build of web.py for TMX UI2.

This is a COPY of web.py with four launcher-layer changes. It exists because
web.py hard-codes macOS assumptions in its launcher and cannot start on a
phone. The UI, the JSON API, the WebConfirmationBroker and every line of
application logic are carried over verbatim.

What is DIFFERENT from web.py (only these four):
  T1. Bind address defaults to 0.0.0.0 on Termux instead of 127.0.0.1.
      Android's Chrome cannot reach a loopback-only socket reliably, which is
      the "page doesn't load" symptom. Override with --host.
  T2. Browser launch uses termux-open-url / termux-open instead of the macOS
      /Applications/Google Chrome.app path and the macOS-only "--app=" flag.
  T3. open_path uses termux-open / xdg-open instead of the macOS "open -R".
      web.py's hasattr(core,"Launcher") branch is dead (no such symbol exists
      in core.py), so it always fell through to "open -R" and always failed.
  T4. A Flask preflight check with Termux-specific install instructions.

Everything else is byte-identical to web.py. Nothing in main.py / brain.py /
core.py / tools.py / plugins.py is modified, and no engine logic is touched.

Launch:
    python3 termux.py                     # opens the UI on the default browser
    python3 termux.py --browser none      # print the URL, open it yourself
    python3 termux.py --host 0.0.0.0      # reachable from other devices
    python3 termux.py --port 8765
"""
from __future__ import annotations
import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import uuid
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# Import the engine exactly as main.py does.
import core
import brain
import tools as tools_mod

try:
    from flask import (Flask, jsonify, request, Response, send_from_directory,
                       abort)
except ImportError:  # pragma: no cover
    # T4: Termux-specific guidance instead of the generic macOS hint.
    _term = ("com.termux" in os.environ.get("PREFIX", "")
             or os.path.exists("/data/data/com.termux"))
    if _term:
        sys.stderr.write(
            "Flask is required for termux.py and is not installed.\n"
            "On Termux run:\n"
            "    pkg update\n"
            "    pkg install python\n"
            "    pip install flask\n"
            "If pip refuses to build anything, also run:\n"
            "    pkg install build-essential python-dev libxml2 libxslt\n")
    else:
        sys.stderr.write(
            "Flask is required for termux.py.\n"
            "Install it with:  python3 -m pip install flask\n")
    raise

VERSION = getattr(core, "VERSION", "2027.5")
PROVIDER_META = core.PROVIDER_META
PLUGIN_DIR = core.PLUGIN_DIR
MCP_CONFIG = core.MCP_CONFIG
SETTINGS_FILE = core.SETTINGS_FILE

UPLOAD_DIR = os.path.join(core.BASE_DIR, "web_uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 256 * 1024 * 1024  # 256 MB uploads

# Which runs are in flight, and which of them the user asked to stop.
# Keyed by run_id: a single-slot dict was wrong because a second run (another
# tab, or a schedule firing) overwrote the first, so the older run's stop
# request was lost and it reported run_done instead of run_cancelled.
# Kept here because brain.AgentManager clears its own current_cancel BEFORE
# invoking the completion callback, so that handle cannot be used to decide
# whether a finished run was cancelled.
RUNS_LOCK = threading.Lock()
ACTIVE_RUNS = {}

# ---------------------------------------------------------------------------
# Cancellation design (web.py only - no engine file is modified)
#
# WHY STOP DID NOTHING (verified in source):
#  1. AgentManager holds exactly ONE token in self.current_cancel.  The moment
#     a schedule or a second tab calls run_agent(), that token is replaced
#     (brain.py:1366) and our run's token becomes unreachable - /api/cancel
#     then signals a token nobody polls, so the run keeps going.
#  2. The watcher treated "no TaskMonitor task is running" as "our run is
#     over", because the engine had already popped/never held our entry.  The
#     UI closed its spinner while the subprocess and agent loop were alive.
#  3. brain.AgentManager.run_agent() is BLOCKING - it runs the whole loop in
#     the caller's thread and only submits a monitor entry if it owns the
#     task.  So one web request thread is parked for the entire run.
#  4. tools._run() only kills a subprocess if it can see a CancelToken, and
#     it registers the live Popen in that token.  Poison the engine's token
#     and cleanup it has already registered, and no handle survives.
#
# FIX: every run gets its own CancelToken that the engine is forced to adopt,
# and the token is kept alive in this registry even after the engine forgets
# it.  A stop signals *our* token, so it works regardless of re-entrancy.
RUN_TOKENS = {}          # run_id -> core.CancelToken  (kept after the run)
STOP_EPOCH = {"n": 0}    # bumped on every user stop
ABORT_NOTICE = {}        # run_id -> bool, set when a stop unwound the stream
MAX_KEPT_TOKENS = 200


# ---------------------------------------------------------------------------
# Confirmation broker (Tk-free)
# ---------------------------------------------------------------------------
class WebConfirmationBroker:
    """Drop-in replacement for brain.ConfirmationBroker without Tk.

    brain.run_agent calls ask / ask_input / ask_choice on a worker thread and
    blocks on an Event. Here the request is parked in a dict the browser
    polls; the browser POSTs the answer, which sets the Event and releases
    the worker thread. Signatures match the original.
    """

    def __init__(self):
        self.pending = {}            # id -> request dict
        self.lock = threading.Lock()
        self.auto_yes = False
        self.log = []                # recent confirmation history

    def _publish(self, kind, title, message, default, options, timeout):
        rid = uuid.uuid4().hex[:12]
        ev = threading.Event()
        req = {"id": rid, "kind": kind, "title": title, "message": message,
               "default": default, "options": options or [],
               "event": ev, "ts": time.time(),
               "result": {"value": default if kind != "yesno" else False}}
        with self.lock:
            self.pending[rid] = req
        timer = threading.Timer(timeout, lambda: self._expire(rid))
        timer.daemon = True
        timer.start()
        req["timer"] = timer
        return req

    def _expire(self, rid):
        with self.lock:
            req = self.pending.pop(rid, None)
        if req and not req["event"].is_set():
            req["event"].set()

    def answer(self, rid, value):
        with self.lock:
            req = self.pending.pop(rid, None)
        if not req:
            return False
        try:
            req["timer"].cancel()
        except Exception:
            pass
        req["result"]["value"] = value
        self.log.append({"title": req["title"], "answer": value,
                         "ts": req["ts"]})
        self.log = self.log[-100:]
        req["event"].set()
        return True

    def list_pending(self):
        with self.lock:
            return [{"id": r["id"], "kind": r["kind"], "title": r["title"],
                     "message": r["message"], "default": r["default"],
                     "options": r["options"]}
                    for r in self.pending.values()]

    # -- public API mirroring brain.ConfirmationBroker --------------------
    def ask(self, title, message, timeout=120):
        if self.auto_yes:
            return True
        req = self._publish("yesno", title, message, False, [], timeout)
        req["event"].wait()
        return bool(req["result"]["value"])

    def ask_input(self, title, message, default="", timeout=300):
        if self.auto_yes:
            return default or ""
        req = self._publish("input", title, message, default, [], timeout)
        req["event"].wait()
        return req["result"]["value"]

    def ask_choice(self, title, message, options, timeout=600):
        if self.auto_yes:
            return options[0] if options else None
        req = self._publish("choice", title, message,
                            options[-1] if options else None, options, timeout)
        req["event"].wait()
        return req["result"]["value"]

    def close_all(self):
        with self.lock:
            reqs = list(self.pending.values())
            self.pending.clear()
        for r in reqs:
            if not r["event"].is_set():
                r["event"].set()

    def dismiss_pending(self, reason="Dismissed"):
        """Release every parked prompt as 'denied' so a stopped run unblocks.

        A worker blocked inside ask() never polls its CancelToken, so without
        this the Stop button cannot free it.
        """
        with self.lock:
            reqs = list(self.pending.values())
            self.pending.clear()
        for r in reqs:
            try:
                r["timer"].cancel()
            except Exception:
                pass
            if r["kind"] == "yesno":
                r["result"]["value"] = False
            if not r["event"].is_set():
                r["event"].set()
        if reqs:
            self.log.append({"title": reason, "answer": "dismissed",
                             "ts": time.time()})
            self.log = self.log[-100:]
        return len(reqs)


# ---------------------------------------------------------------------------
# Event bus: engine threads -> SSE clients
# ---------------------------------------------------------------------------
class EventBus:
    def __init__(self):
        self.subs = []
        self.lock = threading.Lock()
        self.backlog = []
        self.max_backlog = 500

    def subscribe(self):
        q = []
        with self.lock:
            self.subs.append(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.subs:
                self.subs.remove(q)

    def emit(self, kind, payload=None):
        item = {"kind": kind, "payload": payload, "ts": time.time()}
        with self.lock:
            self.backlog.append(item)
            if len(self.backlog) > self.max_backlog:
                self.backlog = self.backlog[-self.max_backlog:]
            targets = list(self.subs)
        for q in targets:
            try:
                q.append(item)
            except Exception:
                pass

    def recent(self, n=100):
        with self.lock:
            return self.backlog[-n:]


BUS = EventBus()
BROKER = WebConfirmationBroker()
MONITOR = brain.TaskMonitor()


def _ui_cb(kind, payload):
    """Bridge brain.AgentManager's _ui() channel onto the browser bus."""
    BUS.emit("agent_" + kind, payload)


MANAGER = None


def init_manager():
    """Construct the real AgentManager from brain.py, unmodified."""
    global MANAGER
    if MANAGER is not None:
        return MANAGER
    MANAGER = brain.AgentManager(MONITOR, BROKER, ui_cb=_ui_cb)
    try:
        MANAGER.settings.setdefault("scheduler_enabled", True)
    except Exception:
        pass

    # Schedules: reuse brain.ScheduleStore + brain.Scheduler verbatim.
    store = brain.ScheduleStore()
    sched = brain.Scheduler(store, MANAGER,
                            on_fire=lambda sid, out: BUS.emit(
                                "schedule_fired", {"id": sid, "output": out}))
    MANAGER._web_schedule_store = store
    MANAGER._web_scheduler = sched
    if MANAGER.settings.get("scheduler_enabled", True):
        try:
            sched.start()
        except Exception:
            traceback.print_exc()

    BROKER.auto_yes = bool(MANAGER.settings.get("auto_confirm", False))
    return MANAGER


def m():
    return MANAGER



# ---------------------------------------------------------------------------
# API: state snapshot
# ---------------------------------------------------------------------------
def _agent_public(name, info):
    out = {"name": name}
    out.update({k: v for k, v in info.items() if k != "command"})
    cmd = info.get("command", "")
    if isinstance(cmd, list):
        cmd = json.dumps(cmd)
    out["command"] = cmd
    return out


@app.get("/api/state")
def api_state():
    mgr = m()
    cur = mgr.current_session()
    return jsonify({
        "version": VERSION,
        "agents": [_agent_public(n, mgr.get_agent(n))
                   for n in mgr.get_agent_names()],
        "sessions": [{"id": s.id, "display": s.display()}
                     for s in mgr.session_list()],
        "current_session": cur.id if cur else None,
        "settings": mgr.settings,
        "providers": {k: {"label": v.get("label", k),
                          "models": v.get("models", []),
                          "default_model": v.get("default_model", ""),
                          "key_url": v.get("key_url", ""),
                          "key_env": v.get("key_env", "")}
                      for k, v in PROVIDER_META.items()},
        "plugins": sorted(getattr(mgr.plugin_mgr, "by_name", {}) or {}),
        "mcp": {n: [t.get("name", "") for t in getattr(c, "_tools", [])]
                for n, c in (getattr(mgr.mcp_mgr, "clients", {}) or {}).items()},
        "plugin_dir": PLUGIN_DIR,
        "mcp_config": MCP_CONFIG,
        "tasks": list(MONITOR.tasks.values()),
        # Live runs owned by this web process.  The browser uses this to
        # recover the stop button after a page reload or a missed SSE event.
        "runs": {rid: {"agent": r.get("agent"), "started": r.get("started"),
                       "stopped": bool(r.get("stopped"))}
                 for rid, r in list(ACTIVE_RUNS.items())},
    })


# ---------------------------------------------------------------------------
# API: run an agent
# ---------------------------------------------------------------------------
@app.post("/api/run")
def api_run():
    data = request.get_json(force=True, silent=True) or {}
    agent = (data.get("agent") or "").strip()
    text = data.get("input") or ""
    long_term = bool(data.get("long_term"))
    attachments = data.get("attachments") or []
    if not agent:
        return jsonify({"ok": False, "error": "no agent selected"}), 400
    if not text.strip() and not attachments:
        return jsonify({"ok": False, "error": "empty input"}), 400

    if attachments:
        listing = "\n".join(f"- {a.get('name')} -> {a.get('path')}"
                            for a in attachments)
        text = (text + "\n\n[Attached files]\n" + listing).strip()

    mgr = m()
    # NOTE: brain.run_agent() submits AND completes its own TaskMonitor entry,
    # so we must not submit one here - doing so duplicated every task.

    # VERIFIED ENGINE BEHAVIOUR (brain.py:1358-1361): run_agent() refuses to
    # start when the same (agent, input) finished within 6s.  It calls
    # callback() and returns BEFORE creating a CancelToken, so:
    #   * our completion callback fires with no run ever having existed,
    #   * mgr.current_cancel still belongs to whatever ran before.
    # Registering first and checking the token after the fact therefore
    # aborted the *previous* run and left a phantom "running" task behind.
    # Check the guard ourselves, up front, and fail honestly.
    fp = (agent, (text or "").strip().lower())
    last = getattr(mgr, "fingerprints", {}).get(fp)
    if last and time.time() - last < 6:
        return jsonify({"ok": False,
                        "error": "⊘ Same request just completed — "
                                 "edit the prompt or wait 6s."}), 409

    run_id = uuid.uuid4().hex[:8]

    # Our own CancelToken.  brain.run_agent() blocks in this thread and stores
    # whatever we install in AgentManager.current_cancel, so pre-installing it
    # is what makes /api/cancel able to reach this run at all (see the design
    # note next to RUN_TOKENS).  The engine never learns where the token came
    # from; it only calls .cancel() / .is_cancelled() / .register() on it.
    my_token = core.CancelToken()
    with RUNS_LOCK:
        if any(not r.get("done") for r in ACTIVE_RUNS.values()):
            return jsonify({"ok": False,
                            "error": "Another run is already in progress. "
                                     "Stop it first."}), 409
        ACTIVE_RUNS[run_id] = {"stopped": False, "agent": agent,
                               "started": time.time(), "done": False,
                               "stop_ts": 0.0, "engine_tid": None,
                               "epoch": STOP_EPOCH["n"]}
        RUN_TOKENS[run_id] = my_token
        _prune_tokens()
    BUS.emit("run_start", {"run_id": run_id, "agent": agent})

    def worker():
        emitted = threading.Event()
        # Force the engine to adopt our token.  run_agent() overwrites
        # current_cancel itself, but doing it here closes the window where a
        # stop arriving between registration and the call finds None.
        mgr.current_cancel = my_token

        def finish(out_text, cancelled):
            if emitted.is_set():
                return
            emitted.set()
            BUS.emit("run_cancelled" if cancelled else "run_done",
                     {"run_id": run_id, "output": out_text})
            with RUNS_LOCK:
                rec = ACTIVE_RUNS.get(run_id)
                if rec is not None:
                    rec["done"] = True
                    rec.pop("stopped", None)
                    ACTIVE_RUNS.pop(run_id, None)
                ABORT_NOTICE.pop(run_id, None)

        try:
            def cb(out):
                out_text = out
                # VERIFIED ENGINE ORDERING (brain.py:1407-1408): run_agent's own
                # task() does `self.current_cancel = None` and only THEN calls
                # callback(out).  So by the time cb runs, current_cancel is
                # always None and can never tell us whether this run was
                # stopped.  We drive the signal from our own registry instead.
                with RUNS_LOCK:
                    rec = ACTIVE_RUNS.get(run_id) or {}
                    was_stopped = bool(rec.get("stopped"))
                if was_stopped or my_token.is_cancelled():
                    finish(_interrupt_text(out_text), True)
                    return
                finish(out_text, False)

            # Snapshot so we can tell which monitor entry the engine opened
            # for THIS run; _await_own_completion watches that entry.
            try:
                before = set(mgr.monitor.tasks.keys())
            except Exception:
                before = set()

            mgr.run_agent(agent, text, cb, long_term=long_term,
                          skip_fingerprint=True)

            # VERIFIED: when a schedule re-enters run_agent() during our run,
            # the engine's callbacks get crossed - our callback may never be
            # invoked, so the browser would spin forever.  Watch our own
            # completion here instead of trusting the engine's callback.
            if not emitted.is_set():
                tid = None
                try:
                    new = [t for t in mgr.monitor.tasks
                           if t not in before
                           and mgr.monitor.tasks[t].get("agent") == agent]
                    tid = new[-1] if new else None
                    with RUNS_LOCK:
                        rec = ACTIVE_RUNS.get(run_id)
                        if rec is not None:
                            rec["engine_tid"] = tid
                except Exception:
                    pass
                _await_own_completion(mgr, run_id, emitted, finish)
        except Exception as e:
            tb = traceback.format_exc()
            with RUNS_LOCK:
                ABORT_NOTICE.pop(run_id, None)
            if not emitted.is_set():
                emitted.set()
                BUS.emit("run_done", {"run_id": run_id,
                                      "output": f"[error] {e}",
                                      "traceback": tb})
            with RUNS_LOCK:
                ACTIVE_RUNS.pop(run_id, None)

    threading.Thread(target=worker, daemon=True, name="web-run").start()
    return jsonify({"ok": True, "run_id": run_id})


def _has_engine_task(mgr, agent):
    """Unused legacy helper kept for import compatibility."""
    try:
        for t in list(getattr(mgr.monitor, "tasks", {}).values()):
            if t.get("agent") == agent and t.get("status") == "running":
                return True
    except Exception:
        pass
    return False


def _await_own_completion(mgr, run_id, emitted, finish, timeout=None):
    """Detect that our run finished even if the engine's callback is lost.

    BUGFIX (stop never took effect): this used to treat "no TaskMonitor entry
    is running" as proof that *our* run had finished.  It is not.  The engine
    stores exactly ONE token in AgentManager.current_cancel, so the moment a
    schedule (or a second tab) calls run_agent(), our token is clobbered -
    /api/cancel then signals a token nobody polls, and the run keeps going.
    The old watcher saw another run's monitor entry, or none, and declared our
    run over: the Stop button closed the spinner while the subprocess and the
    agentic loop were still alive.  That is the reported symptom.

    Now the registry decides.  A run is only over when the engine's own
    callback fires (handled by the caller).  The single exception is a stop
    request: once /api/cancel has set 'stopped', this watcher closes the run
    out only after the engine has actually unwound it.
    """
    started = time.time()
    deadline = None if timeout is None else time.time() + timeout
    settle = float(os.environ.get("TMX_STOP_SETTLE", "1.5"))
    while not emitted.is_set():
        if deadline is not None and time.time() > deadline:
            break
        time.sleep(0.15)
        with RUNS_LOCK:
            rec = ACTIVE_RUNS.get(run_id) or {}
            stopped = bool(rec.get("stopped"))
        if not stopped:
            # Nothing to do: wait for the engine's callback, however long it
            # legitimately takes.  A slow run is not a dead run.
            continue
        # A stop was requested for this run.  Close it out only when the
        # engine has genuinely stopped working on it, and never before a
        # settle window - the engine unwinds asynchronously and finishing
        # early is exactly the bug this replaces.
        if time.time() - _stop_ts(rec) < settle:
            continue
        if not _engine_idle_for(mgr, rec.get("engine_tid")):
            continue
        # The subprocess may have ignored SIGTERM; make the stop real.
        tok = RUN_TOKENS.get(run_id)
        if tok is not None:
            pids = _pids_of(tok)
            if pids:
                if time.time() - _stop_ts(rec) < settle + 3.0:
                    continue
                _hard_kill_pids(pids)
        finish("■ Stopped by user.", True)
        return

def _stop_ts(rec):
    return float(rec.get("stop_ts") or 0.0)


def _engine_idle_for(mgr, tid):
    """True when the engine is no longer working on task `tid`.

    A run is "still working" while its own monitor entry is running.  When we
    have no tid (the run never got as far as being registered) we fall back to
    "no task running at all", which is the best signal available.
    """
    try:
        if tid:
            t = mgr.monitor.get(tid)
            if t is None:
                return True                  # entry gone -> unwound
            return t.get("status") != "running"
        tasks = list(mgr.monitor.tasks.values())
        return not any(t.get("status") == "running" for t in tasks)
    except Exception:
        return True


@app.get("/api/runs")
def api_runs():
    """Diagnostic: what this process believes is in flight."""
    with RUNS_LOCK:
        snap = {k: dict(v) for k, v in ACTIVE_RUNS.items()}
    return jsonify({"active": snap, "count": len(snap),
                    "engine_current_cancel": bool(
                        getattr(m(), "current_cancel", None))})


@app.post("/api/cancel")
def api_cancel():
    """Stop the run(s) this process started.

    Signature (all optional): {"run_id": "<id>"} stops one run, empty stops
    every run this process knows about.

    The stop works by signalling the CancelToken *we* created for that run and
    kept in RUN_TOKENS.  That token is what tools._run() registered its live
    subprocess into (tools.py:108), so signalling it SIGTERMs the child
    process group, not just the loop.  Signalling the engine's
    current_cancel is not enough: the engine keeps only one token and a
    schedule firing mid-run replaces it (brain.py:1366).
    """
    mgr = m()
    if mgr is None:
        return jsonify({"ok": False, "reason": "engine not ready"})

    data = request.get_json(force=True, silent=True) or {}
    wanted = (data.get("run_id") or "").strip()

    with RUNS_LOCK:
        live = [rid for rid, rec in ACTIVE_RUNS.items() if not rec.get("done")]
        if wanted:
            live = [rid for rid in live if rid == wanted]
        now = time.time()
        for rid in live:
            ACTIVE_RUNS[rid]["stopped"] = True
            ACTIVE_RUNS[rid]["stop_ts"] = now
        tokens = [(rid, RUN_TOKENS.get(rid)) for rid in live]
        if not wanted:
            STOP_EPOCH["n"] += 1

    if not live:
        return jsonify({"ok": False, "reason": "no run in progress"})

    signalled, killed = [], []
    for rid, tok in tokens:
        if tok is None:
            continue
        try:
            signalled.append(rid)
            tok.cancel()                 # sets the flag + SIGTERMs children
        except Exception:
            pass
        try:
            killed.extend(_pids_of(tok))
        except Exception:
            pass

    # The engine's own pointer too - harmless, and it covers a token the
    # engine swapped in for a sub-run it started itself.
    try:
        if getattr(mgr, "current_cancel", None) is not None:
            mgr.current_cancel.cancel()
    except Exception:
        pass

    # A worker parked inside BROKER.ask() never polls a token, so it can only
    # be freed by answering its dialog.  Deny everything pending.
    dismissed = BROKER.dismiss_pending("Cancelled by user")

    # Engine monitor entries cannot be cancelled from outside, but they must
    # not be left claiming "running" once we have killed the work.
    closed = []
    try:
        for rid, tok in tokens:
            if tok is not None and tok.is_cancelled():
                for tid, t in list(mgr.monitor.tasks.items()):
                    if t.get("status") == "running":
                        mgr.monitor.complete(tid, "■ Stopped by user.")
                        closed.append(t.get("agent"))
    except Exception:
        pass

    return jsonify({"ok": True, "stopped": live, "signalled": signalled,
                    "pids": killed, "prompts_dismissed": dismissed,
                    "tasks_closed": closed})


def _pids_of(token):
    """Live child PIDs a token is tracking (diagnostics + hard-kill fallback)."""
    out = []
    try:
        with token._lock:
            for p in list(token._procs):
                if p.poll() is None:
                    out.append(p.pid)
    except Exception:
        pass
    return out


def _prune_tokens():
    """Keep RUN_TOKENS from growing without bound.  Caller holds RUNS_LOCK."""
    if len(RUN_TOKENS) <= MAX_KEPT_TOKENS:
        return
    for rid in list(RUN_TOKENS)[:len(RUN_TOKENS) - MAX_KEPT_TOKENS]:
        if rid not in ACTIVE_RUNS:
            RUN_TOKENS.pop(rid, None)


def _hard_kill_pids(pids):
    """Belt and braces: SIGKILL a process group that ignored SIGTERM."""
    for pid in pids:
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except Exception:
            pass


def _reap_stale_token(mgr, token, probe_wait=2.0):
    """Clear a token the engine will never clear itself.

    brain.py:1407 only runs `self.current_cancel = None` on the happy path -
    it sits after the try/finally, so any error also leaves a dead token
    behind and the *next* run's cancel_current() signals nobody.
    """
    def _reap():
        for _ in range(int(probe_wait / 0.1)):
            if mgr.current_cancel is not token:
                return
            time.sleep(0.1)
        if mgr.current_cancel is token:
            mgr.current_cancel = None
    threading.Thread(target=_reap, daemon=True, name="web-cancel-reap").start()


# ---------------------------------------------------------------------------
# Cancellation plumbing (no engine files touched - everything below sits on
# public engine surfaces: AgentManager.current_cancel / TaskMonitor).
# ---------------------------------------------------------------------------
def _cancel_requested_and_wait(mgr, probe_wait=2.0):
    """Superseded by the registry-driven api_cancel(); kept as a no-op alias
    so any external caller does not break."""
    return api_cancel()


def _interrupt_text(out):
    """Map an engine result that was actually interrupted onto a truthful one."""
    text = (out or "").strip()
    if not text:
        return "■ Stopped by user."
    if "Stopped by user" in text or "cancelled by user" in text:
        return text
    # tools._run() reports a SIGTERM'd process as "shell failed:\n(no
    # stdout/stderr)" because returncode != 0.  Under an active CancelToken
    # that is a stop, not a crash - calling it "failed" hides what the user
    # actually did.
    low = text.lower()
    failed_shapes = ("shell failed:", "non-zero exit", "command failed",
                     "no stdout/stderr")
    if any(s in low for s in failed_shapes):
        return "■ Stopped by user. (subprocess terminated)"
    return "■ Stopped by user.\n" + text   # keep real partial output


# ---------------------------------------------------------------------------
# API: streaming (SSE)
# ---------------------------------------------------------------------------
@app.get("/api/stream")
def api_stream():
    q = BUS.subscribe()

    def gen():
        try:
            yield "event: ready\ndata: {}\n\n"
            while True:
                if q:
                    item = q.pop(0)
                    yield ("data: " + json.dumps(item) + "\n\n")
                else:
                    yield ": keepalive\n\n"
                    time.sleep(0.7)
        except GeneratorExit:
            pass
        finally:
            BUS.unsubscribe(q)

    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache",
                             "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------------------
# API: confirmations
# ---------------------------------------------------------------------------
@app.get("/api/confirm")
def api_confirm_list():
    return jsonify({"pending": BROKER.list_pending(),
                    "auto_yes": BROKER.auto_yes})


@app.post("/api/confirm")
def api_confirm_answer():
    data = request.get_json(force=True, silent=True) or {}
    ok = BROKER.answer(data.get("id"), data.get("value"))
    return jsonify({"ok": ok})


@app.post("/api/confirm/auto")
def api_confirm_auto():
    data = request.get_json(force=True, silent=True) or {}
    BROKER.auto_yes = bool(data.get("auto_yes"))
    m().settings["auto_confirm"] = BROKER.auto_yes
    m().save_settings()
    return jsonify({"ok": True, "auto_yes": BROKER.auto_yes})


# ---------------------------------------------------------------------------
# API: sessions
# ---------------------------------------------------------------------------
@app.post("/api/session/new")
def api_session_new():
    ses = m().new_session()
    BUS.emit("sessions_changed", None)
    return jsonify({"ok": True, "id": getattr(ses, "id", None)})


@app.post("/api/session/switch")
def api_session_switch():
    sid = (request.get_json(force=True, silent=True) or {}).get("id")
    ok = m().switch_session(sid)
    BUS.emit("sessions_changed", None)
    return jsonify({"ok": bool(ok)})


@app.post("/api/session/rename")
def api_session_rename():
    d = request.get_json(force=True, silent=True) or {}
    ok = m().rename_session(d.get("id"), d.get("name", ""))
    BUS.emit("sessions_changed", None)
    return jsonify({"ok": bool(ok)})


@app.post("/api/session/delete")
def api_session_delete():
    sid = (request.get_json(force=True, silent=True) or {}).get("id")
    ok = m().delete_session(sid)
    BUS.emit("sessions_changed", None)
    return jsonify({"ok": bool(ok)})


@app.get("/api/session/transcript")
def api_session_transcript():
    ses = m().current_session()
    if not ses:
        return jsonify({"messages": []})
    msgs = getattr(ses, "messages", []) or []
    return jsonify({"messages": msgs, "display": ses.display()})


# ---------------------------------------------------------------------------
# API: agents CRUD
# ---------------------------------------------------------------------------
@app.post("/api/agent/save")
def api_agent_save():
    d = request.get_json(force=True, silent=True) or {}
    orig = d.get("original") or d.get("name")
    name = (d.get("name") or "").strip()
    if not name:
        return jsonify({"ok": False, "error": "name required"}), 400
    data = {"type": d.get("type", "shell"),
            "description": d.get("description", ""),
            "command": d.get("command", "")}
    if data["type"] in ("llm", "agentic"):
        data["provider"] = d.get("provider", "openai")
        data["model"] = d.get("model", "")
        data["system_prompt"] = d.get("system_prompt", "")
        if d.get("max_rounds") not in (None, ""):
            try:
                data["max_rounds"] = int(d["max_rounds"])
            except Exception:
                pass
    mgr = m()
    if orig and orig != name and orig in mgr.agents:
        mgr.agents.pop(orig, None)
    mgr.agents[name] = data
    mgr.save_agents()
    BUS.emit("agents_changed", None)
    return jsonify({"ok": True, "agents": mgr.get_agent_names()})


@app.post("/api/agent/delete")
def api_agent_delete():
    name = (request.get_json(force=True, silent=True) or {}).get("name")
    mgr = m()
    if name in mgr.agents:
        mgr.agents.pop(name)
        mgr.save_agents()
        BUS.emit("agents_changed", None)
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "not found"}), 404


# ---------------------------------------------------------------------------
# API: settings
# ---------------------------------------------------------------------------
BOOL_SETTINGS = ["auto_env", "memory_enabled", "auto_confirm",
                 "supervisor_enabled", "auto_alt", "dry_run",
                 "strict_mode", "sandbox_shell", "server_enabled",
                 "scheduler_enabled"]
INT_SETTINGS = ["max_retries", "server_port", "watchdog_seconds",
                "max_rounds", "long_term_max_rounds",
                "long_term_watchdog_seconds"]


@app.post("/api/settings")
def api_settings_save():
    d = request.get_json(force=True, silent=True) or {}
    mgr = m()
    for k in BOOL_SETTINGS:
        if k in d:
            mgr.settings[k] = bool(d[k])
    for k in INT_SETTINGS:
        if k in d:
            try:
                mgr.settings[k] = int(d[k])
            except Exception:
                pass
    if "keys" in d and isinstance(d["keys"], dict):
        mgr.settings.setdefault("keys", {}).update(d["keys"])
    mgr.save_settings()
    BROKER.auto_yes = bool(mgr.settings.get("auto_confirm", False))
    BUS.emit("settings_changed", None)
    return jsonify({"ok": True, "settings": mgr.settings})


@app.post("/api/settings/test")
def api_settings_test():
    """Probe one provider with a minimal completion. No engine change."""
    prov = (request.get_json(force=True, silent=True) or {}).get("provider")
    mgr = m()
    key = mgr.resolve_key(prov)
    if not key:
        return jsonify({"ok": False, "error": "no API key"}), 400
    try:
        import urllib.request
        meta = PROVIDER_META.get(prov, {})
        model = meta.get("default_model", "")
        if prov == "openai":
            url = "https://api.openai.com/v1/models"
            req = urllib.request.Request(
                url, headers={"Authorization": "Bearer " + key})
            with urllib.request.urlopen(req, timeout=20) as r:
                json.loads(r.read())
        elif prov == "anthropic":
            url = "https://api.anthropic.com/v1/messages"
            body = json.dumps({"model": model, "max_tokens": 8,
                               "messages": [{"role": "user",
                                             "content": "hi"}]}).encode()
            req = urllib.request.Request(
                url, data=body,
                headers={"x-api-key": key, "content-type": "application/json",
                         "anthropic-version": "2023-06-01"})
            with urllib.request.urlopen(req, timeout=20) as r:
                json.loads(r.read())
        else:
            return jsonify({"ok": True, "note": "key present"})
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": f"{type(e).__name__}: {e}"})


# ---------------------------------------------------------------------------
# API: schedules
# ---------------------------------------------------------------------------
def _store():
    return m()._web_schedule_store


@app.get("/api/schedules")
def api_schedules():
    return jsonify({"schedules": _store().all()})


@app.post("/api/schedules/save")
def api_schedules_save():
    from datetime import datetime
    d = request.get_json(force=True, silent=True) or {}
    store = _store()
    try:
        run_at = datetime.strptime(d.get("run_at", "").replace("T", " ")[:16],
                                   "%Y-%m-%d %H:%M")
    except Exception:
        return jsonify({"ok": False,
                        "error": "Use format YYYY-MM-DD HH:MM"}), 400
    agent = d.get("agent")
    input_ = (d.get("input") or "").strip()
    if not agent or not input_:
        return jsonify({"ok": False, "error": "agent and input required"}), 400
    sid = d.get("id")
    if sid:
        store.update(sid, agent=agent, input=input_,
                     run_at=run_at.isoformat(timespec="seconds"),
                     repeat=d.get("repeat", "none"),
                     long_term=bool(d.get("long_term")),
                     status="pending", enabled=True, failures=0)
    else:
        store.add(agent=agent, input_=input_, run_at=run_at,
                  repeat=d.get("repeat", "none"),
                  long_term=bool(d.get("long_term")))
    try:
        store.flush_now()
    except Exception:
        pass
    BUS.emit("schedules_changed", None)
    return jsonify({"ok": True})


@app.post("/api/schedules/delete")
def api_schedules_delete():
    sid = (request.get_json(force=True, silent=True) or {}).get("id")
    _store().remove(sid)
    return jsonify({"ok": True})


@app.post("/api/schedules/toggle")
def api_schedules_toggle():
    d = request.get_json(force=True, silent=True) or {}
    sid = d.get("id")
    store = _store()
    cur = store.get(sid) or {}
    store.update(sid, enabled=not bool(cur.get("enabled", True)))
    return jsonify({"ok": True})


@app.post("/api/schedules/run_now")
def api_schedules_run_now():
    sid = (request.get_json(force=True, silent=True) or {}).get("id")
    sched = m()._web_scheduler
    rec = _store().get(sid)
    if not rec:
        return jsonify({"ok": False, "error": "not found"}), 404
    threading.Thread(target=lambda: sched._fire(rec), daemon=True).start()
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# API: history + templates
# ---------------------------------------------------------------------------
@app.get("/api/history")
def api_history():
    rows = m().history.get_recent(300)
    return jsonify({"history": rows})


@app.get("/api/history_full")
def api_history_full():
    """Join history rows with output the engine still has elsewhere.

    HistoryStore.add(agent, command, success) stores no output, so the History
    table had a permanently blank Output column. We never write to the store -
    we only read what the engine already keeps:
      * ScheduleStore.last_output  (the result a scheduled run produced)
      * audit.log                  (per-run outcome, incl. stderr on failure)
    Keyed by (agent, command, ts) so a row can never pick up a neighbour's text.
    """
    mgr = m()
    out = {}
    try:
        for s in mgr._web_schedule_store.all():
            cmd = s.get("input") or ""
            res = s.get("last_output") or ""
            when = (s.get("last_run") or "")[:19]
            if not res or not when:
                continue
            out[f"{s.get('agent','')}\u0000{cmd}\u0000{when}"] = res
    except Exception:
        pass
    # audit.log fallback. Verified format: one JSON object per line with
    # {"ts","kind","action","args","ok","note"}. Anything else is skipped.
    try:
        path = getattr(core, "AUDIT_FILE", "")
        if path and os.path.exists(path):
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                tail = fh.readlines()[-4000:]
            for line in tail:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                ts = str(rec.get("ts", ""))[:19]
                note = rec.get("note") or ""
                action = str(rec.get("action") or "")
                # Only records that actually carry a result are useful.
                if not ts or not note:
                    continue
                key_head = (action + "\u0000")
                if not any(k.startswith(key_head) and k.endswith("\u0000" + ts)
                           for k in out):
                    out.setdefault(action + "\u0000" + ts, note)
    except Exception:
        pass
    return jsonify({"outputs": out})


@app.get("/api/templates")
def api_templates():
    try:
        st = core.TemplateStore()
        return jsonify({"templates": st.templates})
    except Exception as e:
        return jsonify({"templates": [], "error": str(e)})


@app.post("/api/templates/delete")
def api_templates_delete():
    idx = (request.get_json(force=True, silent=True) or {}).get("index")
    try:
        st = core.TemplateStore()
        st.remove(int(idx))
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.post("/api/templates/add")
def api_templates_add():
    d = request.get_json(force=True, silent=True) or {}
    try:
        st = core.TemplateStore()
        st.add(d.get("name", "Untitled"), d.get("text", ""))
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


# ---------------------------------------------------------------------------
# API: plugins + MCP
# ---------------------------------------------------------------------------
@app.post("/api/plugins/reload")
def api_plugins_reload():
    try:
        mgr = m()
        pm = brain.PluginManager()
        mgr.plugin_mgr = pm
        BUS.emit("plugins_changed", None)
        return jsonify({"ok": True, "plugins": sorted(pm.by_name),
                        "errors": getattr(pm, "errors", [])})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.post("/api/plugins/import")
def api_plugins_import():
    """Accept an uploaded .py plugin, drop it in PLUGIN_DIR, reload."""
    import shutil
    f = request.files.get("file")
    if not f:
        return jsonify({"ok": False, "error": "no file"}), 400
    os.makedirs(PLUGIN_DIR, exist_ok=True)
    dest = os.path.join(PLUGIN_DIR, os.path.basename(f.filename))
    if os.path.exists(dest):
        mode = request.form.get("overwrite")
        if mode != "1":
            return jsonify({"ok": False, "exists": True,
                            "error": "exists"}), 409
    f.save(dest)
    try:
        mgr = m()
        pm = brain.PluginManager()
        mgr.plugin_mgr = pm
        BUS.emit("plugins_changed", None)
        return jsonify({"ok": True, "plugins": sorted(pm.by_name),
                        "errors": getattr(pm, "errors", [])})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.post("/api/mcp/reload")
def api_mcp_reload():
    try:
        mgr = m()
        mgr.mcp_mgr.close()
        mm = brain.MCPManager()
        mgr.mcp_mgr = mm
        BUS.emit("mcp_changed", None)
        return jsonify({"ok": True,
                        "mcp": {n: [t.get("name", "") for t in
                                    getattr(c, "_tools", [])]
                                for n, c in (mm.clients or {}).items()}})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.post("/api/open_path")
def api_open_path():
    """Reveal a path in the file manager (plugin folder, MCP config)."""
    p = (request.get_json(force=True, silent=True) or {}).get("path")
    if not p:
        return jsonify({"ok": False}), 400
    try:
        # T3: prefer the engine's own cross-platform launcher. web.py checked
        # hasattr(core, "Launcher"), which is always False (core.py has no
        # such symbol), so it always fell through to the macOS-only "open -R".
        if hasattr(core, "Launcher") and hasattr(core.Launcher, "open_path"):
            ok, msg = core.Launcher.open_path(p)
            return jsonify({"ok": bool(ok), "message": msg})
        if not os.path.exists(p):
            return jsonify({"ok": False,
                            "error": f"not found: {p}"}), 404
        is_dir = os.path.isdir(p)
        folder = p if is_dir else os.path.dirname(p)
        # T3: ordered so a Termux install uses termux-open first, then any
        # freedesktop opener, then the macOS opener (so this file also works
        # if someone runs it on a Mac).
        candidates = []
        if is_dir:
            candidates.append(["termux-open", folder])
        else:
            candidates.append(["termux-open", p])
        candidates += [["xdg-open", folder], ["gio", "open", folder]]
        if sys.platform == "darwin":
            candidates.append(["open", p if not is_dir else folder])
        for argv in candidates:
            if shutil.which(argv[0]):
                subprocess.Popen(argv, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
                return jsonify({"ok": True, "opened": argv[0], "path": p})
        return jsonify({"ok": False,
                        "error": "no opener found (need termux-open, "
                                 "xdg-open or gio); the path is: " + p}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


# ---------------------------------------------------------------------------
# API: file upload (chat attachments)
# ---------------------------------------------------------------------------
@app.post("/api/upload")
def api_upload():
    files = request.files.getlist("files") or []
    saved = []
    for f in files:
        if not f or not f.filename:
            continue
        safe = os.path.basename(f.filename)
        dest = os.path.join(UPLOAD_DIR, safe)
        base, ext = os.path.splitext(dest)
        n = 1
        while os.path.exists(dest):
            dest = f"{base}_{n}{ext}"
            n += 1
        f.save(dest)
        preview = ""
        try:
            if os.path.getsize(dest) < 200_000:
                with open(dest, "r", errors="replace") as fh:
                    preview = fh.read(4000)
        except Exception:
            preview = ""
        saved.append({"name": safe, "path": dest,
                      "size": os.path.getsize(dest),
                      "preview": preview})
    return jsonify({"ok": True, "files": saved})


# ---------------------------------------------------------------------------
# API: perf
# ---------------------------------------------------------------------------
@app.get("/api/perf")
def api_perf():
    perf = getattr(m(), "perf", None)
    snap = {}
    if perf is not None:
        try:
            snap = perf.snapshot() if hasattr(perf, "snapshot") else \
                {k: v for k, v in vars(perf).items()
                 if isinstance(v, (int, float, str, dict, list))}
        except Exception as e:
            snap = {"error": str(e)}
    return jsonify({"perf": snap, "tasks": list(MONITOR.tasks.values())})


# ---------------------------------------------------------------------------
# Front-end: single page, DeepSeek-style layout
# ---------------------------------------------------------------------------
INDEX_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TMEX __VERSION__</title>
<style>
:root{
  --bg:#ffffff; --panel:#f7f8fa; --panel2:#f0f2f5; --line:#e4e7ec;
  --text:#101828; --dim:#667085; --accent:#4d6bfe; --accent-dim:#eef2ff;
  --user:#eef2ff; --bot:#ffffff; --danger:#d92d20; --ok:#12b76a;
  --radius:14px; --shadow:0 1px 3px rgba(16,24,40,.08);
}
*{box-sizing:border-box}
html,body{height:100%;margin:0}
body{
  font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,
       "Helvetica Neue",Arial,sans-serif;
  color:var(--text);background:var(--bg);
  display:flex;overflow:hidden;
}
button{font:inherit;cursor:pointer}
input,select,textarea{font:inherit;color:inherit}

/* ---------------- sidebar ---------------- */
#sidebar{
  width:268px;flex:0 0 268px;background:var(--panel);
  border-right:1px solid var(--line);display:flex;flex-direction:column;
  height:100vh;
}
#sidebar.collapsed{display:none}
.side-head{padding:14px 12px 8px;display:flex;align-items:center;gap:8px}
.brand{font-weight:700;font-size:16px;letter-spacing:.2px}
.brand small{color:var(--dim);font-weight:500;font-size:11px}
.btn-new{
  margin:6px 12px 10px;padding:10px 12px;border-radius:10px;width:calc(100% - 24px);
  background:var(--accent);color:#fff;border:0;font-weight:600;
  display:flex;align-items:center;justify-content:center;gap:8px;
}
.btn-new:hover{filter:brightness(1.06)}
.side-scroll{overflow-y:auto;flex:1;padding:0 8px 8px}
.side-label{
  font-size:11px;text-transform:uppercase;letter-spacing:.08em;
  color:var(--dim);padding:12px 8px 6px;font-weight:600;
}
.sess{
  padding:9px 10px;border-radius:9px;display:flex;align-items:center;
  gap:8px;cursor:pointer;color:#344054;
}
.sess:hover{background:var(--panel2)}
.sess.active{background:var(--accent-dim);color:var(--accent);font-weight:600}
.sess .nm{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sess .acts{display:none;gap:4px}
.sess:hover .acts{display:flex}
.icon-btn{
  border:0;background:transparent;color:var(--dim);padding:2px 4px;
  border-radius:6px;line-height:1;
}
.icon-btn:hover{background:#e4e7ec;color:var(--text)}
.side-foot{border-top:1px solid var(--line);padding:8px}
.side-foot .row{
  display:flex;align-items:center;gap:10px;padding:9px 10px;border-radius:9px;
  cursor:pointer;color:#344054;
}
.side-foot .row:hover{background:var(--panel2)}

/* ---------------- main ---------------- */
#main{flex:1;display:flex;flex-direction:column;height:100vh;min-width:0}
#topbar{
  height:56px;display:flex;align-items:center;gap:10px;padding:0 16px;
  border-bottom:1px solid var(--line);flex:0 0 56px;
}
#topbar .grow{flex:1}
.pill{
  border:1px solid var(--line);background:#fff;border-radius:999px;
  padding:6px 12px;color:#344054;display:flex;align-items:center;gap:6px;
  font-size:13px;
}
.pill:hover{background:var(--panel2)}
.pill .dot{width:7px;height:7px;border-radius:50%;background:var(--ok)}
.pill.warn .dot{background:#f79009}
.pill.bad .dot{background:var(--danger)}
#chat{flex:1;overflow-y:auto;padding:24px 0 8px}
.wrap{max-width:820px;margin:0 auto;padding:0 20px}
.msg{display:flex;gap:12px;margin-bottom:22px}
.msg .av{
  width:30px;height:30px;border-radius:9px;flex:0 0 30px;display:grid;
  place-items:center;font-size:13px;font-weight:700;color:#fff;
  background:#98a2b3;
}
.msg.bot .av{background:var(--accent)}
.msg .body{flex:1;min-width:0}
.msg .who{font-weight:600;font-size:12px;color:var(--dim);margin-bottom:4px}
.bubble{white-space:pre-wrap;word-wrap:break-word}
.msg.user .bubble{
  background:var(--user);border-radius:12px;padding:10px 14px;
  display:inline-block;max-width:100%;
}
.typing{display:inline-flex;gap:4px;align-items:center;color:var(--dim)}
.typing i{
  width:6px;height:6px;border-radius:50%;background:#98a2b3;
  animation:bl 1.2s infinite;
}
.typing i:nth-child(2){animation-delay:.2s}
.typing i:nth-child(3){animation-delay:.4s}
@keyframes bl{0%,80%,100%{opacity:.25}40%{opacity:1}}
/* Steps disclosure: parked in the header row, collapsed by default, so the
   answer text keeps its position. Overlay when open so even expanding it
   cannot push the conversation around. */
.msg .who{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
details.steps{position:relative;display:inline-block;margin:0}
details.steps>summary{
  cursor:pointer;list-style:none;font-size:11px;color:var(--dim);
  border:1px solid var(--line);border-radius:999px;padding:1px 8px;
  background:var(--panel2);user-select:none;white-space:nowrap;
}
details.steps>summary::-webkit-details-marker{display:none}
details.steps>summary:hover{border-color:var(--accent);color:var(--accent)}
details.steps[open]>summary{border-color:var(--accent);color:var(--accent)}
details.steps .steps-body{
  position:absolute;top:calc(100% + 4px);left:0;z-index:5;
  min-width:280px;max-width:min(560px,70vw);max-height:230px;overflow:auto;
  background:#fff;border:1px solid var(--line);border-radius:10px;
  box-shadow:0 8px 24px rgba(16,24,40,.14);padding:8px 10px;
  font-size:12px;color:#475467;font-weight:400;line-height:1.5;
}
.empty{
  height:100%;display:flex;flex-direction:column;align-items:center;
  justify-content:center;color:var(--dim);gap:10px;
}
.empty h1{color:var(--text);font-size:26px;margin:0}

/* ---------------- composer ---------------- */
#composer-wrap{padding:8px 0 18px;flex:0 0 auto}
#composer{
  border:1px solid var(--line);border-radius:16px;background:#fff;
  box-shadow:var(--shadow);padding:8px 10px;display:flex;flex-direction:column;
  gap:6px;
}
#composer:focus-within{border-color:var(--accent)}
#attachrow{display:flex;flex-wrap:wrap;gap:6px}
.chip{
  display:inline-flex;align-items:center;gap:6px;background:var(--panel2);
  border:1px solid var(--line);border-radius:999px;padding:3px 9px;
  font-size:12px;color:#344054;
}
.chip button{border:0;background:none;color:var(--dim);padding:0 2px}
#ta{
  border:0;resize:none;outline:none;width:100%;max-height:220px;
  padding:8px 4px;background:transparent;font-size:15px;
}
#composer-bottom{display:flex;align-items:center;gap:8px}
/* The <select> is the data source driven by the agent pill, never a second
   visible picker. It must stay focusable+in the layout so Chromium's
   showPicker() anchors to it, so it is invisible rather than display:none.
   Match the element id, not a parent: the select lives in #topbar. */
#agent-select{
  position:absolute;opacity:0;pointer-events:none;width:1px;height:1px;
  border:0;padding:0;margin:0;overflow:hidden;clip:rect(0 0 0 0);
  clip-path:inset(50%);white-space:nowrap;
}
#compose-agent{white-space:nowrap;max-width:190px;overflow:hidden;text-overflow:ellipsis}
.send{
  margin-left:auto;border:0;background:var(--accent);color:#fff;
  width:36px;height:36px;border-radius:10px;display:grid;place-items:center;
  font-size:16px;
}
.send:disabled{background:#c3cbd9;cursor:default}
.stop{background:var(--danger)}
.hint{text-align:center;font-size:11px;color:#98a2b3;margin-top:8px}

/* ---------------- modal ---------------- */
.overlay{
  position:fixed;inset:0;background:rgba(16,24,40,.45);display:none;
  align-items:center;justify-content:center;z-index:50;padding:24px;
}
.overlay.show{display:flex}
.modal{
  background:#fff;border-radius:16px;width:100%;max-width:820px;
  max-height:88vh;display:flex;flex-direction:column;
  box-shadow:0 20px 48px rgba(16,24,40,.24);
}
.modal.narrow{max-width:520px}
.modal-head{
  padding:16px 20px;border-bottom:1px solid var(--line);display:flex;
  align-items:center;gap:10px;
}
.modal-head h2{margin:0;font-size:17px;flex:1}
.modal-body{padding:16px 20px;overflow-y:auto;flex:1}
.modal-foot{
  padding:12px 20px;border-top:1px solid var(--line);display:flex;
  gap:8px;align-items:center;
}
.modal-foot .grow{flex:1}
.btn{
  border:1px solid var(--line);background:#fff;border-radius:10px;
  padding:8px 14px;color:#344054;
}
.btn:hover{background:var(--panel2)}
.btn.primary{background:var(--accent);border-color:var(--accent);color:#fff}
.btn.danger{background:var(--danger);border-color:var(--danger);color:#fff}
.btn.ghost{border:0;background:transparent}
.tabs{display:flex;gap:4px;border-bottom:1px solid var(--line);padding:0 20px}
.tab{
  border:0;background:none;padding:10px 12px;color:var(--dim);
  border-bottom:2px solid transparent;font-weight:600;
}
.tab.active{color:var(--accent);border-bottom-color:var(--accent)}
.tabpane{display:none}
.tabpane.active{display:block}
.field{margin-bottom:14px}
.field label{display:block;font-size:12px;font-weight:600;color:#344054;
  margin-bottom:5px}
.field input[type=text],.field input[type=password],.field input[type=number],
.field input[type=datetime-local],.field select,.field textarea{
  width:100%;border:1px solid var(--line);border-radius:9px;padding:8px 10px;
  background:#fff;outline:none;
}
.field input:focus,.field select:focus,.field textarea:focus{
  border-color:var(--accent);
}
.field .sub{font-size:11px;color:var(--dim);margin-top:3px}
.switch{display:flex;align-items:center;gap:10px;padding:8px 0;
  justify-content:space-between;border-bottom:1px solid #f2f4f7}
.switch .lbl{font-weight:500}
.switch .sub{font-size:11px;color:var(--dim)}
.sw{
  width:40px;height:22px;border-radius:999px;background:#d0d5dd;
  position:relative;transition:.15s;flex:0 0 40px;border:0;
}
.sw::after{
  content:"";position:absolute;top:2px;left:2px;width:18px;height:18px;
  border-radius:50%;background:#fff;transition:.15s;
}
.sw.on{background:var(--accent)}
.sw.on::after{left:20px}
.card{
  border:1px solid var(--line);border-radius:12px;padding:12px 14px;
  margin-bottom:12px;
}
.card h4{margin:0 0 8px;font-size:14px}
.table{width:100%;border-collapse:collapse;font-size:13px}
.table th{
  text-align:left;color:var(--dim);font-weight:600;font-size:11px;
  text-transform:uppercase;letter-spacing:.05em;padding:6px 8px;
  border-bottom:1px solid var(--line);
}
.table td{padding:8px;border-bottom:1px solid #f2f4f7;vertical-align:top}
.rowflex{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.tag{
  font-size:11px;padding:1px 7px;border-radius:999px;background:var(--panel2);
  color:#475467;
}
.tag.on{background:#e7f8ef;color:#027a48}
.tag.off{background:#f2f4f7;color:#667085}
.toast{
  position:fixed;bottom:22px;left:50%;transform:translateX(-50%);
  background:#101828;color:#fff;padding:10px 16px;border-radius:10px;
  font-size:13px;opacity:0;pointer-events:none;transition:.2s;z-index:99;
}
.toast.show{opacity:1}
.dropzone{
  border:2px dashed var(--line);border-radius:12px;padding:18px;
  text-align:center;color:var(--dim);margin-bottom:12px;
}
.dropzone.drag{border-color:var(--accent);background:var(--accent-dim)}
.pill-pick{cursor:pointer;user-select:none}
.pill-pick:hover{background:var(--accent-dim,#eef2ff);border-color:var(--accent,#4d6bfe)}
.pill-pick:focus-visible{outline:2px solid var(--accent,#4d6bfe);outline-offset:2px}
.pill-pick .car{opacity:.55;font-weight:600;margin-left:2px}
.outc{max-height:70px;overflow:auto;white-space:pre-wrap;font-size:12px;color:#334155}
td.nowrap{white-space:nowrap;color:#64748b;font-size:12px}
pre.out{
  background:#0f172a;color:#e2e8f0;padding:10px;border-radius:8px;
  font-size:12px;overflow:auto;max-height:240px;white-space:pre-wrap;
}
</style>
</head>
<body>

<aside id="sidebar">
  <div class="side-head">
    <div class="brand">TMEX <small>__VERSION__</small></div>
    <button class="icon-btn" id="btn-collapse" title="Hide sidebar">«</button>
  </div>
  <button class="btn-new" id="btn-new-session">＋ New chat</button>
  <div class="side-scroll">
    <div class="side-label">Chats</div>
    <div id="session-list"></div>
  </div>
  <div class="side-foot">
    <div class="row" data-open="providers">⚙ Providers &amp; Behavior</div>
    <div class="row" data-open="plugins">🧩 Plugins / MCP</div>
    <div class="row" data-open="history">📜 History &amp; Templates</div>
    <div class="row" data-open="schedules">📅 Schedules</div>
    <div class="row" data-open="agents">🤖 Agents</div>
    <div class="row" data-open="tasks">📊 Tasks &amp; Perf</div>
  </div>
</aside>

<div id="main">
  <div id="topbar">
    <button class="icon-btn" id="btn-expand" title="Show sidebar"
            style="display:none">»</button>
    <div class="pill pill-pick" id="pill-agent" role="button" tabindex="0"
         title="Click to change agent">🤖 <span>agent</span> <b class="car">▾</b></div>
    <!-- data source for both pickers; never rendered (see #agent-select CSS) -->
    <select id="agent-select" title="Agent" tabindex="-1" aria-hidden="true"></select>
    <div class="pill" id="pill-tasks"><span class="dot"></span><span>0 running</span></div>
    <div class="pill" id="pill-confirm" style="display:none">⚠ Confirm needed</div>
    <div class="grow"></div>
    <button class="pill" id="btn-settings-quick">⚙ Settings</button>
  </div>

  <div id="chat">
    <div class="wrap" id="messages"></div>
  </div>

  <div id="composer-wrap">
    <div class="wrap">
      <div id="composer">
        <div id="attachrow"></div>
        <textarea id="ta" rows="1" placeholder="Message TMEX…"></textarea>
        <div id="composer-bottom">
          <button class="icon-btn" id="btn-attach"
                  title="Attach files">📎</button>
          <button class="pill pill-pick" id="compose-agent"
                  title="Click to change agent" style="padding:4px 10px">
            🤖 <span id="compose-agent-name">agent</span> <b class="car">▾</b>
          </button>
          <button class="pill" id="btn-longterm" title="Long-term mode"
                  style="padding:4px 10px">♾</button>
          <button class="send" id="btn-send" disabled>➤</button>
        </div>
      </div>
      <div class="hint">TMEX can run commands on this machine. Review confirmations.</div>
    </div>
  </div>
</div>

<input type="file" id="file-input" multiple style="display:none">

<!-- generic modal -->
<div class="overlay" id="overlay">
  <div class="modal" id="modal">
    <div class="modal-head">
      <h2 id="modal-title">Settings</h2>
      <button class="icon-btn" id="modal-close">✕</button>
    </div>
    <div class="tabs" id="modal-tabs"></div>
    <div class="modal-body" id="modal-body"></div>
    <div class="modal-foot" id="modal-foot"></div>
  </div>
</div>

<!-- confirmation modal -->
<div class="overlay" id="confirm-overlay">
  <div class="modal narrow">
    <div class="modal-head"><h2 id="cf-title">Confirm</h2></div>
    <div class="modal-body">
      <p id="cf-msg" style="white-space:pre-wrap"></p>
      <div id="cf-extra"></div>
    </div>
    <div class="modal-foot" id="cf-foot"></div>
  </div>
</div>

<div class="toast" id="toast"></div>

""";

INDEX_JS = r"""
<script>
// ------------------------------------------------------------------ utils
const $ = (s, r=document) => r.querySelector(s);
const $$ = (s, r=document) => [...r.querySelectorAll(s)];
let STATE = {agents:[], sessions:[], settings:{}, providers:{}};
let AGENT = "";
let ATTACH = [];
let CURRENT_RUN = null;
let ACTIVE_BUBBLE = null;
let LONG_TERM = false;
let STREAM_TEXT = "";
let STEP_LOG = [];

function toast(msg){
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(t._h); t._h = setTimeout(()=>t.classList.remove("show"), 2400);
}
async function api(path, opts={}){
  const r = await fetch(path, Object.assign({headers:{"Content-Type":"application/json"}}, opts));
  if(!r.ok){ let e = {}; try{ e = await r.json(); }catch(_){}
    throw new Error(e.error || ("HTTP "+r.status)); }
  return r.json();
}
const esc = s => String(s==null?"":s).replace(/[&<>"']/g, c =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

// ------------------------------------------------------------------ state
async function loadState(restoreAgent){
  STATE = await api("/api/state");
  renderSessions();
  if(restoreAgent && STATE.current_session){
    let remembered = null;
    try{ remembered = localStorage.getItem("tmx_agent_"+STATE.current_session); }catch(_){}
    if(remembered && STATE.agents.some(a=>a.name===remembered)) AGENT = remembered;
  }
  if(!AGENT || !STATE.agents.some(a=>a.name===AGENT)){
    AGENT = (STATE.agents[0] || {}).name || "";
  }
  renderAgents();
  renderTopbar();
}
function renderTopbar(){
  syncAgentUI();
  const running = Object.values(STATE.tasks||{}).filter(t=>t.status==="running").length;
  const p = $("#pill-tasks");
  p.querySelector("span:last-child").textContent = running + " running";
  p.className = "pill" + (running? " warn": "");
  // Recover a browser whose SSE event was missed (page reloaded mid-run):
  // if the server has no live run but we still think we are running, settle.
  if(CURRENT_RUN && !(STATE.runs && STATE.runs[CURRENT_RUN])){
    if(!CURRENT_RUN_SEEN){ CURRENT_RUN_SEEN = true; }
    else finishRun(STREAM_TEXT || "■ Stopped by user.");
  }
}
let CURRENT_RUN_SEEN = false;
function renderAgents(){
  const sel = $("#agent-select");
  const names = STATE.agents.map(a => a.name);
  // A state refresh fires on every engine event while an agent runs. Each
  // refresh used to do innerHTML = ... which destroys the <option> list; if the
  // native macOS popup was open at that moment the click that picks an agent
  // was thrown away, which reads as "I can't switch agents". Only rewrite the
  // list when the set of names actually changed, and never silently revert the
  // user's choice back to whatever the <select> happened to show.
  const have = Array.from(sel.options).map(o => o.value);
  const same = have.length === names.length &&
               have.every((v, i) => v === names[i]);
  const wanted = (AGENT && names.includes(AGENT)) ? AGENT : sel.value;
  if(!same){
    sel.innerHTML = names.map(n =>
      `<option value="${esc(n)}">${esc(n)}</option>`).join("");
  }
  if(names.includes(wanted)) sel.value = wanted;
  else if(!sel.value && names.length) sel.value = names[0];
  AGENT = sel.value || "";
  syncAgentUI();
}
function syncAgentUI(){
  const n = AGENT || "";
  const info = (STATE.agents || []).find(a => a.name === n) || {};
  const pill = $("#pill-agent");
  if(pill){
    const sp = pill.querySelector("span");
    if(sp) sp.textContent = n || "no agent";
    pill.title = n ? `${n} · ${info.type || "shell"} — click to change agent`
                   : "No agent selected";
    pill.dataset.agent = n;
  }
  const cn = $("#compose-agent-name");
  if(cn) cn.textContent = n || "no agent";
  const cs = $("#agent-select");
  if(cs) cs.title = n ? `Agent: ${n}` : "Pick an agent";
}
function pickAgent(name){
  if(!name) return;
  AGENT = String(name);
  const sel = $("#agent-select");
  if(sel){
    if(![...sel.options].some(o => o.value === AGENT)){
      sel.innerHTML = (STATE.agents || []).map(a =>
        `<option value="${esc(a.name)}">${esc(a.name)}</option>`).join("");
    }
    sel.value = AGENT;
  }
  syncAgentUI();
  try{
    toast("Agent: " + AGENT);
  }catch(_){}
}
function renderSessions(){
  const box = $("#session-list");
  box.innerHTML = STATE.sessions.map(s => `
    <div class="sess ${s.id===STATE.current_session?'active':''}" data-id="${esc(s.id)}">
      <span class="nm" title="${esc(s.display)}">${esc(s.display)}</span>
      <span class="acts">
        <button class="icon-btn" data-ren="${esc(s.id)}" title="Rename">✎</button>
        <button class="icon-btn" data-del="${esc(s.id)}" title="Delete">🗑</button>
      </span>
    </div>`).join("") || '<div style="padding:8px;color:#98a2b3">No chats yet</div>';
}

// ------------------------------------------------------------------ chat
function addMsg(who, text){
  const wrap = $("#messages");
  if($(".empty", wrap)) wrap.innerHTML = "";
  const d = document.createElement("div");
  d.className = "msg " + (who==="user"?"user":"bot");
  d.innerHTML = `<div class="av">${who==="user"?"You":"T"}</div>
    <div class="body"><div class="who">${who==="user"?"You":"TMEX"}</div>
    <div class="bubble">${esc(text)}</div></div>`;
  wrap.appendChild(d);
  scrollDown();
  return d;
}
function scrollDown(){ const c = $("#chat"); c.scrollTop = c.scrollHeight; }

async function sendMessage(){
  if(CURRENT_RUN){ toast("A run is already in progress - press ■ to stop it"); return; }
  const ta = $("#ta");
  const text = ta.value.trim();
  if(!text && !ATTACH.length) return;
  const agent = $("#agent-select").value;
  if(!agent){ toast("No agent selected"); return; }
  addMsg("user", text + (ATTACH.length? "\n📎 " + ATTACH.map(a=>a.name).join(", "):""));
  ta.value = ""; ta.style.height = "auto";
  const atts = ATTACH.slice(); ATTACH = []; renderAttach();
  STREAM_TEXT = ""; STEP_LOG = [];
  const bubble = addMsg("bot", "");
  bubble.querySelector(".bubble").innerHTML =
    '<span class="typing"><i></i><i></i><i></i></span>';
  bubble._stream = true;
  ACTIVE_BUBBLE = bubble;
  try{
    const r = await api("/api/run", {method:"POST",
      body: JSON.stringify({agent, input:text, long_term:LONG_TERM, attachments:atts})});
    CURRENT_RUN = r.run_id;
    updateSend();
  }catch(e){
    bubble.querySelector(".bubble").textContent = "[error] "+e.message;
    bubble._stream = false; ACTIVE_BUBBLE = null;
    updateSend();
  }
}
function finishRun(output){
  // Target the bubble this run created, not "last .msg.bot" - a schedule or a
  // second stream could have appended one in between.
  const bot = ACTIVE_BUBBLE || $$(".msg.bot").slice(-1)[0];
  if(bot){
    bot.querySelector(".bubble").innerHTML = esc(output || STREAM_TEXT || "(no output)");
    // Steps used to be appended *after* the answer, so a long tool log shoved the
    // reply upward and you had to scroll past it. They now live in a collapsed
    // <details> in the message header row, so the answer's position never moves.
    if(STEP_LOG.length) attachSteps(bot, STEP_LOG.slice());
    bot._stream = false;
  }
  ACTIVE_BUBBLE = null;
  CURRENT_RUN = null;
  updateSend();
  if(bot) scrollDown();
}
function attachSteps(bot, steps){
  const head = bot.querySelector(".who");
  if(!head) return;
  const n = steps.length;
  const det = document.createElement("details");
  det.className = "steps";
  // Never auto-open: opening it is the only thing that can change layout, and
  // only when the user asks for it.
  det.open = false;
  const sum = document.createElement("summary");
  sum.textContent = `Steps (${n})`;
  det.appendChild(sum);
  const inner = document.createElement("div");
  inner.className = "steps-body";
  inner.innerHTML = steps.map(x=>`<div>${esc(x)}</div>`).join("");
  det.appendChild(inner);
  head.appendChild(det);
}

// ------------------------------------------------------------------ SSE
function connectSSE(){
  const es = new EventSource("/api/stream");
  es.onmessage = ev => {
    let item; try{ item = JSON.parse(ev.data); }catch(_){ return; }
    handleEvent(item.kind, item.payload);
  };
  es.onerror = () => { setTimeout(()=>{ es.close(); connectSSE(); }, 2000); };
}
function handleEvent(kind, p){
  if(kind==="agent_stream"){ STREAM_TEXT = (p||"");
    const bot = ACTIVE_BUBBLE;
    if(bot && bot._stream) bot.querySelector(".bubble").textContent = STREAM_TEXT;
    scrollDown(); return; }
  if(kind==="agent_phase"){ STEP_LOG.push("⏳ "+p); return; }
  if(kind==="agent_step"){
    if(Array.isArray(p)) STEP_LOG.push(`▸ round ${p[0]}/${p[1]} ${p[2]||""} ${p[3]||""}`);
    else STEP_LOG.push("▸ "+p);
    return; }
  if(kind==="run_done"){ finishRun(p && p.output); loadState(); return; }
  if(kind==="run_cancelled"){ finishRun(p && p.output); loadState(); return; }
  if(kind==="tasks_changed"){ loadState(); return; }
  if(kind==="sessions_changed"){ loadState(); return; }
  if(kind==="agents_changed"){ loadState(); return; }
  if(kind==="settings_changed"){ loadState(); return; }
  if(kind==="schedule_fired"){ toast("Schedule fired"); return; }
}
setInterval(async ()=>{
  try{
    const c = await api("/api/confirm");
    const p = $("#pill-confirm");
    if(c.pending.length){ p.style.display = "flex"; showConfirm(c.pending[0]); }
    else { p.style.display = "none"; if(!$("#cf-id")) $("#confirm-overlay").classList.remove("show"); }
  }catch(_){}
}, 1500);

// ------------------------------------------------------------------ confirm
async function showConfirm(req){
  if($("#cf-id") && $("#cf-id").value === req.id) return;
  $("#cf-title").textContent = req.title || "Confirm";
  $("#cf-msg").textContent = req.message || "";
  const extra = $("#cf-extra"); extra.innerHTML = "";
  const foot = $("#cf-foot"); foot.innerHTML = "";
  ["cf-id"].forEach(()=>{});
  const hidden = document.createElement("input");
  hidden.type="hidden"; hidden.id="cf-id"; hidden.value = req.id; extra.appendChild(hidden);

  if(req.kind === "yesno"){
    const yes = document.createElement("button");
    yes.className="btn primary"; yes.textContent="Allow";
    yes.onclick = ()=> answerConfirm(req.id, true);
    const no = document.createElement("button");
    no.className="btn"; no.textContent="Deny";
    no.onclick = ()=> answerConfirm(req.id, false);
    foot.append(yes, no);
  } else if(req.kind === "input"){
    const i = document.createElement("input");
    i.type="text"; i.style.cssText="width:100%;border:1px solid #e4e7ec;border-radius:9px;padding:8px 10px";
    i.value = req.default || ""; i.id = "cf-input";
    extra.appendChild(i);
    const ok = document.createElement("button");
    ok.className="btn primary"; ok.textContent="Submit";
    ok.onclick = ()=> answerConfirm(req.id, $("#cf-input").value);
    foot.append(ok);
  } else {
    (req.options||[]).forEach(o=>{
      const b = document.createElement("button");
      b.className="btn"; b.textContent = o;
      b.onclick = ()=> answerConfirm(req.id, o);
      foot.appendChild(b);
    });
  }
  $("#confirm-overlay").classList.add("show");
}
async function answerConfirm(id, value){
  await api("/api/confirm", {method:"POST", body: JSON.stringify({id, value})});
  $("#confirm-overlay").classList.remove("show");
  $("#cf-extra").innerHTML = "";
  $("#pill-confirm").style.display = "none";
}


// ------------------------------------------------------------------ modal
function openModal(title, tabs, foot){
  $("#modal-title").textContent = title;
  $("#modal-tabs").innerHTML = tabs.map((t,i)=>
    `<button class="tab ${i===0?'active':''}" data-tab="${t.id}">${esc(t.label)}</button>`).join("");
  $("#modal-body").innerHTML = tabs.map((t,i)=>
    `<div class="tabpane ${i===0?'active':''}" id="pane-${t.id}">${t.html}</div>`).join("");
  $("#modal-foot").innerHTML = "";
  (foot||[]).forEach(b=>{
    const el = document.createElement("button");
    el.className = "btn " + (b.cls||""); el.textContent = b.label;
    el.onclick = b.onClick;
    if(b.grow){ const g = document.createElement("div"); g.className="grow";
      $("#modal-foot").appendChild(g); }
    $("#modal-foot").appendChild(el);
  });
  if(!foot || !foot.length){ const g=document.createElement("div");
    g.className="grow"; $("#modal-foot").appendChild(g); }
  $$("#modal-tabs .tab").forEach(t=>t.onclick=()=>{
    $$("#modal-tabs .tab").forEach(x=>x.classList.remove("active"));
    $$(".tabpane").forEach(x=>x.classList.remove("active"));
    t.classList.add("active"); $("#pane-"+t.dataset.tab).classList.add("active");
  });
  $("#overlay").classList.add("show");
}
function closeModal(){ $("#overlay").classList.remove("show"); }

// ------------------------------------------------------------------ providers
function paneProviders(){
  const s = STATE.settings || {};
  let h = "";
  for(const [k,v] of Object.entries(STATE.providers)){
    const key = (s.keys||{})[k] || "";
    h += `<div class="card"><h4>${esc(v.label)}
      <span class="tag">${esc(v.key_env)}</span></h4>
      <div class="field"><label>API key</label>
        <input type="password" data-key="${k}" value="${esc(key)}"
               placeholder="paste key…">
        <div class="sub">Get one at ${esc(v.key_url)}</div></div>
      <div class="rowflex">
        <button class="btn" data-test="${k}">Test</button>
        <span class="sub" id="tres-${k}"></span></div></div>`;
  }
  return h;
}
function paneBehavior(){
  const s = STATE.settings || {};
  const sw = (k,lbl,sub)=>`<div class="switch"><div><div class="lbl">${lbl}</div>
    ${sub?`<div class="sub">${sub}</div>`:""}</div>
    <button class="sw ${s[k]?'on':''}" data-sw="${k}"></button></div>`;
  const num = (k,lbl)=>`<div class="field"><label>${lbl}</label>
    <input type="number" data-num="${k}" value="${esc(s[k])}"></div>`;
  return `
    ${sw("auto_env","Auto-load keys from environment","Read OPENAI_API_KEY etc.")}
    ${sw("memory_enabled","Conversation memory","")}
    ${sw("auto_confirm","Auto-confirm tool calls","Skips confirmation prompts")}
    ${sw("supervisor_enabled","Supervisor agent","")}
    ${sw("auto_alt","Auto alternate provider on failure","")}
    ${sw("dry_run","Dry run","Do not execute commands")}
    ${sw("strict_mode","Strict mode","")}
    ${sw("sandbox_shell","Sandbox shell","")}
    ${sw("scheduler_enabled","Scheduler enabled","")}
    ${sw("server_enabled","Embedded server","")}
    <div style="margin-top:14px"></div>
    ${num("max_retries","Max retries")}
    ${num("max_rounds","Max rounds")}
    ${num("long_term_max_rounds","Long-term max rounds")}
    ${num("watchdog_seconds","Watchdog seconds")}
    ${num("long_term_watchdog_seconds","Long-term watchdog seconds")}
    ${num("server_port","Server port")}`;
}
function openProviders(){
  openModal("Providers, Keys & Behavior",
    [{id:"prov",label:"Providers",html:paneProviders()},
     {id:"beh",label:"Behavior",html:paneBehavior()}],
    [{label:"Test All", cls:"", onClick:testAll},
     {grow:true},
     {label:"Cancel", cls:"", onClick:closeModal},
     {label:"Save & Close", cls:"primary", onClick:saveSettings}]);
  $$("[data-test]").forEach(b=>b.onclick = async ()=>{
    const p = b.dataset.test; $("#tres-"+p).textContent = "testing…";
    try{ const r = await api("/api/settings/test",{method:"POST",
      body:JSON.stringify({provider:p})});
      $("#tres-"+p).textContent = r.ok ? "✓ OK" : "✕ " + r.error;
    }catch(e){ $("#tres-"+p).textContent = "✕ "+e.message; }
  });
  $$(".sw").forEach(b=>b.onclick=()=>b.classList.toggle("on"));
}
async function testAll(){
  for(const p of Object.keys(STATE.providers)){
    const el = $("#tres-"+p); if(!el) continue;
    el.textContent = "testing…";
    try{ const r = await api("/api/settings/test",{method:"POST",
        body:JSON.stringify({provider:p})});
      el.textContent = r.ok ? "✓ OK" : "✕ " + r.error;
    }catch(e){ el.textContent = "✕ "+e.message; }
  }
}
async function saveSettings(){
  const keys = {};
  $$("[data-key]").forEach(i=>keys[i.dataset.key] = i.value);
  const body = {keys};
  $$("[data-sw]").forEach(b=>body[b.dataset.sw] = b.classList.contains("on"));
  $$("[data-num]").forEach(i=>body[i.dataset.num] = Number(i.value));
  await api("/api/settings",{method:"POST", body:JSON.stringify(body)});
  await loadState(); closeModal(); toast("Settings saved");
}

// ------------------------------------------------------------------ plugins
async function openPlugins(){
  const st = await api("/api/state");
  let h = `<div class="dropzone" id="plug-drop">Drop a .py plugin here or
    <b>click to choose</b></div>
    <div class="sub" style="margin-bottom:8px">Directory:
      ${esc(st.plugin_dir)}</div>`;
  h += `<div class="card"><h4>Loaded plugins (${st.plugins.length})</h4>`;
  h += st.plugins.length
    ? `<table class="table"><tr><th>Name</th></tr>` +
      st.plugins.map(p=>`<tr><td>${esc(p)}</td></tr>`).join("") + `</table>`
    : '<div class="sub">None loaded</div>';
  h += `</div>`;
  let mh = `<div class="sub" style="margin-bottom:8px">Config:
    ${esc(st.mcp_config)}</div><div class="card"><h4>MCP servers</h4>`;
  const names = Object.keys(st.mcp||{});
  mh += names.length
    ? `<table class="table"><tr><th>Server</th><th>Tools</th></tr>` +
      names.map(n=>`<tr><td>${esc(n)}</td><td>${esc((st.mcp[n]||[]).join(", "))}</td></tr>`).join("") + `</table>`
    : '<div class="sub">No MCP servers connected</div>';
  mh += `</div>`;
  openModal("Plugins & MCP",
    [{id:"plugins",label:"Plugins",html:h},
     {id:"mcp",label:"MCP",html:mh}],
    [{label:"Open folder", onClick:()=>openPath(st.plugin_dir)},
     {label:"Reload", onClick:async()=>{await api("/api/plugins/reload",{method:"POST"});toast("Reloaded");openPlugins();}},
     {grow:true},
     {label:"Close", cls:"primary", onClick:closeModal}]);
  const dz = $("#plug-drop");
  dz.onclick = ()=>{ pickPlugin(); };
  dz.ondragover = e=>{e.preventDefault();dz.classList.add("drag");};
  dz.ondragleave = ()=>dz.classList.remove("drag");
  dz.ondrop = e=>{e.preventDefault();dz.classList.remove("drag");
    uploadPlugin(e.dataTransfer.files[0]);};
}
function pickPlugin(){
  const inp = document.createElement("input");
  inp.type="file"; inp.accept=".py";
  inp.onchange = ()=> uploadPlugin(inp.files[0]);
  inp.click();
}
async function uploadPlugin(file, overwrite){
  if(!file) return;
  const fd = new FormData(); fd.append("file", file);
  if(overwrite) fd.append("overwrite","1");
  const r = await fetch("/api/plugins/import",{method:"POST",body:fd});
  const j = await r.json();
  if(j.exists && confirm("Overwrite existing plugin?")) return uploadPlugin(file,true);
  if(j.ok){ toast("Plugin imported"); openPlugins(); }
  else toast(j.error||"Failed");
}
async function openPath(p){
  await api("/api/open_path",{method:"POST", body:JSON.stringify({path:p})});
}

// ------------------------------------------------------------------ history
async function openHistory(){
  const [h, t] = await Promise.all([api("/api/history"), api("/api/templates")]);
  // The engine's HistoryStore only persists agent/command/success/ts - it never
  // stored output (verified: every one of 300 rows had an empty Output column).
  // So "a scheduled run didn't show in history" was really "it showed, but the
  // result was blank". /api/history_full joins each row with what the engine
  // still knows: the schedule's last_output and the audit trail (stderr).
  let OUT = {};
  try{ OUT = (await api("/api/history_full")).outputs || {}; }catch(_){ }
  const rows = (h.history||[]).map((r,i)=>{
    const inp = r.command ?? r.input ?? "";
    const st = (r.success === false) ? '<span class="tag off">fail</span>'
             : (r.success === true)  ? '<span class="tag on">ok</span>' : "";
    const o = OUT[`${r.agent}\u0000${r.command}\u0000${r.ts}`] || "";
    const outCell = o
      ? `<div class="outc" title="${esc(String(o).slice(0,1500))}">${esc(String(o).slice(0,200))}</div>`
      : '<span class="sub">—</span>';
    const ts = r.ts ? String(r.ts).replace("T"," ") : "";
    return `<tr><td class="nowrap">${esc(ts)}</td>
    <td><b>${esc(r.agent||"")}</b></td>
    <td><div style="max-height:70px;overflow:auto">${esc(String(inp).slice(0,300))}</div></td>
    <td>${st}</td>
    <td>${outCell}</td></tr>`;}).join("");
  const hh = `<table class="table"><tr><th>When</th><th>Agent</th>
    <th>Command</th><th>OK</th><th>Output</th></tr>
    ${rows || '<tr><td colspan="5" class="sub">No history</td></tr>'}</table>
    <div class="sub" style="margin-top:8px">
      Showing the most recent ${(h.history||[]).length} runs
      (engine keeps the newest 300).</div>`;
  const tt = `<div class="field"><label>New template name</label>
    <input type="text" id="tpl-name"></div>
    <div class="field"><label>Text</label>
    <textarea id="tpl-text" rows="4"></textarea></div>
    <button class="btn primary" id="tpl-add">Add template</button>
    <div style="margin-top:14px"></div>
    <table class="table"><tr><th>Name</th><th>Text</th><th></th></tr>
    ${(t.templates||[]).map((x,i)=>`<tr><td>${esc(x.name)}</td>
      <td>${esc((x.text||"").slice(0,80))}</td>
      <td><button class="icon-btn" data-tpl-del="${i}">🗑</button></td></tr>`).join("")
      || '<tr><td colspan="3" class="sub">No templates</td></tr>'}</table>`;
  openModal("History & Templates",
    [{id:"hist",label:"History",html:hh},
     {id:"tpl",label:"Templates",html:tt}],
    [{grow:true},{label:"Close", cls:"primary", onClick:closeModal}]);
  $("#tpl-add").onclick = async ()=>{
    await api("/api/templates/add",{method:"POST", body:JSON.stringify({
      name:$("#tpl-name").value, text:$("#tpl-text").value})});
    openHistory(); toast("Template added");
  };
  $$("[data-tpl-del]").forEach(b=>b.onclick=async()=>{
    await api("/api/templates/delete",{method:"POST",
      body:JSON.stringify({index:Number(b.dataset.tplDel)})});
    openHistory();
  });
}

// ------------------------------------------------------------------ schedules
async function openSchedules(){
  const d = await api("/api/schedules");
  const rows = (d.schedules||[]).map(s=>`
    <tr><td>${esc(s.agent)}</td>
      <td>${esc((s.input||"").slice(0,60))}</td>
      <td>${esc((s.run_at||"").replace("T"," "))}</td>
      <td>${esc(s.repeat||"none")}</td>
      <td><span class="tag ${s.enabled?'on':'off'}">${s.enabled?"on":"off"}</span></td>
      <td class="rowflex">
        <button class="icon-btn" data-sch-run="${esc(s.id)}" title="Run now">▶</button>
        <button class="icon-btn" data-sch-tog="${esc(s.id)}" title="Enable/Disable">⏻</button>
        <button class="icon-btn" data-sch-del="${esc(s.id)}" title="Delete">🗑</button>
      </td></tr>`).join("");
  const html = `
    <div class="card"><h4>New / edit schedule</h4>
      <div class="field"><label>Agent</label>
        <select id="sc-agent">${STATE.agents.map(a=>`<option>${esc(a.name)}</option>`).join("")}</select></div>
      <div class="field"><label>Input</label>
        <textarea id="sc-input" rows="2"></textarea></div>
      <div class="field"><label>Run at</label>
        <input type="datetime-local" id="sc-when"></div>
      <div class="field"><label>Repeat</label>
        <select id="sc-repeat"><option>none</option><option>hourly</option>
        <option>daily</option><option>weekly</option></select></div>
      <div class="switch"><div class="lbl">Long-term mode</div>
        <button class="sw" id="sc-lt"></button></div>
      <div style="margin-top:12px"><button class="btn primary" id="sc-save">Save schedule</button></div>
    </div>
    <table class="table"><tr><th>Agent</th><th>Input</th><th>Run at</th>
      <th>Repeat</th><th>State</th><th></th></tr>
      ${rows || '<tr><td colspan="6" class="sub">No schedules</td></tr>'}</table>`;
  openModal("Schedules",[{id:"sch",label:"Schedules",html}],
    [{label:"Refresh", onClick:openSchedules},{grow:true},
     {label:"Close", cls:"primary", onClick:closeModal}]);
  $("#sc-lt").onclick = e=>e.target.classList.toggle("on");
  $("#sc-save").onclick = async ()=>{
    try{
      await api("/api/schedules/save",{method:"POST", body:JSON.stringify({
        agent:$("#sc-agent").value, input:$("#sc-input").value,
        run_at:$("#sc-when").value, repeat:$("#sc-repeat").value,
        long_term:$("#sc-lt").classList.contains("on")})});
      toast("Schedule saved"); openSchedules();
    }catch(e){ toast(e.message); }
  };
  $$("[data-sch-run]").forEach(b=>b.onclick=async()=>{
    await api("/api/schedules/run_now",{method:"POST",
      body:JSON.stringify({id:b.dataset.schRun})});
    toast("Running now");
  });
  $$("[data-sch-tog]").forEach(b=>b.onclick=async()=>{
    await api("/api/schedules/toggle",{method:"POST",
      body:JSON.stringify({id:b.dataset.schTog})});
    openSchedules();
  });
  $$("[data-sch-del]").forEach(b=>b.onclick=async()=>{
    if(!confirm("Delete this schedule?")) return;
    await api("/api/schedules/delete",{method:"POST",
      body:JSON.stringify({id:b.dataset.schDel})});
    openSchedules();
  });
}

// ------------------------------------------------------------------ agents
async function openAgents(){
  const rows = (STATE.agents||[]).map(a=>`
    <tr><td><b>${esc(a.name)}</b></td><td><span class="tag">${esc(a.type||"shell")}</span></td>
      <td>${esc((a.description||"").slice(0,80))}</td>
      <td class="rowflex">
        <button class="icon-btn" data-ag-edit="${esc(a.name)}">✎</button>
        <button class="icon-btn" data-ag-del="${esc(a.name)}">🗑</button>
      </td></tr>`).join("");
  const html = `<button class="btn primary" id="ag-new">＋ New agent</button>
    <div style="margin-top:12px"></div>
    <table class="table"><tr><th>Name</th><th>Type</th><th>Description</th><th></th></tr>
    ${rows || '<tr><td colspan="4" class="sub">No agents</td></tr>'}</table>`;
  openModal("Agents",[{id:"ag",label:"Agents",html}],
    [{grow:true},{label:"Close", cls:"primary", onClick:closeModal}]);
  $("#ag-new").onclick = ()=> agentForm(null);
  $$("[data-ag-edit]").forEach(b=>b.onclick=()=>
    agentForm(STATE.agents.find(a=>a.name===b.dataset.agEdit)));
  $$("[data-ag-del]").forEach(b=>b.onclick=async()=>{
    if(!confirm("Delete agent "+b.dataset.agDel+"?")) return;
    await api("/api/agent/delete",{method:"POST",
      body:JSON.stringify({name:b.dataset.agDel})});
    await loadState(); openAgents();
  });
}
function agentForm(a){
  const isNew = !a;
  a = a || {name:"",type:"shell",description:"",command:""};
  const html = `
    <div class="field"><label>Name</label>
      <input type="text" id="af-name" value="${esc(a.name)}"></div>
    <div class="field"><label>Type</label>
      <select id="af-type">
        ${["shell","llm","agentic"].map(t=>
          `<option ${a.type===t?"selected":""}>${t}</option>`).join("")}
      </select></div>
    <div class="field"><label>Description</label>
      <input type="text" id="af-desc" value="${esc(a.description||"")}"></div>
    <div class="field" id="af-cmd-wrap"><label>Command</label>
      <textarea id="af-cmd" rows="3">${esc(a.command||"")}</textarea>
      <div class="sub">Shell template, e.g. echo {input}</div></div>
    <div class="field" id="af-prov-wrap"><label>Provider</label>
      <select id="af-prov">${Object.keys(STATE.providers).map(p=>
        `<option ${a.provider===p?"selected":""}>${p}</option>`).join("")}</select></div>
    <div class="field" id="af-model-wrap"><label>Model</label>
      <input type="text" id="af-model" value="${esc(a.model||"")}"></div>
    <div class="field" id="af-sp-wrap"><label>System prompt</label>
      <textarea id="af-sp" rows="4">${esc(a.system_prompt||"")}</textarea></div>
    <div class="field" id="af-mr-wrap"><label>Max rounds (agentic)</label>
      <input type="number" id="af-mr" value="${esc(a.max_rounds||"")}"></div>`;
  openModal(isNew?"New Agent":"Edit Agent",[{id:"af",label:"Agent",html}],
    [{label:"Cancel", onClick:openAgents},{grow:true},
     {label:"Save", cls:"primary", onClick:async()=>{
       try{
         await api("/api/agent/save",{method:"POST", body:JSON.stringify({
           original: isNew?null:a.name,
           name: $("#af-name").value, type: $("#af-type").value,
           description: $("#af-desc").value, command: $("#af-cmd").value,
           provider: $("#af-prov").value, model: $("#af-model").value,
           system_prompt: $("#af-sp").value, max_rounds: $("#af-mr").value})});
         await loadState(); openAgents(); toast("Agent saved");
       }catch(e){ toast(e.message); }
     }}]);
  const sync = ()=>{ const t = $("#af-type").value;
    ["cmd","prov","model","sp","mr"].forEach(k=>{
      const w = $("#af-"+k+"-wrap"); if(!w) return;
      w.style.display = (k==="cmd") ? (t==="shell"?"block":"none")
        : (t==="shell"?"none":"block");
    });
  };
  $("#af-type").onchange = sync; sync();
}

// ------------------------------------------------------------------ tasks
async function openTasks(){
  const d = await api("/api/perf");
  const rows = Object.values(d.tasks||{}).map(t=>`
    <tr><td>${esc(t.agent)}</td><td>${esc(t.status)}</td>
      <td>${esc((t.input||"").slice(0,50))}</td>
      <td>${esc((t.output||"").slice(0,120))}</td></tr>`).join("");
  const perf = JSON.stringify(d.perf||{}, null, 2);
  openModal("Tasks & Performance",
    [{id:"tk",label:"Tasks",html:`<table class="table">
      <tr><th>Agent</th><th>Status</th><th>Input</th><th>Output</th></tr>
      ${rows||'<tr><td colspan="4" class="sub">No tasks</td></tr>'}</table>`},
     {id:"pf",label:"Performance",html:`<pre class="out">${esc(perf)}</pre>`}],
    [{label:"Refresh", onClick:openTasks},{grow:true},
     {label:"Close", cls:"primary", onClick:closeModal}]);
}

// ------------------------------------------------------------------ attach
function renderAttach(){
  $("#attachrow").innerHTML = ATTACH.map((a,i)=>`
    <span class="chip">📎 ${esc(a.name)}
      <button data-rm="${i}">✕</button></span>`).join("");
  $$("[data-rm]").forEach(b=>b.onclick=()=>{
    ATTACH.splice(Number(b.dataset.rm),1); renderAttach(); updateSend();});
  updateSend();
}
async function uploadFiles(files){
  if(!files || !files.length) return;
  const fd = new FormData();
  [...files].forEach(f=>fd.append("files", f));
  const r = await fetch("/api/upload",{method:"POST",body:fd});
  const j = await r.json();
  if(j.ok){ ATTACH = ATTACH.concat(j.files); renderAttach();
    toast(j.files.length+" file(s) attached"); }
  else toast("Upload failed");
}
function updateSend(){
  // The primary button is a two-state control: send when idle, STOP when a
  // run is in flight.  It must never be disabled *because* a run is active -
  // that made the stop affordance unclickable.
  const b = $("#btn-send");
  if(CURRENT_RUN){ b.disabled = false; b.classList.add("stop"); b.textContent = "■"; return; }
  b.classList.remove("stop"); b.textContent = "➤";
  b.disabled = !($("#ta").value.trim() || ATTACH.length);
}

// ------------------------------------------------------------------ wiring
document.addEventListener("DOMContentLoaded", async ()=>{
  await loadState();
  connectSSE();

  const ta = $("#ta");
  ta.oninput = ()=>{ ta.style.height="auto"; ta.style.height=Math.min(ta.scrollHeight,220)+"px"; updateSend(); };
  ta.onkeydown = e=>{ if(e.key==="Enter" && !e.shiftKey){ e.preventDefault(); sendMessage(); } };

  $("#btn-send").onclick = async ()=>{
    if(CURRENT_RUN){
      const b = $("#btn-send");
      const rid = CURRENT_RUN;
      b.disabled = true; b.textContent = "…";
      // Optimistic, immediate visual acknowledgement: the user pressed stop,
      // so the chat must show a stopped state at once rather than after the
      // engine finishes unwinding.  finishRun() is idempotent per bubble, and
      // the real run_cancelled event overwrites this text if it differs.
      if(ACTIVE_BUBBLE && ACTIVE_BUBBLE._stream){
        ACTIVE_BUBBLE.querySelector(".bubble").textContent =
          "■ Stopping… (terminating subprocess)";
      }
      try{
        const r = await api("/api/cancel",{method:"POST",
          body: JSON.stringify({run_id: rid})});
        if(!r || r.ok === false){
          // Nothing on the server side claimed it - settle the UI so the
          // button can never be stuck showing a stop state forever.
          toast(r && r.reason ? r.reason : "Nothing to stop");
          finishRun("■ Stopped by user.");
        } else {
          toast(r.pids && r.pids.length
                ? "Stopping — killed pid " + r.pids.join(", ")
                : "Stopping…");
          // Failsafe: if no run_cancelled arrives within 12s, settle the UI.
          const rid2 = rid;
          setTimeout(()=>{
            if(CURRENT_RUN === rid2){
              finishRun("■ Stopped by user.");
            }
          }, 12000);
        }
      }catch(e){
        toast("Stop failed: "+e.message);
        finishRun("■ Stopped by user.");
      } finally {
        updateSend();
      }
      return;
    }
    sendMessage();
  };
  $("#btn-new-session").onclick = async ()=>{
    await api("/api/session/new",{method:"POST"});
    $("#messages").innerHTML = "";
    await loadState();
  };
  $("#btn-attach").onclick = ()=> $("#file-input").click();
  $("#file-input").onchange = e=>{ uploadFiles(e.target.files); e.target.value=""; };
  $("#btn-longterm").onclick = ()=>{
    LONG_TERM = !LONG_TERM;
    $("#btn-longterm").style.background = LONG_TERM? "var(--accent)":"";
    $("#btn-longterm").style.color = LONG_TERM? "#fff":"";
  };
  $("#agent-select").onchange = (ev)=>{
    const v = ev.target.value;
    pickAgent(v);
    if(STATE.agents.some(a=>a.name===v)){
      const s = STATE.sessions.find(x=>x.id===STATE.current_session);
      const tmp = {agents:STATE.agents, sessions:STATE.sessions,
                   settings:STATE.settings, current_session:STATE.current_session};
      // remember the agent on the current session, best-effort, like the Tk app
      if(tmp.current_session){
        try{ localStorage.setItem("tmx_agent_"+tmp.current_session, v); }catch(_){}
      }
    }
  };
  const _chip = $("#compose-agent");
  if(_chip){
    _chip.addEventListener("click", (e)=>{
      e.preventDefault();
      const s = $("#agent-select");
      if(!s) return;
      s.focus();
      if(typeof s.showPicker === "function"){ try{ s.showPicker(); return; }catch(_){} }
      s.click();
    });
  }
  const _pill = $("#pill-agent");
  if(_pill){
    const openPicker = (e)=>{
      e.preventDefault();
      const s = $("#agent-select");
      if(!s) return;
      s.focus();
      // Chromium honours showPicker(); other engines fall back to focus+click.
      if(typeof s.showPicker === "function"){ try{ s.showPicker(); return; }catch(_){} }
      s.click();
    };
    _pill.addEventListener("click", openPicker);
    _pill.addEventListener("keydown", e=>{
      if(e.key==="Enter" || e.key===" "){ openPicker(e); }
      else if(e.key==="ArrowLeft" || e.key==="ArrowRight"){
        const names = STATE.agents.map(a=>a.name);
        if(!names.length) return;
        let i = names.indexOf(AGENT);
        i = (i + (e.key==="ArrowRight"?1:-1) + names.length) % names.length;
        pickAgent(names[i]); e.preventDefault();
      }
    });
  }

  $("#btn-collapse").onclick = ()=>{
    $("#sidebar").classList.add("collapsed");
    $("#btn-expand").style.display = "block";
  };
  $("#btn-expand").onclick = ()=>{
    $("#sidebar").classList.remove("collapsed");
    $("#btn-expand").style.display = "none";
  };
  $("#btn-settings-quick").onclick = openProviders;
  $("#modal-close").onclick = closeModal;
  $("#overlay").onclick = e=>{ if(e.target.id==="overlay") closeModal(); };

  $$("[data-open]").forEach(el=>el.onclick = ()=>{
    const k = el.dataset.open;
    if(k==="providers") openProviders();
    if(k==="plugins") openPlugins();
    if(k==="history") openHistory();
    if(k==="schedules") openSchedules();
    if(k==="agents") openAgents();
    if(k==="tasks") openTasks();
  });

  $("#session-list").addEventListener("click", async e=>{
    const ren = e.target.closest("[data-ren]");
    const del = e.target.closest("[data-del]");
    const row = e.target.closest(".sess");
    // Every branch is guarded: an unhandled rejection here used to abort the
    // rest of the handler chain and leave the UI looking unresponsive.
    try{
      if(ren){ const id = ren.dataset.ren;
        const nm = prompt("Rename chat:", ""); if(nm===null) return;
        await api("/api/session/rename",{method:"POST",
          body:JSON.stringify({id, name:nm})});
        await loadState(); toast("Chat renamed"); return; }
      if(del){ if(!confirm("Delete this chat?")) return;
        await api("/api/session/delete",{method:"POST",
          body:JSON.stringify({id:del.dataset.del})});
        $("#messages").innerHTML=""; ACTIVE_BUBBLE=null;
        await loadState(true); return; }
      if(row){ await api("/api/session/switch",{method:"POST",
          body:JSON.stringify({id:row.dataset.id})});
        await loadState(true); await loadTranscript(); }
    }catch(err){
      toast("Session action failed: " + (err && err.message ? err.message : err));
    }
  });

  // drag & drop anywhere in chat
  ["dragover","drop"].forEach(ev=>document.addEventListener(ev,e=>e.preventDefault()));
  document.addEventListener("drop", e=>{
    if(e.dataTransfer && e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files);
  });

  $("#messages").innerHTML = `<div class="empty">
    <h1>How can I help?</h1>
    <div>Pick an agent below, then type a message.</div></div>`;
  await loadTranscript();
  updateSend();
});

async function loadTranscript(){
  try{
    const d = await api("/api/session/transcript");
    const msgs = d.messages || [];
    const wrap = $("#messages");
    if(!msgs.length){
      wrap.innerHTML = `<div class="empty"><h1>How can I help?</h1>
        <div>Pick an agent below, then type a message.</div></div>`;
      return;
    }
    wrap.innerHTML = "";
    msgs.forEach(m=>{
      const role = (m.role||"").toLowerCase();
      if(role==="user") addMsg("user", m.content||"");
      else if(role==="assistant") addMsg("bot", m.content||"");
    });
  }catch(_){}
}
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Routes: page
# ---------------------------------------------------------------------------
@app.get("/")
def index():
    html = INDEX_HTML.replace("__VERSION__", VERSION) + INDEX_JS
    return Response(html, mimetype="text/html")


@app.get("/api/events")
def api_events_recent():
    return jsonify({"events": BUS.recent(120)})


@app.errorhandler(404)
def _nf(e):
    if request.path.startswith("/api/"):
        return jsonify({"error": "not found"}), 404
    return index()


# ---------------------------------------------------------------------------
# Launcher
# ---------------------------------------------------------------------------
def _is_termux():
    """Use the engine's own detection when available (T1)."""
    try:
        if hasattr(core, "is_termux"):
            return bool(core.is_termux())
    except Exception:
        pass
    return ("com.termux" in os.environ.get("PREFIX", "")
            or os.path.exists("/data/data/com.termux"))


def _free_port(preferred, host="127.0.0.1"):
    import socket
    for p in [preferred] + list(range(preferred + 1, preferred + 40)):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            # Probe against the SAME interface we will bind, else a port can
            # look free on loopback but collide on 0.0.0.0.
            s.bind((host, p))
            s.close()
            return p
        except OSError:
            continue
    return preferred


def _find_chrome():
    """Locate a Chromium binary. On Termux the app is sandboxed (T2), so a
    filesystem path is usually unavailable and termux-open-url is used."""
    cands = [
        "/data/data/com.termux/files/usr/bin/chromium-browser",
        "/data/data/com.termux/files/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/usr/bin/chromium",
        "/usr/bin/google-chrome",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        os.path.expanduser(
            "~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    ]
    for c in cands:
        if os.path.exists(c):
            return c
    return None


def _open_via_termux(url):
    """Android: hand the URL to the OS so the default browser picks it up.

    termux-open-url is what actually works from a Termux shell; the Chromium
    binary itself lives in a separate app sandbox and cannot be exec'd.
    """
    for cmd in (["termux-open-url", url], ["termux-open", url],
                ["am", "start", "-a", "android.intent.action.VIEW",
                 "-d", url]):
        if shutil.which(cmd[0]):
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            print(f"[termux] opened browser via {cmd[0]}")
            return True
    return False


def open_window(url, mode="auto"):
    """Open the UI. Termux-first, then any desktop fallback (T2)."""
    if mode == "none":
        print("[termux] open this in a browser:", url)
        return
    if _is_termux():
        if mode in ("auto", "chrome", "default") and _open_via_termux(url):
            return
        # No intent handler: do not pretend it worked.
        print("[termux] could not launch a browser automatically.")
        print("[termux] Open this URL yourself:", url)
        print("[termux] If you have no browser CLI, install Termux:API and")
        print("[termux] run:  pkg install termux-api")
        return
    chrome = _find_chrome()
    if mode in ("chrome", "auto") and chrome and sys.platform == "darwin":
        # macOS-only path, kept for parity with web.py.
        prof = os.path.join(core.BASE_DIR, ".web_profile")
        os.makedirs(prof, exist_ok=True)
        try:
            subprocess.Popen([
                chrome, f"--app={url}",
                f"--user-data-dir={prof}",
                "--no-first-run", "--no-default-browser-check",
                "--window-size=1400,900",
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print("[termux] opened Chrome app window")
            return
        except Exception as e:
            print("[termux] chrome launch failed:", e)
    if mode in ("chrome", "auto") and chrome:
        try:
            subprocess.Popen([chrome, "--new-window", url],
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            print("[termux] opened Chromium window")
            return
        except Exception as e:
            print("[termux] chromium launch failed:", e)
    if mode in ("webview", "auto"):
        try:
            import webview
            webview.create_window("TMEX " + VERSION, url,
                                  width=1400, height=900)
            webview.start()
            return
        except Exception as e:
            print("[termux] pywebview unavailable:", e)
    webbrowser.open(url)
    print("[termux] opened default browser")


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="TMX UI2 web front-end (Termux build)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default=None,
                    help="bind address; defaults to 0.0.0.0 on Termux, "
                         "127.0.0.1 elsewhere")
    ap.add_argument("--browser", default="auto",
                    choices=["auto", "chrome", "webview", "default", "none"])
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--debug", action="store_true")
    a = ap.parse_args(argv)

    on_termux = _is_termux()

    # T1: default bind differs. Loopback-only is the "page won't load" bug.
    host = a.host if a.host else ("0.0.0.0" if on_termux else "127.0.0.1")

    init_manager()

    from werkzeug.serving import make_server
    port = _free_port(a.port, host)
    srv = make_server(host, port, app, threaded=True)

    # Show a URL the phone can actually use.
    if host in ("0.0.0.0", "::"):
        shown_host = "127.0.0.1"
    else:
        shown_host = host
    url = f"http://{shown_host}:{port}/"
    print(f"[termux] TMEX {VERSION} serving on http://{host}:{port}/")
    if on_termux and host == "0.0.0.0":
        print(f"[termux] open on this device: {url}")
        print("[termux] loopback is bound via 0.0.0.0; if the page still "
              "will not load, try --host 127.0.0.1")

    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    if not a.no_open:
        time.sleep(0.4)
        open_window(url, a.browser)
    else:
        print("[termux] --no-open set; open the URL above yourself")

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[termux] shutting down")
        BROKER.close_all()
        try:
            srv.shutdown()
        except Exception:
            pass


if __name__ == "__main__":
    main()
