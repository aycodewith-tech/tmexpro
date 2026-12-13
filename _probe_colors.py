"""Drive the REAL transcript path and then screenshot the REAL window.

No mocks: builds the actual AIAgentApp, calls its actual _run/_handle_ui_event/
_poll_output methods, dumps the tag of every line in the widget, then uses
macOS screencapture on the live window.
"""
import os, sys, time, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import tkinter as tk
import ui as UI
import core

root = tk.Tk()
app = UI.AIAgentApp(root)
app.root = root
app.root.update()

# Force the transcript through the same calls the app makes during a turn.
app._is_running = True
app._append_output("\n", None)
app._divider()
app._append_output("▶ You\n", "user_badge")
app._append_output("why is my text white\n", "user_msg")
app._divider()
app._append_output("⏳ working…\n", "phase_dim")
app._handle_ui_event("phase", "Thinking (round 1/50)…")
app._handle_ui_event("stream", "The response field is now blue because every insert carries a tag.")
app._append_output("Agent:\n", "agent_badge")
app._append_output("Here is the final answer in the agent colour.\n", "agent_msg")
app._divider()
app.root.update()

t = app.output_text
print("WIDGET fg      =", t.cget("fg"))
print("WIDGET bg      =", t.cget("bg"))
print("-" * 62)
print(f"{'LINE':<6}{'TAG(S)':<38}TEXT")
print("-" * 62)
n = int(t.index("end").split(".")[0])
bad = []
for i in range(1, n):
    idx = f"{i}.0"
    line = t.get(idx, f"{i}.end")
    if not line.strip():
        continue
    tags = t.tag_names(idx)
    print(f"{i:<6}{(','.join(tags) or '(NONE)'):<38}{line[:44]}")
    if not tags:
        bad.append(i)

print("-" * 62)
print("UNTAGGED NON-EMPTY LINES:", bad if bad else "none")
for tag in ("user_msg", "agent_msg", "reasoning", "phase_dim", "divider"):
    try:
        fg = t.tag_cget(tag, "foreground")
    except tk.TclError:
        fg = "(undefined)"
    print(f"  {tag:<12} fg={fg}")

app.root.update()
app.root.lift()
app.root.attributes("-topmost", True)
app.root.update()
time.sleep(1.2)
shot = os.path.join(HERE, "_probe_shot.png")
app.output_text.see("end")
app.root.update()
subprocess.run(["/usr/sbin/screencapture", "-x", "-o", shot], check=False)
try:
    import PIL.ImageGrab as IG
    bb = (app.output_text.winfo_rootx(), app.output_text.winfo_rooty(),
          app.output_text.winfo_rootx()+app.output_text.winfo_width(),
          app.output_text.winfo_rooty()+app.output_text.winfo_height())
    IG.grab(bbox=bb).save(os.path.join(HERE, "_probe_text.png"))
    print("TEXT BBOX", bb)
except Exception as e:
    print("grab fail", e)
print("SCREENSHOT:", shot, os.path.exists(shot))
app.root.after(1500, app.root.destroy)
app.root.mainloop()
