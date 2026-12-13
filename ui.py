"""ui.py - tkinter interface: theme, windows, dialogs, main app.
Extracted verbatim from appv2.py. The only file you should need to edit
to change the look of the app."""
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
from plugins import *  # noqa: F401,F403
from brain import *  # noqa: F401,F403


# =======================================================================
# SECTION: Interface
# =======================================================================

# ---------------------------------------------------------------------------
# UI theme
# ---------------------------------------------------------------------------
def apply_theme(root):
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    root.configure(bg=THEME["bg"])
    style.configure(".", background=THEME["bg"], foreground=THEME["text"],
                    fieldbackground=THEME["panel_alt"],
                    bordercolor=THEME["border"],
                    font=UI_FONT)
    style.configure("TFrame", background=THEME["bg"])
    style.configure("Card.TFrame", background=THEME["panel"])
    style.configure("TLabel", background=THEME["bg"], foreground=THEME["text"],
                    font=UI_FONT)
    style.configure("Card.TLabel", background=THEME["panel"],
                    foreground=THEME["text"], font=UI_FONT)
    style.configure("Dim.TLabel", background=THEME["bg"],
                    foreground=THEME["text_dim"], font=UI_FONT_SMALL)
    style.configure("CardDim.TLabel", background=THEME["panel"],
                    foreground=THEME["text_dim"], font=UI_FONT_SMALL)
    style.configure("Header.TLabel", background=THEME["bg"],
                    foreground=THEME["text"], font=UI_FONT_TITLE)
    style.configure("CardHeader.TLabel", background=THEME["panel"],
                    foreground=THEME["text"], font=UI_FONT_LARGE)
    style.configure("Sub.TLabel", background=THEME["bg"],
                    foreground=THEME["text_dim"], font=UI_FONT_SMALL)
    style.configure("TLabelframe", background=THEME["panel"],
                    bordercolor=THEME["border"], relief="solid", borderwidth=1)
    style.configure("TLabelframe.Label", background=THEME["panel"],
                    foreground=THEME["accent"], font=UI_FONT_BOLD)
    style.configure("TButton", background=THEME["panel_alt"],
                    foreground=THEME["text"], borderwidth=0, padding=(10, 6),
                    font=UI_FONT)
    style.map("TButton", background=[("active", THEME["border"]),
                                     ("pressed", THEME["accent"]),
                                     ("disabled", THEME["panel"])],
              foreground=[("disabled", THEME["text_dim"])])
    style.configure("Accent.TButton", background=THEME["accent"],
                    foreground="#0b1220", font=UI_FONT_BOLD, padding=(14, 7))
    style.map("Accent.TButton", background=[("active", THEME["accent_hi"]),
                                            ("pressed", THEME["accent"])])
    style.configure("Danger.TButton", background=THEME["danger"],
                    foreground="#fff", padding=(10, 6), font=UI_FONT)
    style.configure("Stop.TButton", background="#a3261d", foreground="#fff",
                    font=UI_FONT_BOLD, padding=(14, 7))
    style.configure("Ghost.TButton", background=THEME["panel"],
                    foreground=THEME["text_dim"], padding=(6, 4), font=UI_FONT_SMALL)
    style.map("Ghost.TButton",
              background=[("active", THEME["panel_alt"]),
                          ("pressed", THEME["border"])],
              foreground=[("active", THEME["text"]),
                          ("pressed", THEME["accent_hi"])])
    style.map("Danger.TButton",
              background=[("active", "#ff6b63"), ("pressed", "#c9302c")])
    style.map("Stop.TButton",
              background=[("active", "#c9302c"), ("pressed", "#8b1f18")])
    style.configure("TEntry", fieldbackground=THEME["panel_alt"],
                    foreground=THEME["text"], bordercolor=THEME["border"],
                    insertcolor=THEME["text"], padding=6, font=UI_FONT)
    style.configure("TCombobox", fieldbackground=THEME["panel_alt"],
                    foreground=THEME["text"], bordercolor=THEME["border"],
                    padding=5, font=UI_FONT)
    style.configure("TCheckbutton", background=THEME["panel"],
                    foreground=THEME["text"], font=UI_FONT)
    style.configure("Treeview", background=THEME["panel"],
                    fieldbackground=THEME["panel"], foreground=THEME["text"],
                    rowheight=26, borderwidth=0, font=UI_FONT)
    style.configure("Treeview.Heading", background=THEME["panel_alt"],
                    foreground=THEME["text_dim"], padding=(6, 6),
                    font=UI_FONT_BOLD)
    style.map("Treeview", background=[("selected", THEME["accent"])],
              foreground=[("selected", "#0b1220")])
    style.configure("TNotebook", background=THEME["bg"], borderwidth=0)
    style.configure("TNotebook.Tab", background=THEME["panel_alt"],
                    foreground=THEME["text"], padding=(12, 6), font=UI_FONT)
    style.map("TNotebook.Tab",
              background=[("selected", THEME["panel"])],
              foreground=[("selected", THEME["accent_hi"])])

def windowing_system(widget):
    """Return 'aqua', 'win32', 'x11' … cached per interpreter."""
    if "ws" in _WS_CACHE:
        return _WS_CACHE["ws"]
    try:
        ws = str(widget.tk.call("tk", "windowingsystem"))
    except Exception:
        ws = ""
    _WS_CACHE["ws"] = ws
    return ws

def _flash_topmost(win, ms=140):
    try:
        if win.winfo_exists():
            win.attributes("-topmost", False)
    except Exception:
        pass

def ensure_front(win, parent=None):
    """Raise `win`, give it keyboard focus and (on macOS) a short topmost
    pulse so it cannot open *behind* the main window."""
    try:
        win.deiconify()
    except Exception:
        pass
    if parent is not None:
        try:
            win.transient(parent)
        except Exception:
            pass
    try:
        win.lift()
    except Exception:
        pass
    if windowing_system(win) == "aqua":
        try:
            win.attributes("-topmost", True)
            win.after(140, lambda w=win: _flash_topmost(w))
        except Exception:
            pass
    # focus_set (WM-respecting), not focus_force: forcing focus is what made
    # dialogs steal the keyboard back from the user's chosen window.
    try:
        win.focus_set()
    except Exception:
        pass

def present_modal(win, parent=None, grab=True):
    """Map a dialog, *then* take the grab, *then* focus it.

    Grabbing before the window is viewable is what leaves Tk with a grab
    aimed at an unmapped window - the classic "app ignores my clicks" bug.
    ``wait_visibility`` (not a blind 10 ms timer) guarantees the window is
    mapped, so ``grab_set`` succeeds on i3/sway and GNOME alike.
    """
    ensure_front(win, parent)

    def _grab():
        if not win.winfo_exists():
            return
        try:
            win.wait_visibility()
        except Exception:
            pass
        if grab:
            try:
                win.grab_set()
            except Exception:
                pass          # WM refused (yet) - the modal still works
        try:
            win.focus_set()
        except Exception:
            pass

    try:
        win.after(10, _grab)
    except Exception:
        pass

def wire_modal_close(win, on_close=None):
    """Closing a modal must always release the grab, otherwise every later
    click on the main window is swallowed.

    Order matters and is enforced with try/finally: release the grab, restore
    focus to the parent *politely* (after_idle + focus_set), then destroy.
    """
    closed = {"done": False}

    def _parent():
        try:
            return win.master if win.master is not None else None
        except Exception:
            return None

    def _close():
        if closed["done"]:
            return
        closed["done"] = True
        parent = _parent()
        try:
            try:
                hit = win.grab_current()
            except Exception:
                hit = None
            # Release only our own grab - grab_release() on a window that
            # does not own the grab silently clears a global grab held by a
            # child dialog, which is how parents became unclickable.
            if hit is not None:
                try:
                    if str(hit) == str(win):
                        win.grab_release()
                except Exception:
                    pass
        finally:
            try:
                try:
                    if on_close:
                        on_close()
                except Exception as e:
                    logging.warning(f"modal on_close failed: {e}")
                try:
                    win.destroy()
                except Exception:
                    pass
            finally:
                # Never focus_force the parent - let the WM hand focus back.
                if parent is not None:
                    try:
                        parent.after_idle(parent.focus_set)
                    except Exception:
                        pass

    try:
        win.protocol("WM_DELETE_WINDOW", _close)
    except Exception:
        pass
    # Escape behaves like the close button (and releases the grab).
    try:
        win.bind("<Escape>", lambda e: _close(), add="+")
    except Exception:
        pass
    return _close

def _fit_window(root, pref_w, pref_h, min_w=640, min_h=420):
    """Size the window to the screen instead of hard-coding a geometry that
    is wider than the display (which clips the panes and hides controls)."""
    try:
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
    except Exception:
        root.geometry(f"{pref_w}x{pref_h}")
        root.minsize(min_w, min_h)
        return
    w = min(pref_w, int(sw * 0.94))
    h = min(pref_h, int(sh * 0.90))
    w = max(w, min_w)
    h = max(h, min_h)
    x = max(0, (sw - w) // 2)
    y = max(0, (sh - h) // 3)
    root.geometry(f"{w}x{h}+{x}+{y}")
    root.minsize(min_w, min_h)

def _install_click_to_raise(root):
    """A1: clicking anywhere in the main window body raises and focuses it.

    Bound on the toplevel (add="+", so existing bindings survive) and *not*
    with bind_all: an app-wide binding would also fire for clicks inside
    dialogs and would lift the main window over the dialog it just opened.

    The handler is deliberately *passive* when the app already holds the
    keyboard.  Tk's own Button-1 handling on an Entry/Text is what focuses
    the widget and places the caret; overriding it (e.g. with
    ``root.after_idle(root.focus_set)``) dragged focus back to the toplevel
    and made the input box untypable - the "can't type or send" regression.
    """

    def _raise_on_click(event):
        try:
            if event.widget.winfo_toplevel() is not root:
                return                  # click belongs to a dialog
            if root.state() == "withdrawn":
                return
        except Exception:
            return
        # Nothing to do unless the app is genuinely inactive: when a widget
        # already holds the keyboard, Tk's native click handling must win.
        # ``focus_displayof()`` can return this toplevel (not None) on macOS;
        # collapsing it to a bool only asks "does *any* widget in this app
        # have focus", which is the question we actually care about.
        try:
            if bool(root.focus_displayof()):
                return
        except Exception:
            return
        try:
            root.lift()
        except Exception:
            pass
        # Ask the WM for focus once, and only if focus has not already landed
        # on a child widget in the meantime.  focus_set (never focus_force)
        # keeps the WM's own focus policy intact, so GNOME/KDE/XFCE and
        # i3/sway all behave.
        try:
            def _focus_if_still_idle():
                try:
                    if root.focus_displayof() is None:
                        root.focus_set()
                except Exception:
                    pass
            root.after_idle(_focus_if_still_idle)
        except Exception:
            pass

    try:
        root.bind("<Button-1>", _raise_on_click, add="+")
    except Exception:
        pass

    # A4: some WMs (notably tiling WMs) raise a window on MapWithoutFocus and
    # then never give it the keyboard.  Re-assert focus once, only when a
    # FocusIn shows we really lost it - never unconditionally, never in a
    # loop, and never with lift() (that would fight the stacking order).
    guard = {"pending": False}

    def _on_root_focus_in(_e=None):
        if guard["pending"]:
            return
        guard["pending"] = True

        def _once():
            guard["pending"] = False
            try:
                if root.focus_displayof() is None:
                    root.focus_set()
            except Exception:
                pass

        try:
            root.after_idle(_once)
        except Exception:
            guard["pending"] = False

    try:
        root.bind("<FocusIn>", _on_root_focus_in, add="+")
    except Exception:
        pass

def install_click_focus_fix(root):
    """Re-dispatch the activation click that a window manager swallows.

    The classic bug: with the app in the background, the first click only
    activates the window and never reaches the widget — so the user has to
    click the title bar first.  We detect that activation click and replay it
    onto the widget that was hit.

    Two signals are combined, because neither is reliable alone:
      • ``focus_displayof()`` — per Tk docs None when no widget in this app
        holds focus, but on some WMs it still reports a widget while the app
        is inactive.
      • a FocusIn/FocusOut flag on the *toplevel*, which those WMs do emit
        correctly when the whole app deactivates.

    On top of the replay path this installs the click-to-raise handler that
    makes the body of the window behave like the WM title bar.

    IMPORTANT (regression fix): the replay is limited to widgets whose
    activation the WM actually ate — buttons, checkbuttons and notebook tabs.
    Text-like widgets (Entry/Text/Combobox) must keep their *native* click,
    because Tk's own Button-1 handling is what places the caret and gives the
    widget keyboard focus.  Swallowing it made the input box untypable
    ("can't type or send").
    """
    active = {"is": True}

    _install_click_to_raise(root)

    def _on_focus_in(event):
        try:
            if str(event.widget) == str(root):
                active["is"] = True
        except Exception:
            pass

    def _on_focus_out(event):
        try:
            # Only a FocusOut on the toplevel itself means the app lost
            # activation; widget-to-widget moves must be ignored.
            if str(event.widget) == str(root):
                active["is"] = False
        except Exception:
            pass

    def _track_window(win):
        try:
            if str(win) != str(root):
                win.bind("<FocusIn>", _on_focus_in, add="+")
                win.bind("<FocusOut>", _on_focus_out, add="+")
        except Exception:
            pass

    install_click_focus_fix._track_window = _track_window

    # Widgets that lose their activation click to the WM and therefore need
    # the click replayed.  Text-like widgets are deliberately absent.
    _REPLAY_CLASSES = (
        "TButton", "Button", "TCheckbutton", "Checkbutton",
        "TRadiobutton", "Radiobutton", "TMenubutton", "Menubutton",
        "TNotebook",
    )

    def _on_click(event):
        if _REPLAYING["busy"]:
            return
        if active["is"]:
            try:
                if bool(root.focus_displayof()):
                    return                  # window already key: normal path
            except Exception:
                return

        # The window is not active, so this click is spent on activation.
        # Raise politely (focus_set, never focus_force) and let the click
        # continue to the widget underneath.
        try:
            root.focus_set()
        except Exception:
            pass
        try:
            target = _dispatchable(event.widget, event.x, event.y)
            if target is not None and target.winfo_class() in _REPLAY_CLASSES:
                _REPLAYING["busy"] = True
                try:
                    _replay_click(target, event)
                finally:
                    # Always clear, even on exception: a stuck flag disables
                    # the handler for every later click and locks the UI.
                    try:
                        root.after(0, lambda: _REPLAYING.__setitem__(
                            "busy", False))
                    except Exception:
                        _REPLAYING["busy"] = False
        except Exception:
            _REPLAYING["busy"] = False

    for seq in ("<Button-1>", "<Button-2>", "<Button-3>"):
        try:
            root.bind_all(seq, _on_click, add="+")
        except Exception:
            pass

    # Patch Toplevel so any dialog created later is tracked automatically.
    # Subclassing tkinter's own class (rather than redefining the name) keeps
    # existing references valid.
    try:
        if not getattr(tk.Toplevel, "_tmex_activation_patched", False):
            _orig_init = tk.Toplevel.__init__

            def _patched_init(self, *a, **kw):
                _orig_init(self, *a, **kw)
                try:
                    self.bind("<FocusIn>", _on_focus_in, add="+")
                    self.bind("<FocusOut>", _on_focus_out, add="+")
                except Exception:
                    pass

            tk.Toplevel.__init__ = _patched_init
            tk.Toplevel._tmex_activation_patched = True
    except Exception:
        pass

    # Also track dialogs that already exist at install time.
    try:
        for w in root.winfo_children():
            if isinstance(w, tk.Toplevel):
                _track_window(w)
    except Exception:
        pass

def install_frameless_focus(win, also_on=None):
    """Make an override-redirect (frameless) window behave like a real one.

    ``overrideredirect(True)`` strips the platform title bar, and with it the
    window manager's own "this click activates me" handling.  The result is
    precisely the reported symptom: the first click inside the window is
    spent re-activating it and never reaches the widget under the cursor.

    We restore the missing behaviour explicitly:
      • on <Button-1> at *capture* priority we force activation, and
      • we re-assert activation whenever the window is mapped (deiconify).
    No ``-noactivate`` / focus-stealing-prevention flags are used, and this
    runs only in response to a real click or an explicit map request — never
    as a background timer — so it cooperates with the OS instead of fighting
    it.
    """
    def _activate(_e=None):
        try:
            if not win.winfo_exists():
                return
            if win.state() == "withdrawn":
                return
        except Exception:
            pass
        try:
            win.lift()
        except Exception:
            pass
        try:
            win.focus_set()
        except Exception:
            pass
        # If the activation click was consumed by the WM, replay it onto the
        # widget actually under the pointer so the UI feels instant.
        if _e is not None:
            try:
                target = _dispatchable(_e.widget, _e.x, _e.y)
                if target is not None and target is not _e.widget:
                    _replay_click(target, _e)
            except Exception:
                pass

    for seq in ("<Button-1>", "<Button-2>", "<Button-3>"):
        try:
            win.bind(seq, _activate, add="+")
        except Exception:
            pass
    # Re-activate on map, debounced so repeated maps cannot spin.
    state = {"pending": False}

    def _on_map(_e=None):
        if state["pending"]:
            return
        state["pending"] = True

        def _run():
            state["pending"] = False
            _activate(None)

        try:
            win.after(0, _run)
        except Exception:
            state["pending"] = False

    try:
        win.bind("<Map>", _on_map, add="+")
    except Exception:
        pass
    for extra in (also_on or ()):
        try:
            extra.bind("<Button-1>", _activate, add="+")
        except Exception:
            pass
    return _activate

def _invoke(widget):
    """Invoke a button-like widget; return True on success."""
    try:
        widget.invoke()
        return True
    except Exception:
        return False

def _flash_pressed(widget):
    """Briefly show a button's pressed state, without running its command."""
    try:
        widget.state(["pressed"])
    except Exception:
        return
    def _unpress():
        try:
            widget.state(["!pressed"])
        except Exception:
            try:
                widget.state(["!active"])
            except Exception:
                pass
    try:
        widget.after(120, _unpress)
    except Exception:
        _unpress()

def _dispatchable(widget, x, y):
    """Return the interactive widget under (x, y), or None.

    A click on a Frame/Label background should do nothing beyond activating
    the window — replaying it onto the container would be harmless but
    pointless, and replaying it onto a ttk widget's internal child can
    trigger duplicate events. So we only replay onto real controls.
    """
    if widget is None:
        return None
    try:
        if not widget.winfo_exists():
            return None
    except Exception:
        return None

    # Prefer the deepest widget actually containing the pointer.
    try:
        hit = widget.winfo_containing(
            widget.winfo_rootx() + x, widget.winfo_rooty() + y)
    except Exception:
        hit = None
    if hit is not None:
        widget = hit

    # Climb out of ttk/Text internals to the nearest control.
    seen = 0
    while widget is not None and seen < 8:
        try:
            if widget.winfo_class() in _INTERACTIVE_CLASSES:
                return widget
            parent = widget.master
        except Exception:
            return None
        if parent is widget:
            return None
        widget = parent
        seen += 1
    return None

def _replay_click(widget, event):
    """Deliver a swallowed activation click to ``widget``.

    A button is only *pressed visually* - never invoked.  Invoking it runs
    its command, and a command that opens a modal box (``showinfo``,
    ``askyesno``) starts a nested event loop in the middle of the click: the
    modal's own click gets swallowed for the same reason, the replay fires
    again, the next modal opens... a self-feeding loop that leaks modal
    windows until one finally receives a real click.  That is the "I click
    Send and nothing happens" bug.  The button still shows its pressed
    state, so the user sees the click landed and can click again for the
    real action.
    """
    try:
        if getattr(widget, "_tmex_replayed", 0) > time.time():
            return                      # the same click arriving twice
    except (TypeError, AttributeError):
        pass                            # odd widget: no debounce, still safe
    cls = widget.winfo_class()
    if cls in ("TButton", "Button", "TCheckbutton", "Checkbutton",
               "TRadiobutton", "Radiobutton", "TMenubutton", "Menubutton"):
        try:
            widget._tmex_replayed = time.time() + 0.25
        except Exception:
            pass
        _flash_pressed(widget)
        return
    elif cls == "TNotebook":
        # Clicking a tab strip: let ttk handle hit-testing, then select.
        try:
            idx = widget.index("@%d,%d" % (event.x, event.y))
        except Exception:
            idx = None
        if idx is not None:
            try:
                widget.select(idx)
                return
            except Exception:
                pass
    elif cls in ("TEntry", "Entry", "TCombobox", "Text", "Spinbox",
                 "TSpinbox"):
        try:
            widget.focus_set()
            if cls not in ("TCombobox",):
                widget.icursor("end")
                widget.xview_moveto(1.0)
            if "Text" in cls:
                # Put the caret where the user clicked, like a real click.
                widget.mark_set("insert", "@%d,%d" % (event.x, event.y))
        except Exception:
            pass
        return

    # Fallback: synthesise the press/release the WM ate.
    try:
        widget.event_generate("<ButtonPress-1>", x=event.x, y=event.y,
                              when="tail")
        widget.event_generate("<ButtonRelease-1>", x=event.x, y=event.y,
                              when="tail")
    except Exception:
        pass

_WS_CACHE = {}

_REPLAYING = {"busy": False}

_INTERACTIVE_CLASSES = (
    "TButton", "Button", "TCheckbutton", "Checkbutton",
    "TRadiobutton", "Radiobutton", "TMenubutton", "Menubutton",
    "TNotebook", "TEntry", "Entry", "TCombobox", "Text", "TScale",
    "Spinbox", "TSpinbox", "Listbox", "Treeview",
)

def mk_text(parent, height=3, **kw):
    kw.setdefault("width", 1)      # allow the widget to shrink with the pane
    return tk.Text(parent, height=height, wrap=tk.WORD,
                   bg=THEME["panel_alt"], fg=THEME["text"],
                   insertbackground=THEME["text"],
                   selectbackground=THEME["accent"],
                   selectforeground="#0b1220", relief="flat",
                   highlightthickness=1, highlightbackground=THEME["border"],
                   highlightcolor=THEME["accent"], padx=8, pady=6,
                   font=UI_FONT, **kw)

def mk_scrolled_text(parent, **kw):
    frame = tk.Frame(parent, bg=THEME["bg"])
    kw.setdefault("width", 1)      # allow the widget to shrink with the pane
    # Default fg is the AGENT colour, never THEME["text"] (white).  Any text
    # that reaches the transcript without an explicit tag then still renders
    # in a distinguishable colour instead of falling back to uniform white.
    txt = tk.Text(frame, wrap=tk.WORD, bg=THEME["panel"],
                  fg=THEME.get("agent", "#79c8ff"),
                  insertbackground=THEME["text"],
                  selectbackground=THEME["accent"],
                  selectforeground="#0b1220", relief="flat",
                  highlightthickness=1, highlightbackground=THEME["border"],
                  highlightcolor=THEME["accent"], padx=10, pady=8,
                  font=UI_FONT, **kw)
    sb = tk.Scrollbar(frame, command=txt.yview, bg=THEME["panel_alt"],
                      troughcolor=THEME["panel"], relief="flat", width=10)
    txt.configure(yscrollcommand=sb.set)
    txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    sb.pack(side=tk.RIGHT, fill=tk.Y)
    return frame, txt

class ScrollableFrame(ttk.Frame):
    def __init__(self, parent, bg=None, **kw):
        super().__init__(parent, **kw)
        bg = bg or THEME["bg"]
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0)
        vsb = tk.Scrollbar(self, orient=tk.VERTICAL,
                           command=self.canvas.yview, bg=THEME["panel_alt"],
                           troughcolor=bg, relief="flat", width=10)
        self.canvas.configure(yscrollcommand=vsb.set)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.inner = ttk.Frame(self.canvas)
        self._win = self.canvas.create_window((0, 0), window=self.inner,
                                              anchor="nw", tags="inner")
        self.inner.bind("<Configure>",
                        lambda e: self.canvas.configure(
                            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>",
                         lambda e: self.canvas.itemconfigure("inner",
                                                            width=e.width))
        self._bind_wheel_tree(self)

    def _bind_wheel_tree(self, widget):
        bound = self.__dict__.setdefault("_wheel_bound", set())
        key = str(widget)
        if key not in bound:
            bound.add(key)
            widget.bind("<MouseWheel>", self._wheel, add="+")
            widget.bind("<Button-4>", self._wheel, add="+")
            widget.bind("<Button-5>", self._wheel, add="+")
            # Re-attach when new children appear (dynamic dialogs).
            widget.bind("<Map>",
                        lambda e, w=widget: self._bind_wheel_tree(w),
                        add="+")
        for child in widget.winfo_children():
            self._bind_wheel_tree(child)

    def _wheel(self, e):
        """Scroll one unit per event.

        macOS/Aqua reports tiny deltas (±1) while Windows reports ±120, so the
        old `delta / 120` maths rounded to zero and scrolling did nothing at
        all on a Mac. Normalising to a sign gives smooth, uniform stepping.
        """
        num = getattr(e, "num", None)
        if num == 4:
            steps = -1
        elif num == 5:
            steps = 1
        else:
            d = getattr(e, "delta", 0) or 0
            if d == 0:
                return "break"
            steps = -1 if d > 0 else 1
        try:
            self.canvas.yview_scroll(steps, "units")
        except Exception:
            pass
        return "break"

# ---------------------------------------------------------------------------
# Providers window
# ---------------------------------------------------------------------------
class ProvidersWindow:
    def __init__(self, parent, manager):
        self.manager = manager
        self.win = tk.Toplevel(parent)
        self.win.title("Providers, Keys & Behavior")
        self.win.geometry("900x820")
        self.win.configure(bg=THEME["bg"])
        self.provider_vars = {}
        self.test_labels = {}
        self.test_models = {}
        self._build()
        wire_modal_close(self.win)
        present_modal(self.win, parent)
        self.win.wait_window()

    def _build(self):
        head = ttk.Frame(self.win)
        head.pack(side=tk.TOP, fill=tk.X, padx=16, pady=(14, 6))
        ttk.Label(head, text="Providers, Keys & Behavior",
                  style="Header.TLabel").pack(anchor=tk.W)
        ttk.Label(head, text="Keys stored locally (chmod 600). Auto mode reads env vars.",
                  style="Sub.TLabel").pack(anchor=tk.W)

        card = ttk.Frame(self.win, style="Card.TFrame")
        card.pack(side=tk.TOP, fill=tk.X, padx=16, pady=8)

        self.auto_var = tk.BooleanVar(
            value=self.manager.settings.get("auto_env", True))
        self.memory_var = tk.BooleanVar(
            value=self.manager.settings.get("memory_enabled", True))
        self.supervisor_var = tk.BooleanVar(
            value=self.manager.settings.get("supervisor_enabled", True))
        self.auto_confirm_var = tk.BooleanVar(
            value=self.manager.settings.get("auto_confirm", False))
        self.auto_alt_var = tk.BooleanVar(
            value=self.manager.settings.get("auto_alt", False))
        self.dry_run_var = tk.BooleanVar(
            value=self.manager.settings.get("dry_run", False))
        self.strict_var = tk.BooleanVar(
            value=self.manager.settings.get("strict_mode", True))
        self.sandbox_var = tk.BooleanVar(
            value=self.manager.settings.get("sandbox_shell", False))
        self.server_var = tk.BooleanVar(
            value=self.manager.settings.get("server_enabled", False))
        self.scheduler_var = tk.BooleanVar(
            value=self.manager.settings.get("scheduler_enabled", True))

        for txt, var in [
            ("Auto-detect keys from environment variables", self.auto_var),
            ("Enable per-agent conversation memory", self.memory_var),
            ("Enable supervisor (verify mutating actions before task_complete)",
             self.supervisor_var),
            ("Auto-approve confirmations (not recommended)", self.auto_confirm_var),
            ("Auto-approve alternative approaches on failure", self.auto_alt_var),
            ("Dry-run mode (plan only, never execute)", self.dry_run_var),
            ("Strict mode (no Skip on step failure)", self.strict_var),
            ("Sandbox shell steps with bwrap if available", self.sandbox_var),
            ("Enable local realtime server (127.0.0.1:8765)", self.server_var),
            ("Enable scheduler (background scheduled tasks)", self.scheduler_var),
        ]:
            ttk.Checkbutton(card, text=txt, variable=var).pack(
                anchor=tk.W, padx=12, pady=3)

        num_row = ttk.Frame(card, style="Card.TFrame")
        num_row.pack(fill=tk.X, padx=12, pady=(4, 10))

        ttk.Label(num_row, text="Max retries per step:",
                  style="CardDim.TLabel").pack(side=tk.LEFT)
        self.retries_var = tk.IntVar(
            value=int(self.manager.settings.get("max_retries", 2)))
        ttk.Spinbox(num_row, from_=0, to=10, textvariable=self.retries_var,
                    width=5).pack(side=tk.LEFT, padx=(4, 16))

        ttk.Label(num_row, text="Max agentic rounds:",
                  style="CardDim.TLabel").pack(side=tk.LEFT)
        self.rounds_var = tk.IntVar(
            value=int(self.manager.settings.get("max_rounds", 40)))
        ttk.Spinbox(num_row, from_=5, to=500, textvariable=self.rounds_var,
                    width=6).pack(side=tk.LEFT, padx=(4, 16))

        ttk.Label(num_row, text="Long-term rounds:",
                  style="CardDim.TLabel").pack(side=tk.LEFT)
        self.lt_rounds_var = tk.IntVar(
            value=int(self.manager.settings.get("long_term_max_rounds", 200)))
        ttk.Spinbox(num_row, from_=20, to=2000, textvariable=self.lt_rounds_var,
                    width=6).pack(side=tk.LEFT, padx=(4, 0))

        num_row2 = ttk.Frame(card, style="Card.TFrame")
        num_row2.pack(fill=tk.X, padx=12, pady=(0, 10))
        ttk.Label(num_row2, text="Long-term watchdog (sec):",
                  style="CardDim.TLabel").pack(side=tk.LEFT)
        self.lt_wd_var = tk.IntVar(
            value=int(self.manager.settings.get("long_term_watchdog_seconds", 3600)))
        ttk.Spinbox(num_row2, from_=60, to=86400, textvariable=self.lt_wd_var,
                    width=8).pack(side=tk.LEFT, padx=(4, 16))
        ttk.Label(num_row2, text="(default 3600 = 1 hour)",
                  style="CardDim.TLabel").pack(side=tk.LEFT)

        foot = ttk.Frame(self.win)
        foot.pack(side=tk.BOTTOM, fill=tk.X, padx=16, pady=12)
        ttk.Button(foot, text="Save & Close", style="Accent.TButton",
                   command=self._save).pack(side=tk.RIGHT)
        ttk.Button(foot, text="Cancel",
                   command=self.win.destroy).pack(side=tk.RIGHT, padx=8)
        ttk.Button(foot, text="Test All",
                   command=self._test_all).pack(side=tk.LEFT)

        scroll = ScrollableFrame(self.win, bg=THEME["bg"])
        scroll.pack(side=tk.TOP, fill=tk.BOTH, expand=True,
                    padx=16, pady=(0, 8))
        for provider, meta in PROVIDER_META.items():
            self._provider_card(scroll.inner, provider, meta)

    def _provider_card(self, parent, provider, meta):
        card = ttk.Frame(parent, style="Card.TFrame")
        card.pack(fill=tk.X, pady=6)
        top = ttk.Frame(card, style="Card.TFrame")
        top.pack(fill=tk.X, padx=12, pady=(10, 4))
        ttk.Label(top, text=meta["label"], style="Card.TLabel",
                  font=UI_FONT_LARGE).pack(side=tk.LEFT)
        vision_note = " · vision" if meta.get("vision_models") else ""
        if vision_note:
            ttk.Label(top, text=vision_note, style="CardDim.TLabel",
                      foreground=THEME["success"]).pack(side=tk.LEFT,
                                                        padx=(4, 0))
        ttk.Button(top, text="Get key ↗", style="Ghost.TButton",
                   command=lambda u=meta["key_url"]: webbrowser.open(u)
                   ).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(top, text="Test key", style="Ghost.TButton",
                   command=lambda p=provider: self._test_provider(p)
                   ).pack(side=tk.RIGHT, padx=(6, 0))
        lbl = ttk.Label(top, text="", style="CardDim.TLabel")
        lbl.pack(side=tk.RIGHT, padx=(0, 8))
        self.test_labels[provider] = lbl

        row = ttk.Frame(card, style="Card.TFrame")
        row.pack(fill=tk.X, padx=12, pady=(2, 4))
        ttk.Label(row, text="API key:", style="CardDim.TLabel",
                  width=10).pack(side=tk.LEFT)
        key_var = tk.StringVar(
            value=self.manager.settings.get("keys", {}).get(provider, ""))
        entry = ttk.Entry(row, textvariable=key_var, show="•")
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        ttk.Button(row, text="👁", style="Ghost.TButton", width=3,
                   command=lambda e=entry: e.configure(
                       show="" if e.cget("show") else "•")).pack(side=tk.LEFT)
        self.provider_vars[provider] = key_var

        env_row = ttk.Frame(card, style="Card.TFrame")
        env_row.pack(fill=tk.X, padx=12, pady=(0, 4))
        ttk.Label(env_row, text=f"or export {meta['key_env']}",
                  style="CardDim.TLabel", font=MONO_FONT).pack(side=tk.LEFT)

        mrow = ttk.Frame(card, style="Card.TFrame")
        mrow.pack(fill=tk.X, padx=12, pady=(0, 10))
        ttk.Label(mrow, text="Test model:", style="CardDim.TLabel",
                  width=10).pack(side=tk.LEFT)
        mv = tk.StringVar(value=meta["default_model"])
        ttk.Combobox(mrow, textvariable=mv, values=meta["models"], width=40
                     ).pack(side=tk.LEFT)
        self.test_models[provider] = mv

    def _test_provider(self, provider):
        lbl = self.test_labels[provider]
        lbl.config(text="testing…", foreground=THEME["warning"])
        key = self.provider_vars[provider].get().strip()
        model = self.test_models[provider].get().strip() or \
            PROVIDER_META[provider]["default_model"]
        if not key and self.manager.settings.get("auto_env", True):
            key = os.getenv(PROVIDER_META[provider]["key_env"], "")

        def worker():
            ok, msg = _test_key(provider, key, model)

            def update():
                if not lbl.winfo_exists():
                    return
                if ok:
                    lbl.config(text="✓ working", foreground=THEME["success"])
                else:
                    short = msg if len(msg) < 60 else msg[:60] + "…"
                    lbl.config(text=short, foreground=THEME["danger"])
            try:
                self.win.after(0, update)
            except Exception:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def _test_all(self):
        for p in PROVIDER_META:
            self._test_provider(p)

    def _save(self):
        s = self.manager.settings
        s["auto_env"] = self.auto_var.get()
        s["memory_enabled"] = self.memory_var.get()
        s["supervisor_enabled"] = self.supervisor_var.get()
        s["auto_confirm"] = self.auto_confirm_var.get()
        s["auto_alt"] = self.auto_alt_var.get()
        s["dry_run"] = self.dry_run_var.get()
        s["strict_mode"] = self.strict_var.get()
        s["sandbox_shell"] = self.sandbox_var.get()
        s["server_enabled"] = self.server_var.get()
        s["scheduler_enabled"] = self.scheduler_var.get()
        try:
            s["max_retries"] = max(0, int(self.retries_var.get()))
        except Exception:
            pass
        try:
            s["max_rounds"] = max(5, int(self.rounds_var.get()))
        except Exception:
            pass
        try:
            s["long_term_max_rounds"] = max(20, int(self.lt_rounds_var.get()))
        except Exception:
            pass
        try:
            s["long_term_watchdog_seconds"] = max(60, int(self.lt_wd_var.get()))
        except Exception:
            pass
        s["keys"] = {p: v.get().strip()
                     for p, v in self.provider_vars.items() if v.get().strip()}
        self.manager.save_settings()
        self.win.destroy()

def _test_key(provider, key, model):
    if not key:
        return False, "API key is empty."
    if not REQUESTS_AVAILABLE:
        return False, "'requests' library required."
    adapter = PROVIDER_META[provider]["adapter"]
    try:
        if adapter == "openai":
            res = call_llm_tools(provider, key, model, "Reply: OK",
                                 [{"role": "user", "content": "ping"}], [])
        elif adapter == "anthropic":
            res = call_llm_tools(provider, key, model, "Reply: OK",
                                 [{"role": "user", "content": "ping"}], [])
        else:
            res = call_llm_tools(provider, key, model, "Reply: OK",
                                 [{"role": "user", "parts": [{"text": "ping"}]}],
                                 [])
        text = res.get("text", "")
        return True, f"✓ works: \"{text[:60]}\""
    except Exception as e:
        return False, str(e)[:200]

# ---------------------------------------------------------------------------
# Plugins window
# ---------------------------------------------------------------------------
class PluginsWindow:
    def __init__(self, parent, manager):
        self.manager = manager
        self.win = tk.Toplevel(parent)
        self.win.title("Plugins & MCP")
        self.win.geometry("820x620")
        self.win.configure(bg=THEME["bg"])
        present_modal(self.win, parent, grab=False)

        nb = ttk.Notebook(self.win)
        nb.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        pf = ttk.Frame(nb, style="Card.TFrame")
        nb.add(pf, text="Plugins")
        ttk.Label(pf, text=f"Plugin directory: {PLUGIN_DIR}",
                  style="CardDim.TLabel").pack(anchor=tk.W, padx=10, pady=8)
        self.pl_list = tk.Listbox(pf, bg=THEME["panel"], fg=THEME["text"],
                                  relief="flat", highlightthickness=0,
                                  font=MONO_FONT)
        self.pl_list.pack(fill=tk.BOTH, expand=True, padx=10, pady=4)
        for n in self.manager.plugin_mgr.by_name:
            self.pl_list.insert(tk.END, n)

        row = ttk.Frame(pf, style="Card.TFrame")
        row.pack(fill=tk.X, padx=10, pady=8)
        ttk.Button(row, text="Reload plugins", style="Accent.TButton",
                   command=self._reload_plugins).pack(side=tk.LEFT)
        ttk.Button(row, text="Open plugin folder",
                   command=self._open_plugin_folder
                   ).pack(side=tk.LEFT, padx=6)
        ttk.Button(row, text="Import plugin…",
                   command=self._import_plugin
                   ).pack(side=tk.LEFT)

        self.pl_status = ttk.Label(pf, text="", style="CardDim.TLabel",
                                   wraplength=760, justify=tk.LEFT)
        self.pl_status.pack(anchor=tk.W, padx=10, pady=(0, 8))

        mf = ttk.Frame(nb, style="Card.TFrame")
        nb.add(mf, text="MCP")
        ttk.Label(mf, text=f"MCP config: {MCP_CONFIG}",
                  style="CardDim.TLabel").pack(anchor=tk.W, padx=10, pady=8)
        self.mcp_list = tk.Listbox(mf, bg=THEME["panel"], fg=THEME["text"],
                                   relief="flat", highlightthickness=0,
                                   font=MONO_FONT)
        self.mcp_list.pack(fill=tk.BOTH, expand=True, padx=10, pady=4)
        self._refresh_mcp()

        row2 = ttk.Frame(mf, style="Card.TFrame")
        row2.pack(fill=tk.X, padx=10, pady=8)
        ttk.Button(row2, text="Reload MCP", style="Accent.TButton",
                   command=self._reload_mcp).pack(side=tk.LEFT)
        ttk.Button(row2, text="Edit config",
                   command=lambda: Launcher.open_path(MCP_CONFIG)
                   ).pack(side=tk.LEFT, padx=6)

    def _refresh_mcp(self):
        self.mcp_list.delete(0, tk.END)
        for name, client in self.manager.mcp_mgr.clients.items():
            self.mcp_list.insert(tk.END, f"● {name}")
            for t in client._tools:
                self.mcp_list.insert(tk.END, f"   ├─ {t.get('name', '')}")

    def _set_status(self, text, error=False):
        try:
            self.pl_status.configure(
                text=text,
                foreground=THEME.get("danger" if error else "ok",
                                     THEME["text"]))
        except Exception:
            pass

    def _reload_plugins(self):
        """Rescan PLUGIN_DIR and rebuild the list, reporting what happened."""
        try:
            mgr = PluginManager()
        except Exception as e:
            self._set_status(f"Reload failed: {type(e).__name__}: {e}", True)
            return
        self.manager.plugin_mgr = mgr
        self.pl_list.delete(0, tk.END)
        for n in sorted(mgr.by_name):
            self.pl_list.insert(tk.END, n)

        found = len(mgr.by_name)
        errs = getattr(mgr, "errors", []) or []
        if found:
            msg = f"Loaded {found} tool(s): " + ", ".join(sorted(mgr.by_name))
            if errs:
                msg += "\nSkipped: " + "; ".join(errs)
            self._set_status(msg, bool(errs))
        else:
            detail = ("; ".join(errs) if errs
                      else "no .py files found")
            self._set_status(
                f"No plugins loaded from {PLUGIN_DIR} - {detail}", True)

    def _open_plugin_folder(self):
        os.makedirs(PLUGIN_DIR, exist_ok=True)
        ok, msg = Launcher.open_path(PLUGIN_DIR)
        if not ok:
            self._set_status(f"Could not open folder: {msg}", True)

    def _import_plugin(self):
        """Copy a .py plugin from anywhere into PLUGIN_DIR and reload."""
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="Import a TMEX plugin",
            filetypes=[("Python plugin", "*.py"), ("All files", "*.*")])
        if not path:
            return
        try:
            os.makedirs(PLUGIN_DIR, exist_ok=True)
            dest = os.path.join(PLUGIN_DIR, os.path.basename(path))
            if os.path.abspath(path) != os.path.abspath(dest):
                if os.path.exists(dest):
                    from tkinter import messagebox
                    if not messagebox.askyesno(
                            "Overwrite plugin?",
                            f"{os.path.basename(path)} already exists.\n"
                            "Replace it?"):
                        return
                shutil.copy2(path, dest)
        except Exception as e:
            self._set_status(f"Import failed: {e}", True)
            return
        self._reload_plugins()
        self._set_status(
            f"Imported {os.path.basename(path)} into {PLUGIN_DIR}\n"
            + self.pl_status.cget("text"))

    def _reload_mcp(self):
        """Restart MCP servers from config and refresh the list."""
        try:
            self.manager.mcp_mgr.close()
            self.manager.mcp_mgr = MCPManager()
            self._refresh_mcp()
        except Exception as e:
            self.mcp_list.delete(0, tk.END)
            self.mcp_list.insert(tk.END, f"✗ reload failed: {e}")
            return
        n = len(self.manager.mcp_mgr.clients)
        if n == 0:
            self.mcp_list.insert(
                tk.END, f"(no servers - create {MCP_CONFIG})")

# ---------------------------------------------------------------------------
# Agent dialog
# ---------------------------------------------------------------------------
class AgentDialog:
    def __init__(self, parent, manager, title, name="", info=None):
        self.manager = manager
        self.result = None
        self.info = info or {}
        self.win = tk.Toplevel(parent)
        self.win.title(title)
        self.win.geometry("680x800")
        self.win.configure(bg=THEME["bg"])

        head = ttk.Frame(self.win)
        head.pack(side=tk.TOP, fill=tk.X, padx=16, pady=(14, 4))
        ttk.Label(head, text=title, style="Header.TLabel").pack(anchor=tk.W)

        foot = ttk.Frame(self.win)
        foot.pack(side=tk.BOTTOM, fill=tk.X, padx=16, pady=12)
        ttk.Button(foot, text="Cancel",
                   command=self.win.destroy).pack(side=tk.RIGHT, padx=8)
        ttk.Button(foot, text="✓ Save" if name else "✓ Add Agent",
                   style="Accent.TButton",
                   command=self._confirm).pack(side=tk.RIGHT)

        scroll = ScrollableFrame(self.win, bg=THEME["bg"])
        scroll.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=8, pady=8)
        body = ttk.Frame(scroll.inner, style="Card.TFrame")
        body.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        pad = {"padx": 10, "pady": 6}

        ttk.Label(body, text="Name", style="CardDim.TLabel"
                  ).grid(row=0, column=0, sticky=tk.W, **pad)
        self.name_var = tk.StringVar(value=name)
        ttk.Entry(body, textvariable=self.name_var
                  ).grid(row=0, column=1, sticky="ew", **pad)

        ttk.Label(body, text="Type", style="CardDim.TLabel"
                  ).grid(row=1, column=0, sticky=tk.W, **pad)
        self.type_var = tk.StringVar(value=self.info.get("type", "shell"))
        ttk.Combobox(body, textvariable=self.type_var,
                     values=["shell", "desktop", "python", "llm",
                             "agentic", "launcher"], state="readonly"
                     ).grid(row=1, column=1, sticky="ew", **pad)

        ttk.Label(body, text="Description", style="CardDim.TLabel"
                  ).grid(row=2, column=0, sticky=tk.W, **pad)
        self.desc_var = tk.StringVar(value=self.info.get("description", ""))
        ttk.Entry(body, textvariable=self.desc_var
                  ).grid(row=2, column=1, sticky="ew", **pad)

        llm = ttk.LabelFrame(body, text="LLM settings", padding=8)
        llm.grid(row=3, column=0, columnspan=2, sticky="ew", padx=10, pady=10)
        llm.columnconfigure(1, weight=1)
        ttk.Label(llm, text="Provider", style="CardDim.TLabel"
                  ).grid(row=0, column=0, sticky=tk.W, pady=3)
        self.provider_var = tk.StringVar(
            value=self.info.get("provider", "openai"))
        prov_cb = ttk.Combobox(llm, textvariable=self.provider_var,
                               values=list(PROVIDER_META.keys()),
                               state="readonly")
        prov_cb.grid(row=0, column=1, sticky="ew", pady=3)
        prov_cb.bind("<<ComboboxSelected>>", self._on_provider_change)
        ttk.Label(llm, text="Model", style="CardDim.TLabel"
                  ).grid(row=1, column=0, sticky=tk.W, pady=3)
        self.model_var = tk.StringVar(value=self.info.get("model", ""))
        self.model_cb = ttk.Combobox(
            llm, textvariable=self.model_var,
            values=PROVIDER_META.get(self.provider_var.get(), {}).get("models", []))
        self.model_cb.grid(row=1, column=1, sticky="ew", pady=3)

        ttk.Label(llm, text="Max rounds (blank = global)",
                  style="CardDim.TLabel").grid(row=2, column=0,
                                                sticky=tk.W, pady=3)
        self.max_rounds_var = tk.StringVar(
            value=(str(self.info.get("max_rounds", ""))
                   if self.info.get("max_rounds") else ""))
        ttk.Entry(llm, textvariable=self.max_rounds_var
                  ).grid(row=2, column=1, sticky="ew", pady=3)

        ttk.Label(llm, text="System prompt", style="CardDim.TLabel"
                  ).grid(row=3, column=0, sticky=tk.NW, pady=3)
        self.sys_text = mk_text(llm, height=4)
        self.sys_text.grid(row=3, column=1, sticky="ew", pady=3)
        self.sys_text.insert("1.0",
                             self.info.get("system_prompt",
                                           "You are a helpful assistant."))

        cf = ttk.LabelFrame(body, text="Command / code", padding=8)
        cf.grid(row=4, column=0, columnspan=2, sticky="nsew",
                padx=10, pady=10)
        body.rowconfigure(4, weight=1)
        cf.columnconfigure(0, weight=1)
        cf.rowconfigure(1, weight=1)
        ttk.Label(cf, text="Placeholders: {name}, {input}. "
                           "List form (JSON array) avoids shell. Python: set result.",
                  style="CardDim.TLabel").grid(row=0, column=0,
                                               sticky=tk.W, pady=(0, 4))
        self.cmd_text = mk_text(cf, height=8)
        self.cmd_text.grid(row=1, column=0, sticky="nsew")
        cmd = self.info.get("command", "")
        if isinstance(cmd, list):
            cmd = json.dumps(cmd)
        self.cmd_text.insert("1.0", cmd)

        wire_modal_close(self.win)
        present_modal(self.win, parent)
        self.win.wait_window()

    def _on_provider_change(self, *_):
        p = self.provider_var.get()
        meta = PROVIDER_META.get(p, {})
        self.model_cb.configure(values=meta.get("models", []))
        if not self.model_var.get() or \
                self.model_var.get() not in meta.get("models", []):
            self.model_var.set(meta.get("default_model", ""))

    def _collect(self):
        name = self.name_var.get().strip()
        if not name:
            messagebox.showerror("Missing name", "Agent name cannot be empty.",
                                 parent=self.win)
            return None
        raw_cmd = self.cmd_text.get("1.0", tk.END).strip()
        try:
            parsed = json.loads(raw_cmd)
            if isinstance(parsed, list):
                raw_cmd = parsed
        except Exception:
            pass
        data = {"type": self.type_var.get(),
                "description": self.desc_var.get().strip(),
                "command": raw_cmd}
        if data["type"] in ("llm", "agentic"):
            data["provider"] = self.provider_var.get()
            data["model"] = self.model_var.get().strip()
            data["system_prompt"] = self.sys_text.get("1.0", tk.END).strip()
            mr = self.max_rounds_var.get().strip()
            if mr:
                try:
                    data["max_rounds"] = int(mr)
                except Exception:
                    pass
        return name, data

    def _confirm(self):
        r = self._collect()
        if not r:
            return
        name, data = r
        if not messagebox.askyesno(
                "Confirm",
                f"{'Update' if self.info else 'Create'} agent '{name}'?",
                parent=self.win):
            return
        self.result = (name, data)
        self.win.destroy()

# ---------------------------------------------------------------------------
# History window
# ---------------------------------------------------------------------------
class HistoryWindow:
    def __init__(self, parent, manager):
        self.manager = manager
        self.win = tk.Toplevel(parent)
        self.win.title("History & Templates")
        self.win.geometry("820x600")
        self.win.configure(bg=THEME["bg"])
        present_modal(self.win, parent, grab=False)

        nb = ttk.Notebook(self.win)
        nb.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        hist = ttk.Frame(nb, style="Card.TFrame")
        nb.add(hist, text="History")
        wrap = tk.Frame(hist, bg=THEME["panel"])
        wrap.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        cols = ("when", "agent", "ok", "command")
        tree = ttk.Treeview(wrap, columns=cols, show="headings")
        for c, t, w in [("when", "When", 140), ("agent", "Agent", 140),
                        ("ok", "OK", 40), ("command", "Command", 420)]:
            tree.heading(c, text=t)
            tree.column(c, width=w, stretch=(c == "command"))
        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb = tk.Scrollbar(wrap, command=tree.yview, bg=THEME["panel_alt"],
                          troughcolor=THEME["panel"], relief="flat", width=10)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        tree.configure(yscrollcommand=sb.set)
        tree.tag_configure("ok", foreground=THEME["success"])
        tree.tag_configure("fail", foreground=THEME["danger"])
        for h in self.manager.history.get_recent(300):
            tree.insert("", tk.END,
                        values=(h.get("ts", ""), h.get("agent", ""),
                                "✓" if h.get("success") else "✕",
                                h.get("command", "")[:200]),
                        tags=("ok" if h.get("success") else "fail",))

        tmpl = ttk.Frame(nb, style="Card.TFrame")
        nb.add(tmpl, text="Templates")
        wrap2 = tk.Frame(tmpl, bg=THEME["panel"])
        wrap2.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        self.tmpl_list = tk.Listbox(wrap2, bg=THEME["panel"], fg=THEME["text"],
                                    selectbackground=THEME["accent"],
                                    selectforeground="#0b1220",
                                    relief="flat", highlightthickness=0,
                                    font=UI_FONT)
        self.tmpl_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb2 = tk.Scrollbar(wrap2, command=self.tmpl_list.yview,
                           bg=THEME["panel_alt"], troughcolor=THEME["panel"],
                           relief="flat", width=10)
        sb2.pack(side=tk.RIGHT, fill=tk.Y)
        self.tmpl_list.configure(yscrollcommand=sb2.set)

        self._tstore = TemplateStore()
        for t in self._tstore.templates:
            self.tmpl_list.insert(tk.END, t["name"])
        self._parent = parent

        row = ttk.Frame(tmpl, style="Card.TFrame")
        row.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(row, text="Use Selected", style="Accent.TButton",
                   command=self._use).pack(side=tk.LEFT)
        ttk.Button(row, text="Delete", style="Danger.TButton",
                   command=self._delete).pack(side=tk.LEFT, padx=6)

    def _use(self):
        sel = self.tmpl_list.curselection()
        if not sel:
            return
        text = self._tstore.templates[sel[0]]["text"]
        try:
            app = self._parent
            app.input_text.delete("1.0", tk.END)
            app.input_text.insert("1.0", text)
        except Exception:
            pass
        self.win.destroy()

    def _delete(self):
        sel = self.tmpl_list.curselection()
        if not sel:
            return
        self._tstore.remove(sel[0])
        self.tmpl_list.delete(sel[0])

# ---------------------------------------------------------------------------
# Schedule dialog + window
# ---------------------------------------------------------------------------
class ScheduleDialog:
    def __init__(self, parent, manager, store, edit_sid=None):
        self.store = store
        self.edit_sid = edit_sid
        existing = store.get(edit_sid) if edit_sid else None

        self.win = tk.Toplevel(parent)
        self.win.title("Edit Schedule" if existing else "New Schedule")
        self.win.geometry("520x560")
        self.win.configure(bg=THEME["bg"])

        foot = ttk.Frame(self.win)
        foot.pack(side=tk.BOTTOM, fill=tk.X, padx=16, pady=12)
        ttk.Button(foot, text="Save", style="Accent.TButton",
                   command=self._save).pack(side=tk.RIGHT)
        ttk.Button(foot, text="Cancel",
                   command=self.win.destroy).pack(side=tk.RIGHT, padx=8)

        body = ttk.Frame(self.win, style="Card.TFrame")
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True,
                  padx=16, pady=(14, 8))

        ttk.Label(body, text="Agent", style="CardDim.TLabel"
                  ).pack(anchor=tk.W, padx=12, pady=(10, 2))
        names = manager.get_agent_names()
        self.agent_var = tk.StringVar(
            value=(existing or {}).get("agent", "")
            or (names[0] if names else ""))
        ttk.Combobox(body, textvariable=self.agent_var, values=names,
                     state="readonly").pack(fill=tk.X, padx=12, pady=(0, 8))

        ttk.Label(body, text="Input", style="CardDim.TLabel"
                  ).pack(anchor=tk.W, padx=12, pady=(4, 2))
        self.input_text = mk_text(body, height=4)
        self.input_text.pack(fill=tk.X, padx=12, pady=(0, 8))
        if existing:
            self.input_text.insert("1.0", existing.get("input", ""))

        ttk.Label(body, text="Run at (YYYY-MM-DD HH:MM)",
                  style="CardDim.TLabel").pack(anchor=tk.W, padx=12,
                                               pady=(4, 2))
        self.when_var = tk.StringVar()
        if existing:
            self.when_var.set(
                existing.get("run_at", "").replace("T", " ")[:16])
        else:
            default = datetime.now() + timedelta(minutes=5)
            self.when_var.set(default.strftime("%Y-%m-%d %H:%M"))
        when_row = ttk.Frame(body, style="Card.TFrame")
        when_row.pack(fill=tk.X, padx=12, pady=(0, 6))
        ttk.Entry(when_row, textvariable=self.when_var
                  ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        quick = ttk.Frame(body, style="Card.TFrame")
        quick.pack(fill=tk.X, padx=12, pady=(0, 8))
        for label, minutes in [("+5m", 5), ("+30m", 30), ("+1h", 60),
                                ("+6h", 360), ("+1d", 1440)]:
            ttk.Button(quick, text=label, style="Ghost.TButton",
                       command=lambda m=minutes: self._bump(m)
                       ).pack(side=tk.LEFT, padx=2)

        ttk.Label(body, text="Repeat", style="CardDim.TLabel"
                  ).pack(anchor=tk.W, padx=12, pady=(4, 2))
        self.repeat_var = tk.StringVar(
            value=(existing or {}).get("repeat", "none"))
        ttk.Combobox(body, textvariable=self.repeat_var,
                     values=["none", "hourly", "daily", "weekly"],
                     state="readonly").pack(fill=tk.X, padx=12, pady=(0, 8))

        self.long_term_var = tk.BooleanVar(
            value=bool((existing or {}).get("long_term", False)))
        ttk.Checkbutton(body,
                        text="Long-term task (extended rounds + watchdog)",
                        variable=self.long_term_var).pack(
            anchor=tk.W, padx=12, pady=(4, 8))

        wire_modal_close(self.win)
        present_modal(self.win, parent)
        self.win.wait_window()

    def _bump(self, minutes):
        try:
            cur = datetime.strptime(self.when_var.get().strip(),
                                     "%Y-%m-%d %H:%M")
        except Exception:
            cur = datetime.now()
        new = cur + timedelta(minutes=minutes)
        self.when_var.set(new.strftime("%Y-%m-%d %H:%M"))

    def _save(self):
        try:
            run_at = datetime.strptime(self.when_var.get().strip(),
                                        "%Y-%m-%d %H:%M")
        except Exception:
            messagebox.showerror("Invalid time",
                                  "Use format YYYY-MM-DD HH:MM",
                                  parent=self.win)
            return
        agent = self.agent_var.get()
        input_ = self.input_text.get("1.0", tk.END).strip()
        if not agent or not input_:
            messagebox.showerror("Missing",
                                  "Agent and input are required.",
                                  parent=self.win)
            return
        if self.edit_sid:
            # Re-arm on edit: due() ignores finished tasks, so a schedule that
            # already ran (or failed) would otherwise never fire again after
            # the user edited its time or repeat.
            self.store.update(self.edit_sid,
                              agent=agent,
                              input=input_,
                              run_at=run_at.isoformat(timespec="seconds"),
                              repeat=self.repeat_var.get(),
                              long_term=self.long_term_var.get(),
                              status="pending",
                              enabled=True,
                              failures=0)
        else:
            self.store.add(agent=agent, input_=input_, run_at=run_at,
                           repeat=self.repeat_var.get(),
                           long_term=self.long_term_var.get())
        # Flush now: the store's debounced writer would otherwise leave the
        # row in memory for a moment after the dialog closes, and on this
        # app the user presses "Close" on the manager almost immediately.
        try:
            self.store.flush_now()
        except Exception:
            try:
                self.store._flush()
            except Exception:
                pass
        cb = getattr(self, "on_saved", None)
        if callable(cb):
            try:
                cb()
            except Exception:
                pass
        self.win.destroy()

class ScheduleWindow:
    def __init__(self, parent, manager, store, scheduler):
        self.store = store
        self.manager = manager
        self.scheduler = scheduler
        self.win = tk.Toplevel(parent)
        self.win.title("Scheduled Tasks")
        self.win.geometry("900x560")
        self.win.configure(bg=THEME["bg"])
        present_modal(self.win, parent, grab=False)

        foot = ttk.Frame(self.win)
        foot.pack(side=tk.BOTTOM, fill=tk.X, padx=12, pady=10)
        ttk.Button(foot, text="Close",
                   command=self.win.destroy).pack(side=tk.RIGHT)

        head = ttk.Frame(self.win)
        head.pack(side=tk.TOP, fill=tk.X, padx=12, pady=(12, 4))
        ttk.Label(head, text="Scheduled Tasks",
                  style="Header.TLabel").pack(anchor=tk.W)
        ttk.Label(head, text="The scheduler ticks every 30 s while the app runs.",
                  style="Sub.TLabel").pack(anchor=tk.W)

        actions = ttk.Frame(self.win)
        actions.pack(side=tk.TOP, fill=tk.X, padx=12, pady=4)
        ttk.Button(actions, text="+ New", style="Accent.TButton",
                   command=self._add).pack(side=tk.LEFT)
        ttk.Button(actions, text="Edit",
                   command=self._edit).pack(side=tk.LEFT, padx=4)
        ttk.Button(actions, text="Delete", style="Danger.TButton",
                   command=self._delete).pack(side=tk.LEFT, padx=4)
        ttk.Button(actions, text="Run Now",
                   command=self._run_now).pack(side=tk.LEFT, padx=4)
        ttk.Button(actions, text="Enable/Disable",
                   command=self._toggle).pack(side=tk.LEFT, padx=4)
        ttk.Button(actions, text="↻ Refresh",
                   command=self._refresh).pack(side=tk.RIGHT)

        lw = tk.Frame(self.win, bg=THEME["panel"])
        lw.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=12,
                pady=(4, 8))
        cols = ("when", "agent", "repeat", "long", "status")
        self.tree = ttk.Treeview(lw, columns=cols, show="headings")
        for c, t, w in [("when", "When", 150),
                         ("agent", "Agent", 240),
                         ("repeat", "Repeat", 70),
                         ("long", "Long", 50),
                         ("status", "Status", 100)]:
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, stretch=(c == "agent"))
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb = tk.Scrollbar(lw, command=self.tree.yview,
                          bg=THEME["panel_alt"], troughcolor=THEME["panel"],
                          relief="flat", width=10)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._show_output())

        # Last Output pane.  Scheduled results land here (plus a desktop
        # notification) instead of being typed into the chat transcript, which
        # is what made them look like replies to earlier user messages.
        out = ttk.Frame(self.win)
        out.pack(side=tk.TOP, fill=tk.BOTH, expand=False, padx=12,
                 pady=(0, 8))
        outhead = ttk.Frame(out)
        outhead.pack(fill=tk.X)
        ttk.Label(outhead, text="Last Output",
                  style="Sub.TLabel").pack(side=tk.LEFT)
        self.meta_var = tk.StringVar(value="")
        ttk.Label(outhead, textvariable=self.meta_var,
                  style="Sub.TLabel").pack(side=tk.RIGHT)
        ttk.Button(outhead, text="Copy", width=6,
                   command=self._copy_output).pack(side=tk.RIGHT, padx=6)
        tw, self.out_text = mk_scrolled_text(out, height=8)
        tw.pack(fill=tk.BOTH, expand=True)
        self.out_text.configure(state=tk.DISABLED)

        self._refresh()
        self._auto_refresh()

    def _auto_refresh(self):
        """Re-read the store every 3 s so run status is live.

        Before this, the table only updated when a button was pressed, so a
        schedule that fired showed stale "pending" and the new Last Output
        pane would never fill in while the panel sat open.
        """
        try:
            if not self.win.winfo_exists():
                return
        except Exception:
            return
        try:
            self._refresh()
            pending = [s for s in self.store.all() if s.get("enabled", True)]
            nxt = min((s.get("run_at", "") for s in pending), default="")
            self.meta_var.set(
                f"{len(pending)} active · next {(nxt or '—').replace('T', ' ')[:16]}")
        except Exception:
            pass
        try:
            self.win.after(3000, self._auto_refresh)
        except Exception:
            pass

    def _refresh(self):
        selected = self._selected()
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        for s in self.store.all():
            when = (s.get("run_at", "") or "").replace("T", " ")[:16]
            status = s.get("status", "?")
            if not s.get("enabled", True):
                status = "disabled" if status != "failed" else "failed (off)"
            runs = int(s.get("runs", 0) or 0)
            if runs:
                status = f"{status} ×{runs}"
            self.tree.insert("", tk.END, iid=s["id"],
                             values=(when, s.get("agent", ""),
                                     s.get("repeat", "none"),
                                     "✓" if s.get("long_term") else "",
                                     status),
                             tags=("failed",) if s.get("last_error") else ())
        try:
            self.tree.tag_configure("failed", foreground=THEME["danger"])
        except Exception:
            pass
        if selected and self.tree.exists(selected):
            self.tree.selection_set(selected)
            self._show_output()

    def _show_output(self):
        """Display the selected schedule's last output in the pane."""
        sid = self._selected()
        s = self.store.get(sid) if sid else None
        if not self.out_text:
            return
        self.out_text.configure(state=tk.NORMAL)
        self.out_text.delete("1.0", tk.END)
        if s:
            body = s.get("last_output") or "(this task has not run yet)"
            if s.get("last_error"):
                body = "Last error: " + str(s["last_error"]) + "\n\n" + body
            self.out_text.insert("1.0", body)
            bits = []
            if s.get("last_run"):
                bits.append("last run " + str(s["last_run"]).replace("T", " "))
            bits.append(f"{int(s.get('runs', 0) or 0)} run(s)")
            if s.get("finished"):
                bits.append("finished " + str(s["finished"]).replace("T", " "))
            self.meta_var.set(" · ".join(bits))
        else:
            self.meta_var.set("")
        self.out_text.configure(state=tk.DISABLED)

    def _copy_output(self):
        sid = self._selected()
        s = self.store.get(sid) if sid else None
        if not s:
            return
        try:
            self.win.clipboard_clear()
            self.win.clipboard_append(s.get("last_output") or "")
        except Exception:
            pass

    def _selected(self):
        sel = self.tree.selection()
        return sel[0] if sel else None

    def _add(self):
        dlg = ScheduleDialog(self.win, self.manager, self.store)
        dlg.on_saved = self._refresh
        self._refresh()

    def _edit(self):
        sid = self._selected()
        if not sid:
            return
        dlg = ScheduleDialog(self.win, self.manager, self.store, edit_sid=sid)
        dlg.on_saved = self._refresh
        self._refresh()

    def _delete(self):
        sid = self._selected()
        if not sid:
            return
        if messagebox.askyesno("Delete", "Delete this schedule?",
                                parent=self.win):
            self.store.remove(sid)
            self._refresh()

    def _toggle(self):
        sid = self._selected()
        if not sid:
            return
        s = self.store.get(sid)
        if s:
            now_on = not s.get("enabled", True)
            # Re-enabling a finished task should give the user a working
            # schedule, not one that is ignored by due() because it is 'done'.
            extra = {"status": "pending", "failures": 0} if now_on else {}
            self.store.update(sid, enabled=now_on, **extra)
            self._refresh()

    def _run_now(self):
        sid = self._selected()
        if not sid:
            messagebox.showinfo("Run Now", "Select a schedule first.",
                                parent=self.win)
            return
        s = self.store.get(sid)
        if not s:
            return
        if not messagebox.askyesno("Run now",
                                   f"Run '{s.get('agent')}' now?",
                                   parent=self.win):
            return
        if self.scheduler is None:
            messagebox.showerror(
                "Scheduler off",
                "The scheduler thread is not running, so nothing can fire."
                "\n\nEnable settings.scheduler_enabled and reopen this "
                "window.", parent=self.win)
            return
        # A finished/failed schedule is skipped by due(), and run_now only
        # works while the row is still armed - re-arm it first.
        try:
            self.store.update(sid, enabled=True, status="pending",
                              failures=0)
        except Exception:
            pass
        try:
            self.scheduler.run_now(sid)
        except Exception as e:                          # noqa: BLE001
            messagebox.showerror("Run Now failed", str(e), parent=self.win)
            return
        self._refresh()
        self.meta_var.set(f"ran {str(s.get('agent', ''))[:30]} — "
                          f"see Last Output")

# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------
class AIAgentApp:
    def __init__(self, root):
        self.root = root
        # Strong references to the poller callbacks.  A closure that exists
        # only as the argument of after() can be collected on some Tk builds,
        # which silently stops the whole UI poller chain.
        self._poller_cb_ = {}
        root.title(f"TMEX {VERSION}")
        apply_theme(root)
        _fit_window(root, 1360, 880, min_w=760, min_h=480)
        install_click_focus_fix(root)

        self.monitor = TaskMonitor()
        self.monitor.on_change = self._schedule_refresh_monitor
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
        self._schedule_window = None
        if self.manager.settings.get("scheduler_enabled", True):
            self.scheduler = Scheduler(self.schedule_store, self.manager,
                                        on_fire=self._on_schedule_fire)
            # started in _build()-time below, not here

        self.current_agent = None
        self._filtered_agents = []
        self.output_queue = queue.Queue()
        self.ui_events = queue.Queue()
        self._ui_events_deferred = []
        # Coalescing flags for the two idle pollers.  _schedule_idle() refuses
        # to arm a second timer while one is pending, so these MUST exist up
        # front: getattr(..., "MISSING", False) is always False, which let
        # every "already pending?" check pass and built a duplicate poller
        # chain on top of the one started in _build().
        self._idle_pending__poll_output = False
        self._idle_pending__poll_ui = False
        # Single-shot "the current run has finished" flag, flipped from the
        # worker thread when the completion callback lands.
        self._task_finished = threading.Event()
        self._monitor_pending = False
        self._is_running = False
        self._task_started = 0.0
        self._task_long_term = False
        # De-duplication of streamed assistant text vs. the final answer.
        # The engine emits a "stream" event for each round's assistant text
        # (including the final round). The final answer is then delivered
        # again through the completion callback. Without this guard the GUI
        # printed the same answer twice. We remember what we already showed
        # so the final render can skip it.
        self._last_stream_text = ""
        self._run_streamed_text = ""
        self._watchdog_seconds = int(
            self.manager.settings.get("watchdog_seconds", 600))
        self._templates_store = TemplateStore()
        # NOTE: the scheduler is started *after* _build() below.  Starting it
        # first meant a schedule that was already due when the app launched
        # could deliver its result through _handle_ui_event before
        # status_var/output panes existed, raising AttributeError on the Tk
        # thread and (worse) styling the answer as a reply in the transcript.
        self._scheduler_started = False

        self.realtime = None
        if self.manager.settings.get("server_enabled"):
            self.realtime = RealtimeServer(
                self.manager,
                port=self.manager.settings.get("server_port", 8765))
            if self.realtime.start():
                logging.info(
                    f"Realtime server on 127.0.0.1:{self.realtime.port} "
                    f"token={self.realtime.token}")

        self._build()
        # Safe now: status_var, the transcript and the schedule panel all
        # exist, so a schedule that is already due can deliver cleanly.
        if self.scheduler is not None and not self._scheduler_started:
            self.scheduler.start()
            self._scheduler_started = True
        self._bind_shortcuts()
        self._refresh_agents()
        self._refresh_monitor()
        self._update_status_pills()
        self._poll_ticks = 0
        self._poll_last = time.time()
        root.after(100, self._poll_output)
        root.after(120, self._poll_ui)
        root.after(2000, self._poll_perf)
        root.after(150, self._init_layout)
        root.after(300, self._focus_input)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

    # -- layout / focus ----------------------------------------------------
    def _init_layout(self):
        """Set sensible pane splits once the window has a real size.

        Without this, ttk.PanedWindow sizes each pane to its *requested*
        width, which overflows the window and clips the right-hand column.
        """
        try:
            w = self.main_paned.winfo_width()
            if w > 300:
                self.main_paned.sashpos(0, int(w * 0.25))
                self.main_paned.sashpos(1, int(w * 0.68))
        except Exception:
            pass
        try:
            h = self.right_pane.winfo_height()
            if h > 200:
                self.right_pane.sashpos(0, int(h * 0.42))
        except Exception:
            pass

    def _focus_input(self):
        try:
            self.input_text.focus_set()
        except Exception:
            pass

    # ----------------------------- sessions UI ---------------------------
    def _build_session_bar(self):
        """Horizontal strip: session selector + New / Rename / Delete."""
        bar = ttk.Frame(self.root)
        bar.pack(fill=tk.X, padx=16, pady=(6, 0))

        ttk.Label(bar, text="Session:", style="Sub.TLabel"
                  ).pack(side=tk.LEFT)

        self.session_var = tk.StringVar()
        self.session_combo = ttk.Combobox(
            bar, textvariable=self.session_var, state="readonly", width=46)
        self.session_combo.pack(side=tk.LEFT, padx=(6, 6))
        self.session_combo.bind("<<ComboboxSelected>>",
                                self._on_session_selected)

        ttk.Button(bar, text="+ New", style="Accent.TButton",
                   command=self._new_session).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="Rename",
                   command=self._rename_session).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="Delete", style="Danger.TButton",
                   command=self._delete_session).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="Clear",
                   command=self._clear_session).pack(side=tk.LEFT, padx=2)

        self.session_info = ttk.Label(bar, text="", style="Sub.TLabel")
        self.session_info.pack(side=tk.RIGHT)

        self._refresh_sessions()

    def _session_map(self):
        """id -> display string for the current combobox contents."""
        return {ses.id: ses.display()
                for ses in self.manager.session_list()}

    def _refresh_sessions(self):
        try:
            mapping = self._session_map()
            values = list(mapping.values())
            self._session_ids = list(mapping.keys())
            self.session_combo.configure(values=values)
            cur = self.manager.current_session()
            if cur and cur.display() in values:
                self.session_var.set(cur.display())
            elif values:
                self.session_var.set(values[0])
            if cur:
                self.session_info.configure(
                    text=f"{len(cur.messages)} msgs · agent "
                         f"{cur.agent or '—'} · updated {cur.updated[11:16]}")
        except Exception as e:
            logging.warning(f"refresh sessions failed: {e}")

    def _selected_session_id(self):
        try:
            idx = self.session_combo.current()
            if 0 <= idx < len(getattr(self, "_session_ids", [])):
                return self._session_ids[idx]
        except Exception:
            pass
        cur = self.manager.current_session()
        return cur.id if cur else ""

    def _on_session_selected(self, _evt=None):
        sid = self._selected_session_id()
        if not sid:
            return
        self.manager.switch_session(sid)
        self._refresh_sessions()
        self._show_session_transcript()

    def _show_session_transcript(self):
        """Render the selected session's messages into the output pane."""
        ses = self.manager.current_session()
        self.output_text.config(state=tk.NORMAL)
        self.output_text.delete("1.0", tk.END)
        if ses and ses.messages:
            self.output_text.insert(
                tk.END, f"— session: {ses.title} —\n\n")
            for m in ses.messages:
                who = "You" if m.get("role") == "user" else "Agent"
                self.output_text.insert(tk.END, f"{who}: {m.get('content','')}\n\n")
        else:
            self.output_text.insert(tk.END, "(new session — nothing said yet)\n")
        self.output_text.see(tk.END)
        self.output_text.config(state=tk.DISABLED)

    def _new_session(self):
        from tkinter import simpledialog
        title = simpledialog.askstring(
            "New session", "Session name (blank for automatic):", parent=self.root)
        if title is None:
            return
        ses = self.manager.new_session(title=(title or "").strip())
        self._refresh_sessions()
        self._show_session_transcript()
        logging.info(f"new session {ses.id}")

    def _rename_session(self):
        from tkinter import simpledialog
        sid = self._selected_session_id()
        ses = self.manager.sessions.get(sid)
        if not ses:
            return
        title = simpledialog.askstring(
            "Rename session", "New name:", initialvalue=ses.title,
            parent=self.root)
        if title is None:
            return
        self.manager.rename_session(sid, title)
        self._refresh_sessions()

    def _delete_session(self):
        from tkinter import messagebox
        sid = self._selected_session_id()
        ses = self.manager.sessions.get(sid)
        if not ses:
            return
        if not messagebox.askyesno(
                "Delete session",
                f"Delete session \"{ses.title}\"?\n"
                f"Its {len(ses.messages)} messages will be lost.",
                parent=self.root):
            return
        self.manager.delete_session(sid)
        self._refresh_sessions()
        self._show_session_transcript()

    def _clear_session(self):
        from tkinter import messagebox
        sid = self._selected_session_id()
        ses = self.manager.sessions.get(sid)
        if not ses:
            return
        if not messagebox.askyesno(
                "Clear session",
                f"Clear all messages in \"{ses.title}\"?",
                parent=self.root):
            return
        self.manager.sessions.clear(sid)
        self.manager.clear_memory(self.current_agent) if self.current_agent else None
        self._refresh_sessions()
        self._show_session_transcript()

    def _build(self):
        top = ttk.Frame(self.root)
        top.pack(fill=tk.X, padx=16, pady=(14, 6))
        ttk.Label(top, text="TMEX",
                  style="Header.TLabel").pack(side=tk.LEFT)
        ttk.Label(top, text=f"  {VERSION}",
                  style="Sub.TLabel").pack(side=tk.LEFT, padx=(4, 0))

        self._build_status_pills(top)

        for label, cmd in [("📜 History", self._open_history),
                           ("⚙ Providers", self._open_providers),
                           ("🧩 Plugins/MCP", self._open_plugins),
                           ("📅 Schedules", self._open_schedules),
                           ("📊 Perf", self._open_perf)]:
            ttk.Button(top, text=label, command=cmd).pack(side=tk.RIGHT, padx=4)

        tk.Frame(self.root, bg=THEME["accent"], height=2
                 ).pack(fill=tk.X, padx=16)

        self._build_session_bar()

        self.main_paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        self.main_paned.pack(fill=tk.BOTH, expand=True, padx=12, pady=10)

        left = ttk.Frame(self.main_paned, style="Card.TFrame")
        self.main_paned.add(left, weight=1)
        lh = ttk.Frame(left, style="Card.TFrame")
        lh.pack(fill=tk.X, padx=12, pady=(10, 4))
        ttk.Label(lh, text="Agents",
                  style="CardHeader.TLabel").pack(side=tk.LEFT)
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *a: self._refresh_agents())
        self.search_entry = ttk.Entry(lh, textvariable=self.search_var, width=14)
        self.search_entry.pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Label(lh, text="🔍", style="CardDim.TLabel").pack(side=tk.RIGHT)

        lw = tk.Frame(left, bg=THEME["panel"])
        lw.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 6))
        self.agent_list = tk.Listbox(lw, exportselection=False,
                                     bg=THEME["panel"], fg=THEME["text"],
                                     selectbackground=THEME["accent"],
                                     selectforeground="#0b1220",
                                     relief="flat", highlightthickness=0,
                                     activestyle="none", borderwidth=0,
                                     font=UI_FONT)
        self.agent_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb = tk.Scrollbar(lw, command=self.agent_list.yview,
                          bg=THEME["panel_alt"], troughcolor=THEME["panel"],
                          relief="flat", width=10)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.agent_list.configure(yscrollcommand=sb.set)
        self.agent_list.bind("<<ListboxSelect>>", self._on_select)

        btn = ttk.Frame(left, style="Card.TFrame")
        btn.pack(fill=tk.X, padx=10, pady=(4, 10))
        ttk.Button(btn, text="+ Add", style="Accent.TButton",
                   command=self._add_agent).pack(side=tk.LEFT, expand=True,
                                                fill=tk.X, padx=(0, 4))
        ttk.Button(btn, text="Edit", command=self._edit_agent).pack(
            side=tk.LEFT, expand=True, fill=tk.X, padx=2)
        ttk.Button(btn, text="Delete", style="Danger.TButton",
                   command=self._delete_agent).pack(side=tk.LEFT, expand=True,
                                                    fill=tk.X, padx=(4, 0))

        chips = ttk.Frame(left, style="Card.TFrame")
        chips.pack(fill=tk.X, padx=10, pady=(0, 8))
        # Two columns so every capability stays visible in the narrow pane;
        # a single row overflowed the pane and silently clipped the tail.
        chip_list = [
            ("Accessibility", ACCESSIBILITY_ENABLED),
            ("requests", REQUESTS_AVAILABLE),
            ("bs4", BS4_AVAILABLE),
            ("Pillow", PIL_AVAILABLE),
            ("Termux", is_termux()),
            ("Display", has_display()),
            ("MCP", len(self.mcp_mgr.clients) > 0),
            ("Plugins", len(self.plugin_mgr.by_name) > 0),
            ("Playwright", BrowserSession.available()),
            ("Scheduler", self.scheduler is not None),
        ]
        for i, (label, ok) in enumerate(chip_list):
            cell = tk.Frame(chips, bg=THEME["panel"])
            cell.grid(row=i // 2, column=i % 2, sticky="w",
                      padx=(0, 6), pady=1)
            tk.Label(cell, text="●", bg=THEME["panel"],
                     fg=THEME["success"] if ok else THEME["danger"],
                     font=UI_FONT_SMALL).pack(side=tk.LEFT)
            tk.Label(cell, text=label, bg=THEME["panel"],
                     fg=THEME["text"] if ok else THEME["text_dim"],
                     font=UI_FONT_SMALL).pack(side=tk.LEFT, padx=(2, 0))
        chips.columnconfigure(0, weight=1, uniform="chip")
        chips.columnconfigure(1, weight=1, uniform="chip")

        center = ttk.Frame(self.main_paned)
        self.main_paned.add(center, weight=3)

        info = ttk.Frame(center, style="Card.TFrame")
        info.pack(fill=tk.X, pady=(0, 8))
        self.info_label = ttk.Label(info, text="Select an agent to begin.",
                                    style="Card.TLabel", padding=10,
                                    wraplength=560, justify=tk.LEFT)
        self.info_label.pack(fill=tk.X)
        info.bind("<Configure>",
                  lambda e: self.info_label.configure(
                      wraplength=max(200, e.width - 40)))

        of, self.output_text = mk_scrolled_text(center, height=20)
        of.pack(fill=tk.BOTH, expand=True, pady=(0, 8))
        self.output_text.config(state=tk.DISABLED)
        self._setup_output_tags()
        self._setup_output_menu()
        self._banner(f"System: {SystemInfo.display_short()}")

        ic = ttk.Frame(center, style="Card.TFrame")
        ic.pack(fill=tk.X)
        self.input_text = mk_text(ic, height=3)
        self.input_text.pack(fill=tk.X, padx=10, pady=(10, 4))
        self.input_text.bind("<Return>", self._on_enter)
        self.input_text.bind("<Shift-Return>", lambda e: None)
        self.input_text.bind("<Control-Return>",
                             lambda e: (self._run(), "break")[1])

        tb = ttk.Frame(ic, style="Card.TFrame")
        tb.pack(fill=tk.X, padx=10, pady=(0, 4))
        self.tmpl_btn = ttk.Button(tb, text="Templates ▾",
                                   style="Ghost.TButton",
                                   command=self._show_templates_menu)
        self.tmpl_btn.pack(side=tk.LEFT)
        self.hist_btn = ttk.Button(tb, text="History ▾",
                                   style="Ghost.TButton",
                                   command=self._show_history_menu)
        self.hist_btn.pack(side=tk.LEFT, padx=4)
        ttk.Button(tb, text="Save as Template", style="Ghost.TButton",
                   command=self._save_template).pack(side=tk.LEFT, padx=4)
        ttk.Button(tb, text="📋 Copy Last", style="Ghost.TButton",
                   command=self._copy_last).pack(side=tk.RIGHT)

        ar = ttk.Frame(ic, style="Card.TFrame")
        ar.pack(fill=tk.X, padx=10, pady=(0, 10))
        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(ar, textvariable=self.status_var,
                  style="CardDim.TLabel").pack(side=tk.LEFT)
        self.send_btn = ttk.Button(ar, text="Send  ⏎",
                                   style="Accent.TButton", command=self._run)
        self.send_btn.pack(side=tk.RIGHT)
        self.stop_btn = ttk.Button(ar, text="■ Stop", style="Stop.TButton",
                                   command=self._stop, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.RIGHT, padx=6)
        ttk.Button(ar, text="Clear", style="Ghost.TButton",
                   command=self._clear_out).pack(side=tk.RIGHT, padx=6)
        ttk.Button(ar, text="🧹 Memory", style="Ghost.TButton",
                   command=self._clear_mem).pack(side=tk.RIGHT, padx=6)
        self.long_term_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(ar, text="Long-term",
                        variable=self.long_term_var,
                        style="TCheckbutton").pack(side=tk.RIGHT, padx=(6, 10))

        right = ttk.Frame(self.main_paned, style="Card.TFrame")
        self.main_paned.add(right, weight=2)

        self.right_pane = ttk.PanedWindow(right, orient=tk.VERTICAL)
        self.right_pane.pack(fill=tk.BOTH, expand=True)

        dw = ttk.Frame(self.right_pane, style="Card.TFrame")
        self.right_pane.add(dw, weight=1)
        ttk.Label(dw, text="Details", style="CardHeader.TLabel"
                  ).pack(anchor=tk.W, padx=12, pady=(10, 6))
        df, self.details = mk_scrolled_text(dw, height=8)
        df.pack(fill=tk.BOTH, expand=True, padx=4, pady=(0, 10))
        self.details.config(state=tk.DISABLED, bg=THEME["panel"])

        mw = ttk.Frame(self.right_pane, style="Card.TFrame")
        self.right_pane.add(mw, weight=2)
        mh = ttk.Frame(mw, style="Card.TFrame")
        mh.pack(fill=tk.X, padx=12, pady=(10, 4))
        ttk.Label(mh, text="Live Monitor", style="CardHeader.TLabel"
                  ).pack(side=tk.LEFT)
        ttk.Button(mh, text="Clear done", style="Ghost.TButton",
                   command=self._clear_finished).pack(side=tk.RIGHT)
        self.mon_count = ttk.Label(mh, text="", style="CardDim.TLabel")
        self.mon_count.pack(side=tk.RIGHT, padx=8)

        tw = tk.Frame(mw, bg=THEME["panel"])
        tw.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 4))
        self.task_tree = ttk.Treeview(tw,
                                      columns=("status", "agent", "duration"),
                                      show="headings", height=6)
        self.task_tree.heading("status", text="")
        self.task_tree.heading("agent", text="Agent")
        self.task_tree.heading("duration", text="Duration")
        self.task_tree.column("status", width=28, anchor="center",
                              stretch=False)
        self.task_tree.column("agent", width=220, anchor="w")
        self.task_tree.column("duration", width=80, anchor="e", stretch=False)
        self.task_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tsb = tk.Scrollbar(tw, command=self.task_tree.yview,
                           bg=THEME["panel_alt"], troughcolor=THEME["panel"],
                           relief="flat", width=10)
        tsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.task_tree.configure(yscrollcommand=tsb.set)
        for tag, col in [("running", THEME["warning"]),
                         ("done", THEME["success"]),
                         ("error", THEME["danger"])]:
            self.task_tree.tag_configure(tag, foreground=col)
        self.task_tree.bind("<<TreeviewSelect>>", self._on_task_select)

        lf, self.mon_log = mk_scrolled_text(mw, height=5)
        lf.pack(fill=tk.X, padx=10, pady=(0, 10))
        self.mon_log.config(state=tk.DISABLED, bg=THEME["panel_alt"],
                            font=MONO_FONT)

        self.perf_var = tk.StringVar(value="Perf: idle")
        ttk.Label(self.root, textvariable=self.perf_var, style="Dim.TLabel",
                  padding=4).pack(side=tk.BOTTOM, fill=tk.X)

    def _build_status_pills(self, parent):
        self.pill_frame = tk.Frame(parent, bg=THEME["bg"])
        self.pill_frame.pack(side=tk.LEFT, padx=(20, 0))
        self.type_pill = tk.Label(self.pill_frame, text="—",
                                  bg=THEME["panel_alt"], fg=THEME["text_dim"],
                                  font=UI_FONT_BOLD, padx=8, pady=2)
        self.type_pill.pack(side=tk.LEFT, padx=2)
        self.key_pill = tk.Label(self.pill_frame, text="—",
                                 bg=THEME["panel_alt"], fg=THEME["text_dim"],
                                 font=UI_FONT_SMALL, padx=8, pady=2)
        self.key_pill.pack(side=tk.LEFT, padx=2)
        self.flags_pill = tk.Label(self.pill_frame, text="—",
                                   bg=THEME["panel_alt"], fg=THEME["text_dim"],
                                   font=UI_FONT_SMALL, padx=8, pady=2)
        self.flags_pill.pack(side=tk.LEFT, padx=2)

    def _update_status_pills(self):
        if not self.current_agent:
            for p in (self.type_pill, self.key_pill, self.flags_pill):
                p.config(text="—", bg=THEME["panel_alt"],
                         fg=THEME["text_dim"])
            return
        agent = self.manager.get_agent(self.current_agent)
        atype = agent.get("type", "?")
        type_map = {
            "agentic": ("🤖 AGENTIC", THEME["accent"]),
            "llm":     ("⚡ LLM", THEME["purple"]),
            "shell":   ("💻 SHELL", THEME["warning"]),
            "python":  ("🐍 PYTHON", THEME["success"]),
            "launcher":("🚀 LAUNCHER", THEME["accent_hi"]),
            "desktop": ("🖱 DESKTOP", THEME["text_dim"]),
        }
        lbl, col = type_map.get(atype, (f"• {atype.upper()}",
                                         THEME["text_dim"]))
        self.type_pill.config(text=lbl, bg=col, fg="#0b1220")

        if atype in ("llm", "agentic"):
            p = agent.get("provider", "")
            if self.manager.resolve_key(p):
                self.key_pill.config(text="Key Ready", bg="#1c4a2a",
                                     fg=THEME["success"])
            else:
                self.key_pill.config(text="Missing Key", bg="#4a1c1c",
                                     fg=THEME["danger"])
        else:
            self.key_pill.config(text="N/A", bg=THEME["panel_alt"],
                                 fg=THEME["text_dim"])

        flags = []
        if self.manager.settings.get("dry_run"):
            flags.append("DRY-RUN")
        if self.manager.settings.get("sandbox_shell"):
            flags.append("SANDBOX")
        if self.manager.settings.get("auto_confirm"):
            flags.append("AUTO-CONFIRM")
        if self.manager.settings.get("strict_mode"):
            flags.append("STRICT")
        if atype == "agentic" and _model_supports_vision(
                agent.get("provider"), agent.get("model")):
            flags.append("VISION")
        if flags:
            self.flags_pill.config(text=" · ".join(flags),
                                   bg=THEME["panel_alt"],
                                   fg=THEME["warning"])
        else:
            self.flags_pill.config(text="SAFE", bg=THEME["panel_alt"],
                                   fg=THEME["success"])

    def _setup_output_tags(self):
        t = self.output_text
        t.tag_config("user_badge", foreground=THEME["accent"],
                     font=UI_FONT_BOLD, spacing1=6, spacing3=2)
        # --- Transcript colours -------------------------------------------
        # The three roles MUST be different colours, otherwise the user
        # cannot tell their own text from the agent's.  Do not "tidy" these
        # back to THEME["text"]: user_msg and agent_msg used to share it and
        # the whole transcript rendered as one uniform white.
        t.tag_config("user_msg", foreground=THEME.get("user", "#7ee2b0"),
                     background="#10231a",
                     font=UI_FONT_BOLD, lmargin1=16, lmargin2=16, rmargin=40,
                     spacing1=4, spacing3=10)
        t.tag_config("agent_badge", foreground=THEME.get("agent", "#79c8ff"),
                     font=UI_FONT_BOLD, spacing1=6, spacing3=2)
        t.tag_config("agent_msg", foreground=THEME.get("agent", "#79c8ff"),
                     background="#101a2b", lmargin1=16,
                     lmargin2=16, rmargin=40, spacing1=10, spacing3=8)
        t.tag_config("reasoning", foreground=THEME.get("reasoning", "#8f7fd4"),
                     background="#171326", font=UI_FONT_SMALL,
                     lmargin1=28, lmargin2=28, rmargin=60,
                     spacing1=3, spacing3=3)
        # Grey rule used to separate every block in the transcript.
        t.tag_config("divider", foreground=THEME.get("border", "#30363d"),
                     background=THEME["bg"], font=UI_FONT_SMALL,
                     lmargin1=6, lmargin2=6, rmargin=6,
                     spacing1=8, spacing3=8, justify="center")
        t.tag_config("tool_call", foreground=THEME["text_dim"],
                     font=MONO_FONT, lmargin1=24, lmargin2=24,
                     background=THEME["bg"], spacing1=2, spacing3=2)
        t.tag_config("tool_ok", foreground=THEME["success"],
                     font=MONO_FONT, lmargin1=24, lmargin2=24,
                     background=THEME["bg"])
        t.tag_config("tool_fail", foreground=THEME["danger"],
                     font=MONO_FONT, lmargin1=24, lmargin2=24,
                     background=THEME["bg"])
        t.tag_config("phase_dim", foreground=THEME["text_dim"],
                     font=UI_FONT_SMALL, lmargin1=16)
        t.tag_config("code_block", foreground=THEME["purple"],
                     font=MONO_FONT, lmargin1=24, lmargin2=24,
                     background=THEME["panel_alt"], spacing1=4, spacing3=4)
        t.tag_config("sys_banner", foreground=THEME["text_dim"],
                     font=UI_FONT_SMALL, spacing1=4, spacing3=4)

    def _setup_output_menu(self):
        menu = tk.Menu(self.output_text, tearoff=0,
                       bg=THEME["panel"], fg=THEME["text"],
                       activebackground=THEME["accent"],
                       activeforeground="#0b1220", font=UI_FONT)
        menu.add_command(label="Copy",
                         command=lambda: self.output_text.event_generate(
                             "<<Copy>>"))
        menu.add_command(label="Select All",
                         command=lambda: self.output_text.tag_add(
                             tk.SEL, "1.0", tk.END))
        menu.add_separator()
        menu.add_command(label="Clear", command=self._clear_out)

        def show(e):
            try:
                menu.tk_popup(e.x_root, e.y_root)
            finally:
                menu.grab_release()
        self.output_text.bind("<Button-3>", show)
        self.output_text.bind("<Button-2>", show)

    def _bind_shortcuts(self):
        self.root.bind("<Escape>", lambda e: self._stop() if self._is_running
                       else None)
        self.root.bind("<Control-l>", lambda e: self._clear_out())
        self.root.bind("<Control-k>", lambda e: self.search_entry.focus())

    def _append_output(self, text, tag=None):
        self.output_text.config(state=tk.NORMAL)
        # Never insert transcript text untagged: an untagged insert inherits
        # the widget default and renders as one more block of indistinguishable
        # text.  Default to the agent role when no tag is supplied.
        if not tag:
            tag = "agent_msg"
        # Tk paints a tag's foreground only when the tag exists on the widget.
        # A tk.Text that was never given one (common when the widget is
        # re-created) then renders *everything* in the widget's own fg -- which
        # is exactly the "all white, nothing differs" symptom.  Re-applying the
        # tagging here is idempotent and costs nothing.
        if not getattr(self, "_output_tags_ready", False):
            try:
                self._setup_output_tags()
            except Exception as e:
                logging.warning(f"tag setup failed: {e}")
            self._output_tags_ready = True
        self.output_text.insert(tk.END, text, tag)
        self.output_text.config(state=tk.DISABLED)
        self.output_text.see(tk.END)

    def _divider(self):
        """Grey rule between transcript blocks (mirrors TMx MAC/app.py)."""
        self._append_output("─" * 42 + "\n", "divider")

    def _banner(self, txt):
        self._append_output(txt + "\n", "sys_banner")

    def _clear_out(self):
        self.output_text.config(state=tk.NORMAL)
        self.output_text.delete("1.0", tk.END)
        self.output_text.config(state=tk.DISABLED)

    def _clear_mem(self):
        if not self.current_agent:
            messagebox.showinfo("No agent", "Select an agent first.")
            return
        if not messagebox.askyesno("Clear memory",
                                    f"Clear conversation memory for "
                                    f"'{self.current_agent}'?"):
            return
        self.manager.clear_memory(self.current_agent)
        self.status_var.set(f"Memory cleared for {self.current_agent}")

    def _copy_last(self):
        content = self.output_text.get("1.0", tk.END)
        last = content
        idx = content.rfind("Agent:")
        if idx != -1:
            last = content[idx:]
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(last.strip())
            self.status_var.set("Copied last output to clipboard")
        except Exception:
            pass

    def _refresh_agents(self):
        query = (self.search_var.get() if hasattr(self, "search_var")
                 else "").lower().strip()
        self.agent_list.delete(0, tk.END)
        self._filtered_agents = []
        for name in self.manager.get_agent_names():
            agent = self.manager.get_agent(name)
            hay = f"{name} {agent.get('type', '')} " \
                  f"{agent.get('description', '')}".lower()
            if query and query not in hay:
                continue
            atype = agent.get("type", "")
            icon = {"agentic": "🤖", "llm": "⚡", "shell": "💻",
                    "python": "🐍", "launcher": "🚀",
                    "desktop": "🖱"}.get(atype, "•")
            self.agent_list.insert(tk.END, f"{icon} {name}")
            self._filtered_agents.append(name)

    def _on_select(self, *_):
        sel = self.agent_list.curselection()
        if not sel:
            return
        idx = sel[0]
        if idx >= len(self._filtered_agents):
            return
        name = self._filtered_agents[idx]
        self.current_agent = name
        agent = self.manager.get_agent(name)
        atype = agent.get("type", "?")
        mem = self.manager.get_memory(name)
        mem_cnt = mem.count() if mem else 0
        if atype in ("llm", "agentic"):
            p = agent.get("provider", "")
            meta = PROVIDER_META.get(p, {})
            key_ok = bool(self.manager.resolve_key(p))
            vis = " · vision ✓" if _model_supports_vision(
                p, agent.get("model")) else ""
            self.info_label.config(
                text=f"{name} · {meta.get('label', p)} · "
                     f"{agent.get('model', '')}{vis} · "
                     f"{'key ✓' if key_ok else 'no key ⚠'} · memory: {mem_cnt}")
            details = (f"Name: {name}\nType: {atype}\n"
                       f"Provider: {meta.get('label', p)}\n"
                       f"Model: {agent.get('model', '')}\n"
                       f"Vision: {'enabled' if _model_supports_vision(p, agent.get('model')) else 'not available for this model'}\n"
                       f"Key: {'configured' if key_ok else 'missing'}\n"
                       f"Memory: {mem_cnt} messages\n\n"
                       f"System prompt:\n{agent.get('system_prompt', '')}\n\n"
                       f"Description:\n{agent.get('description', '')}")
        else:
            cmd = agent.get("command", "")
            if isinstance(cmd, list):
                cmd = json.dumps(cmd)
            self.info_label.config(
                text=f"{name} · {atype} · {agent.get('description', '')} · "
                     f"memory: {mem_cnt}")
            details = (f"Name: {name}\nType: {atype}\n"
                       f"Memory: {mem_cnt}\n\n"
                       f"Description:\n{agent.get('description', '')}\n\n"
                       f"Command:\n{cmd}")
        self.details.config(state=tk.NORMAL)
        self.details.delete("1.0", tk.END)
        self.details.insert("1.0", details)
        self.details.config(state=tk.DISABLED)
        self.status_var.set(f"Selected: {name}")
        self._update_status_pills()

    def _on_enter(self, e):
        if e.state & 0x1:
            return None
        self._run()
        return "break"

    def _run(self):
        if self._is_running:
            messagebox.showinfo("Busy", "A task is already running.")
            return
        if not self.current_agent:
            messagebox.showwarning("No agent", "Select an agent first.")
            return
        inp = self.input_text.get("1.0", tk.END).strip()
        agent = self.manager.get_agent(self.current_agent)
        if agent.get("type") in ("llm", "agentic") and not inp:
            messagebox.showinfo("Empty", "Type a message first.")
            return

        self._task_long_term = bool(self.long_term_var.get())
        self._last_stream_text = ""
        self._run_streamed_text = ""

        self._append_output(f"\n", None)
        self._divider()
        self._append_output(f"▶ You\n", "user_badge")
        self._append_output(f"{inp or '(no input)'}\n", "user_msg")
        self._divider()
        self._append_output(f"⏳ working…\n", "phase_dim")
        self.status_var.set(f"Running {self.current_agent}…"
                            + (" (long-term)" if self._task_long_term else ""))
        self.send_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self._is_running = True
        self._task_started = time.time()

        def cb(out):
            self.output_queue.put(out)
            # This callback is the end-of-task signal: the manager invokes it
            # exactly once, on the worker thread, when the run is complete.
            # Set the flag so the UI poller can finalise even if its timer
            # chain is parked.
            try:
                self._task_finished.set()
            except Exception:
                pass

        # Make sure a live poller chain exists for the duration of the run so
        # the completion callback above is noticed and drained.  UI only.
        try:
            self._arm_pollers_for_run()
        except Exception as e:
            logging.warning(f"pollers not armed for run: {e}")

        self.manager.run_agent(self.current_agent, inp, cb,
                                long_term=self._task_long_term)
        self.input_text.delete("1.0", tk.END)
        # Hand the run's completion to the UI-side finaliser.  This is the
        # only reliable moment to arm it: it exists for the whole run and does
        # nothing until the manager's callback sets _task_finished.  It is
        # independent of _is_running going False, which is exactly the window
        # in which the status bar used to stay stuck on "Running …" with a
        # live Stop button.
        self._finalise_if_finished()

    def _stop(self):
        if not self._is_running:
            return
        self.manager.cancel_current()
        self.status_var.set("Stopping…")
        self.stop_btn.config(state=tk.DISABLED)
        self._append_output("\n■ Stop requested.\n", "phase_dim")

    def _reset_run_state(self):
        self._is_running = False
        try:
            # Consumed: the next run clears this again before it starts.
            self._task_finished.clear()
        except Exception:
            pass
        try:
            self.send_btn.config(state=tk.NORMAL)
            self.stop_btn.config(state=tk.DISABLED)
            self.status_var.set("Ready")
            self._refresh_sessions()
        except Exception:
            pass

    def _drain_stream_events(self):
        """Render any queued "stream" events ahead of the final answer.

        The engine pushes a "stream" event for every round's assistant text,
        including the last one, while the completion callback lands in
        output_queue. _poll_output runs every 120 ms and _poll_ui every
        140 ms, so the callback could be handled while the final round's
        stream event was still queued — making the answer appear twice
        (once as "Agent: <answer>", once as the stream). Draining the
        stream events first keeps the output ordered and lets the
        duplicate check below see what was actually streamed.
        """
        while True:
            try:
                kind, payload = self.ui_events.get_nowait()
            except queue.Empty:
                return
            
            if kind == "stream":
                self._render_stream(payload)
            else:
                # Not a stream event: put it back for _poll_ui, preserving
                # order for everything else.
                self._ui_events_deferred.append((kind, payload))

    def _render_stream(self, payload):
        text = str(payload)
        # Skip a stream event identical to the previous one so a model that
        # repeats itself across rounds isn't echoed.
        if text and text.strip() and text == self._last_stream_text:
            return
        self._last_stream_text = text
        self._run_streamed_text += text + "\n"
        self._append_output(text + "\n", "agent_msg")

    def _arm_pollers_for_run(self):
        """Guarantee a live poller chain while a task is running.

        ``_schedule_idle`` is the coalescing guard: it refuses to arm a timer
        while ``_idle_pending_<name>`` is set.  The one hazard left is a stale
        pending flag -- the timer that would have cleared it was destroyed
        with its widget/window, so no callback ever runs to reset the flag and
        the poller chain could be parked for good.  While a task runs there is
        no reason to trust a pending flag, so clear it and arm one fresh timer.

        UI scheduling only.  Nothing here touches how a task computes or what
        it returns.
        """
        for name, ms in (("_poll_output", 120), ("_poll_ui", 140)):
            setattr(self, "_idle_pending_" + name, False)
            self._schedule_idle(name, ms)

    def _finalise_if_finished(self):
        """Return the UI to idle once the manager's completion callback lands.

        The completion signal (``_task_finished``) is set on the worker
        thread by the run callback, alongside the answer being put into
        ``output_queue``.  ``_poll_output`` would normally notice it, but that
        poller parks itself (``_is_idle()`` is False while ``_is_running``),
        so nothing was left to consume the flag when the queue drained before
        the poller next ran -- leaving "Running …" in the status bar and a
        live Stop button after the task had finished.

        This handles the two gaps: the queue is already drained, or the answer
        was queued but no poller was armed to render it.  Draining is done
        here (not left to ``_poll_output``) so ``_schedule_idle``'s pending
        guard cannot skip the render.

        UI state only -- it never touches what a task computes or returns.
        """
        try:
            fin = getattr(self, "_task_finished", None)
            if fin is None or not fin.is_set():
                return
            if not getattr(self, "_is_running", False):
                return
            self._drain_stream_events()
            out = None
            while True:
                try:
                    out = self.output_queue.get_nowait()
                except queue.Empty:
                    break
                if out is not None:
                    final = (out or "").rstrip()
                    last_streamed = getattr(
                        self, "_last_stream_text", "").strip()
                    if final and last_streamed and \
                            final.strip() == last_streamed:
                        self._append_output("\n✓ done\n", "phase_dim")
                    else:
                        self._append_output("Agent:\n", "agent_badge")
                        self._append_output(final + "\n", "agent_msg")
            if out is None:
                # Queue empty: the answer was already rendered by _poll_output
                # (or there was none).  Only the run state is stale.
                self._append_output("\n✓ done\n", "phase_dim")
            self._last_stream_text = ""
            self._run_streamed_text = ""
            self._reset_run_state()
            self._schedule_idle("_poll_output", 120)
        except Exception as e:
            logging.warning(f"_finalise_if_finished failed: {e}")

    def _schedule_idle(self, name, ms):
        """Re-arm an idle poller exactly once.

        ``Widget.after`` allocates a Tcl command per call, so calling
        ``self.root.after(...)`` from inside a repeating callback leaks one
        wrapper per tick (~240 wrappers/second across both pollers, which
        showed up as ~3.5% idle CPU).  A Tcl-level timer needs no Python
        wrapper and therefore no reallocation.
        """
        if getattr(self, "_idle_pending_" + name, False):
            return
        setattr(self, "_idle_pending_" + name, True)

        def _fire(_name=name):
            # Bound in a default arg so the closure stays alive across ticks.
            setattr(self, "_idle_pending_" + _name, False)
            try:
                getattr(self, _name)()
            except Exception as e:
                logging.warning(f"{_name} failed: {e}")
        # Keep a reference: a callback that only exists inside the event has
        # been seen to stop the poller chain on some Tk builds.
        self._poller_cb_[name] = _fire

        # Use Tkinter's own after(): it registers a wrapper command the app
        # keeps alive.  A bare callable passed to Tcl works on some Tk builds
        # but silently never fires on others (verified on macOS system Tk),
        # which froze the UI pollers and stopped agent events from rendering.
        try:
            self.root.after(int(ms), _fire)
        except Exception:
            setattr(self, "_idle_pending_" + name, False)

    def _is_idle(self):
        """True when nothing is running, queued or streaming.

        B: the two hot pollers used to re-arm forever at 120/140 ms
        (~15 Tk wake-ups a second building a full ``root.after`` string --
        ~240 ``createcommand``/``deletecommand`` + Tcl calls per second even
        with the app sitting in the background).  While idle this is now a
        pure Python check: no Tk calls, no wrapper allocation.  Re-arming is
        bounded and cheap, and CPU stays at ~0%.
        """
        try:
            running = getattr(self, "_is_running", False)
        except Exception:
            running = True
        if running:
            return False
        # Nothing is running, but the manager's completion callback may have
        # fired after the last queue drain: finalise the UI now, otherwise
        # _poll_output/_poll_ui park here and "Running …" stays on screen
        # with a live Stop button.
        self._finalise_if_finished()
        try:
            if getattr(self, "_ui_events_deferred", None):
                return False
            if not self.ui_events.empty():
                return False
        except Exception:
            return False
        try:
            if not self.output_queue.empty():
                return False
        except Exception:
            return False
        return True

    def _poll_output(self):
        # Telemetry so --selftest can prove the poller is alive and cheap.
        self._poll_ticks = getattr(self, "_poll_ticks", 0) + 1
        self._poll_last = time.time()
        # Safety net: the manager signals completion by calling the run's
        # callback, which puts the answer in output_queue and sets
        # _task_finished.  If that flag has been set while the app still
        # believes a task is running, and the queue is empty, then the entry
        # was already consumed elsewhere -- finalise the UI here instead of
        # leaving it stuck on "Running …" with a live Stop button.
        # _reset_run_state() is the same routine the normal path uses.
        if getattr(self, "_is_running", False):
            fin = getattr(self, "_task_finished", None)
            if fin is not None and fin.is_set() and self.output_queue.empty():
                self._reset_run_state()
                self._schedule_idle("_poll_output", 120)
                return
        if self._is_idle():
            # Nothing streamed: one cheap flag check, then re-arm through the
            # coalescing scheduler (never a raw after() in a loop).
            self._schedule_idle("_poll_output", 120)
            return
        try:
            # Render queued stream events before the final answer so the
            # completion callback can reliably tell whether the answer was
            # already shown (no duplicate "Agent: <answer>").
            self._drain_stream_events()
            while True:
                out = self.output_queue.get_nowait()
                self.output_text.config(state=tk.NORMAL)
                content = self.output_text.get("1.0", tk.END)
                # Drop the "⏳ working…" marker wherever it sits.  It used to
                # be removed only when it happened to be the last line, which
                # is not the case once a "phase" or "stream" event renders
                # after it -- the placeholder then stayed in the transcript
                # for good, so a finished task still looked like it was
                # running.  Newline-delimited match, so user or agent text
                # that merely contains the word is left alone.
                marker = "\n⏳ working…\n"
                if marker in content:
                    self.output_text.delete("1.0", tk.END)
                    self.output_text.insert("1.0", content.replace(marker, "\n"))
                    content = self.output_text.get("1.0", tk.END)
                self.output_text.config(state=tk.DISABLED)
                # The engine streams each round's assistant text, and the
                # final answer is also returned via this callback. If we have
                # already shown that exact text as a stream, don't print it a
                # second time — just mark the turn finished.
                final = (out or "").rstrip()
                # The engine already streamed narration for every round. When
                # the final answer is the same as the last thing we streamed
                # (the usual case — the last round's text IS the answer), we
                # must not print it again. Compare against the LAST streamed
                # line rather than the accumulated narration, otherwise a
                # multi-round run never matches and the answer shows twice.
                last_streamed = self._last_stream_text.strip()
                already_shown = bool(
                    final and last_streamed and final.strip() == last_streamed)
                if already_shown:
                    self._append_output("\n✓ done\n", "phase_dim")
                else:
                    self._append_output("Agent:\n", "agent_badge")
                    self._append_output(final + "\n", "agent_msg")
                self._divider()
                self._last_stream_text = ""
                self._run_streamed_text = ""
                self._reset_run_state()
                try:
                    if self.current_agent:
                        mem = self.manager.get_memory(self.current_agent)
                        if mem:
                            self.status_var.set(
                                f"Ready · memory: {mem.count()} messages")
                except Exception:
                    pass
        except queue.Empty:
            pass

        wd = (int(self.manager.settings.get("long_term_watchdog_seconds", 3600))
              if self._task_long_term else self._watchdog_seconds)
        if self._is_running and \
                time.time() - self._task_started > wd:
            self.manager.cancel_current()
            self._append_output("\n⏰ Watchdog: forced stop.\n", "phase_dim")
            self._reset_run_state()
            self.status_var.set("Watchdog: task exceeded budget.")
        # Re-arm unconditionally.  The "re-arm happens in _schedule_idle's
        # finally" comment above was wrong: _schedule_idle only arms, and the
        # branches at the top of this method return before reaching anything
        # that re-arms.  An early return therefore orphaned the chain -- the
        # poller simply stopped, so a completion callback queued afterwards
        # was never drained and the UI sat on "Running …" with a live Stop
        # button.  _schedule_idle is idempotent while a timer is pending, so
        # the branches that already armed are unaffected.
        self._schedule_idle("_poll_output", 120)

    def _on_agent_event(self, kind, payload):
        self.ui_events.put((kind, payload))
        # A tools_changed event arrives while the app is idle (plugin/MCP
        # discovery finished in the background).  Nothing else would wake the
        # UI poller, so give it one nudge.  Cheap and coalesced by design.
        if kind == "tools_changed":
            # Render now: the app looks idle, so nothing else would wake the
            # poller.  Cleared once handled, so the poller can idle again.
            try:
                self._poll_ui(force=True)
            except Exception:
                pass

    def _poll_ui(self, force=False):
        if not force and self._is_idle() and not self._ui_events_deferred:
            self._schedule_idle("_poll_ui", 140)
            return
        try:
            # Events deferred by _drain_stream_events keep their own order.
            deferred, self._ui_events_deferred = self._ui_events_deferred, []
            while deferred:
                kind, payload = deferred.pop(0)
                self._handle_ui_event(kind, payload)
            while True:
                kind, payload = self.ui_events.get_nowait()
                self._handle_ui_event(kind, payload)
        except queue.Empty:
            pass
        # Re-arm through the coalescing scheduler, exactly like _poll_output.
        # This used to be a raw self.root.after(140, self._poll_ui): that skips
        # the _idle_pending_ guard, so every call forked another 140 ms timer.
        # The early-return above (idle) and the _build() kick both arm; with a
        # raw after() they each spawned an independent chain, the trees merged,
        # and the count grew without bound until a second restart found the
        # guard flag already set and silently armed nothing -- parking the
        # chain. Whichever way it landed, the completion callback in
        # output_queue could go undrained, leaving "Running …" on screen with
        # a live Stop button after the task had finished.
        self._schedule_idle("_poll_ui", 140)

    def _handle_ui_event(self, kind, payload):
        if kind == "phase":
            self.status_var.set(str(payload))
            self._append_output(f"  {payload}\n", "phase_dim")
        elif kind == "stream":
            self._render_stream(payload)
        elif kind == "step":
            i, total, desc, state = payload
            mark = {"running": "▶", "ok": "✓", "fail": "✕",
                    "cancelled": "⊘"}.get(state, "•")
            tag = {"ok": "tool_ok", "fail": "tool_fail"}.get(
                state, "tool_call")
            label = (f"[{i}/{total}] {mark} {desc}" if i
                     else f"{mark} {desc}")
            self.status_var.set(label[:80])
            self._append_output(f"  {label}\n", tag)
        elif kind == "schedule":
            sid, output = payload
            # Fix: a scheduled result must NOT be rendered into the chat
            # transcript as a reply to whatever the user typed earlier.  The
            # chat surface here is shared with live turns, so a fired schedule
            # used to appear as an unattributed assistant message and could
            # land on top of a turn the user was in the middle of.  Results
            # now go to the Scheduled Tasks panel (and a notification), and
            # the transcript only gets an event marker that says where the
            # result went.
            self._record_schedule_result(sid, output)
            self._append_output(
                f"  📅 scheduled task {sid[:6]} finished — "
                f"result in Scheduled Tasks › Last Output\n", "phase_dim")
            try:
                self.status_var.set(f"Schedule {sid[:6]} finished")
            except Exception:
                pass
        elif kind == "tools_changed":
            # B3: plugins / MCP servers finished loading on a worker thread.
            try:
                self.manager.invalidate_tools()
            except Exception:
                pass
            try:
                self._refresh_tool_summary()
            except Exception:
                pass

    def _refresh_tool_summary(self):
        """Cheap status refresh once background tool discovery finishes."""
        try:
            n_plugins = len(getattr(self.manager.plugin_mgr, "by_name", {}) or {})
            n_mcp = len(getattr(self.manager.mcp_mgr, "tool_schemas", list)())
        except Exception:
            return
        if n_plugins or n_mcp:
            self.status_var.set(
                f"Tools ready · {n_plugins} plugin(s) · {n_mcp} MCP tool(s)")

    def _poll_perf(self):
        try:
            s = self.perf.summary()
            self.perf_var.set(
                f"Perf: {s['llm_calls']} LLM calls · "
                f"avg {s['llm_avg_ms']:.0f} ms · "
                f"{s['tokens_in']}↑ {s['tokens_out']}↓ · "
                f"{len(s['actions'])} tools")
        except Exception:
            pass
        self.root.after(2000, self._poll_perf)

    def _schedule_refresh_monitor(self):
        if self._monitor_pending:
            return
        self._monitor_pending = True
        try:
            # Debounce: a busy run fires dozens of change events per second.
            # Coalescing them into one repaint keeps the list from flickering.
            self.root.after(120, self._refresh_monitor)
        except Exception:
            self._monitor_pending = False

    def _refresh_monitor(self):
        self._monitor_pending = False
        try:
            tasks = self.monitor.get_tasks()
            running = 0
            desired = []
            for t in tasks[-30:]:
                status = t["status"]
                if status == "running":
                    running += 1
                dur = t.get("duration")
                dur_s = f"{dur:.1f}s" if dur else "…"
                tag = "running" if status == "running" else "done"
                mark = "▶" if status == "running" else "✓"
                desired.append((t["id"], (mark, t["agent"], dur_s), tag))

            existing = set(self.task_tree.get_children())
            wanted = set(iid for iid, _, _ in desired)

            # In-place update: no delete/insert churn, selection survives.
            for idx, (iid, values, tag) in enumerate(desired):
                if iid in existing:
                    if self.task_tree.item(iid, "values") != list(values):
                        self.task_tree.item(iid, values=values, tags=(tag,))
                    if self.task_tree.index(iid) != idx:
                        self.task_tree.move(iid, "", idx)
                else:
                    self.task_tree.insert("", idx, iid=iid, values=values,
                                          tags=(tag,))
            for iid in existing - wanted:
                self.task_tree.delete(iid)

            self.mon_count.config(
                text=f"{running} running · {len(tasks)} total")
        except Exception:
            pass

    def _on_task_select(self, *_):
        sel = self.task_tree.selection()
        if not sel:
            return
        tid = sel[0]
        t = self.monitor.get(tid)
        if not t:
            return
        dur = f"{t.get('duration', 0):.1f}s" if t.get("duration") else "running"
        self.mon_log.config(state=tk.NORMAL)
        self.mon_log.delete("1.0", tk.END)
        self.mon_log.insert(
            "1.0",
            f"Agent:    {t['agent']}\n"
            f"Status:   {t['status']}\n"
            f"Duration: {dur}\n"
            f"Input:    {t['input'][:300]}\n\n"
            f"Output:\n{t.get('output', '(none)')}")
        self.mon_log.config(state=tk.DISABLED)

    def _clear_finished(self):
        self.monitor.clear_finished()
        self._refresh_monitor()

    def _add_agent(self):
        dlg = AgentDialog(self.root, self.manager, "Add Agent")
        if dlg.result:
            name, data = dlg.result
            self.manager.agents[name] = data
            self.manager.save_agents()
            self._refresh_agents()

    def _edit_agent(self):
        if not self.current_agent:
            messagebox.showinfo("No agent", "Select an agent first.")
            return
        info = self.manager.get_agent(self.current_agent)
        dlg = AgentDialog(self.root, self.manager, "Edit Agent",
                          name=self.current_agent, info=info)
        if dlg.result:
            name, data = dlg.result
            if name != self.current_agent:
                self.manager.agents.pop(self.current_agent, None)
            self.manager.agents[name] = data
            self.manager.save_agents()
            self._refresh_agents()

    def _delete_agent(self):
        if not self.current_agent:
            return
        if not messagebox.askyesno("Delete",
                                    f"Delete agent '{self.current_agent}'?"):
            return
        self.manager.agents.pop(self.current_agent, None)
        self.manager.save_agents()
        self.current_agent = None
        self._refresh_agents()
        self._update_status_pills()

    def _show_templates_menu(self):
        menu = tk.Menu(self.root, tearoff=0,
                       bg=THEME["panel"], fg=THEME["text"],
                       activebackground=THEME["accent"],
                       activeforeground="#0b1220", font=UI_FONT)
        if not self._templates_store.templates:
            menu.add_command(label="(no templates)", state=tk.DISABLED)
        for i, t in enumerate(self._templates_store.templates):
            menu.add_command(
                label=t["name"],
                command=lambda text=t["text"]: self._fill_prompt(text))

        def popup():
            try:
                x = self.tmpl_btn.winfo_rootx()
                y = self.tmpl_btn.winfo_rooty() + self.tmpl_btn.winfo_height()
                menu.tk_popup(x, y)
            finally:
                menu.grab_release()
        popup()

    def _show_history_menu(self):
        menu = tk.Menu(self.root, tearoff=0,
                       bg=THEME["panel"], fg=THEME["text"],
                       activebackground=THEME["accent"],
                       activeforeground="#0b1220", font=UI_FONT)
        recent = self.manager.history.get_recent(15)
        if not recent:
            menu.add_command(label="(no history)", state=tk.DISABLED)
        for h in recent:
            label = f"[{h.get('agent', '')}] {h.get('command', '')[:60]}"
            menu.add_command(label=label,
                             command=lambda t=h.get("command", ""):
                             self._fill_prompt(t))

        def popup():
            try:
                x = self.hist_btn.winfo_rootx()
                y = self.hist_btn.winfo_rooty() + self.hist_btn.winfo_height()
                menu.tk_popup(x, y)
            finally:
                menu.grab_release()
        popup()

    def _fill_prompt(self, text):
        self.input_text.delete("1.0", tk.END)
        self.input_text.insert("1.0", text)
        self.input_text.focus()

    def _save_template(self):
        text = self.input_text.get("1.0", tk.END).strip()
        if not text:
            messagebox.showinfo("Empty", "Type a prompt first.")
            return
        name = simpledialog.askstring("Save template",
                                      "Template name:",
                                      parent=self.root)
        if not name:
            return
        self._templates_store.add(name.strip(), text)
        self.status_var.set(f"Template saved: {name}")

    def _open_providers(self):
        ProvidersWindow(self.root, self.manager)
        self.confirm.auto_yes = bool(
            self.manager.settings.get("auto_confirm", False))
        self._update_status_pills()

    def _open_plugins(self):
        PluginsWindow(self.root, self.manager)

    def _open_history(self):
        HistoryWindow(self.root, self)

    def _open_schedules(self):
        if not self.scheduler:
            messagebox.showwarning(
                "Scheduler disabled",
                "Enable the scheduler in ⚙ Providers settings, "
                "then restart the app.",
                parent=self.root)
            return
        existing = getattr(self, "_schedule_window", None)
        if existing is not None:
            try:
                if existing.win.winfo_exists():
                    existing.win.deiconify()
                    existing.win.lift()
                    existing._refresh()
                    return
            except Exception:
                pass
        self._schedule_window = ScheduleWindow(
            self.root, self.manager, self.schedule_store, self.scheduler)

    def _on_schedule_fire(self, sid, output, error=False):
        """Called from the scheduler thread when a schedule finishes.

        Kept deliberately dumb: it only queues an event.  All Tk work happens
        on the main thread in _handle_ui_event.
        """
        self.ui_events.put(("schedule", (sid, output)))

    def _record_schedule_result(self, sid, output):
        """Park a scheduled result where it belongs: the schedule itself.

        Also raises a desktop notification so a long-running or background
        task still reaches the user without hijacking the chat/log pane.
        """
        known = False
        try:
            s = self.schedule_store.get(sid)
            if s:
                known = True
                self.schedule_store.update(
                    sid,
                    last_output=str(output)[:2000],
                    finished=datetime.now().isoformat(timespec="seconds"))
        except Exception:
            pass
        try:
            agent = (self.schedule_store.get(sid) or {}).get("agent", "")
        except Exception:
            agent = ""
        try:
            _notify_schedule_done(agent or "Scheduled task", str(output))
        except Exception:
            pass
        # If the panel is open, refresh it in place so "Last Output" is live.
        win = getattr(self, "_schedule_window", None)
        if win is not None and getattr(win, "win", None) is not None:
            try:
                if win.win.winfo_exists():
                    win._refresh()
            except Exception:
                pass
        return known

    def _open_perf(self):
        win = tk.Toplevel(self.root)
        win.title("Performance")
        win.geometry("600x500")
        win.configure(bg=THEME["bg"])
        s = self.perf.summary()
        txt = f"LLM calls: {s['llm_calls']}\n"
        txt += f"Average LLM latency: {s['llm_avg_ms']:.1f} ms\n"
        txt += f"Tokens in/out: {s['tokens_in']} / {s['tokens_out']}\n\n"
        txt += "Actions:\n"
        for name, ok_rate, avg, total in s["actions"]:
            txt += (f"  {name}: {ok_rate*100:.0f}% ok, {avg:.0f} ms avg, "
                    f"{total}×\n")
        frame, text = mk_scrolled_text(win)
        frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        text.insert("1.0", txt)
        text.config(state=tk.DISABLED)
        # Non-modal info window: it still needs activation handling, or the
        # first click inside it is spent re-activating the app. grab=False
        # keeps it non-modal, wire_modal_close guarantees no grab is left.
        wire_modal_close(win)
        present_modal(win, self.root, grab=False)

    def _on_close(self):
        try:
            self.manager.cancel_current()
        except Exception:
            pass
        try:
            if self.scheduler:
                self.scheduler.stop()
        except Exception:
            pass
        # Flush every debounced store *before* the widgets go away: a write
        # still sitting in its 500 ms window would otherwise be lost.
        flush_all_stores(self)
        try:
            self.confirm._close_all()
        except Exception:
            pass
        try:
            self.mcp_mgr.close()
        except Exception:
            pass
        try:
            BrowserSession.close()
        except Exception:
            pass
        self.root.destroy()

def flush_all_stores(caller=None):
    """Synchronously persist everything that is dirty (exit / user save).

    Walks the known store holders so a debounced write can never be lost
    when the process or window goes away.  Safe to call repeatedly.
    """
    seen = set()
    candidates = []
    mgr = getattr(caller, "manager", caller)
    store = getattr(caller, "schedule_store", None)
    if store is not None:
        candidates.append(store)
    for holder in (mgr, caller):
        if holder is None:
            continue
        for attr in ("sessions", "history"):
            obj = getattr(holder, attr, None)
            if obj is not None:
                candidates.append(obj)
        memories = getattr(holder, "memories", None)
        if isinstance(memories, dict):
            candidates.extend(memories.values())
    for obj in candidates:
        if id(obj) in seen:
            continue
        seen.add(id(obj))
        fn = getattr(obj, "flush", None) or getattr(obj, "close", None)
        if fn is None:
            continue
        try:
            fn(sync=True)
        except TypeError:
            try:
                fn()
            except Exception:
                pass
        except Exception as e:
            logging.warning(
                f"flush failed for {obj._name if hasattr(obj, '_name') else type(obj)}: {e}")
    try:
        AuditLog.flush()
    except Exception:
        pass
