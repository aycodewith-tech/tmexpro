#!/usr/bin/env python3
"""Compare UI2 selftest output against the original appv2.py selftest output."""
import difflib, re, sys

ui2 = open("/tmp/ui2_selftest.txt", encoding="utf-8").read().splitlines()
orig = open("/tmp/orig_selftest.txt", encoding="utf-8").read().splitlines()

# drop only the trailing "Next steps" footer, which legitimately says app.py
def trim(lines):
    out = []
    for ln in lines:
        if ln.strip().startswith("Next steps"):
            break
        out.append(ln)
    return out

a, b = trim(orig), trim(ui2)
diff = list(difflib.unified_diff(a, b, fromfile="appv2.py", tofile="TMX UI2/main.py", lineterm=""))
print(f"original lines: {len(a)}   split lines: {len(b)}")
if diff:
    print("DIFFERENCES:")
    print("\n".join(diff[:80]))
    sys.exit(1)
print("IDENTICAL OUTPUT — every line matches")
