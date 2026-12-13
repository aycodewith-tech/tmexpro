#!/usr/bin/env python3
"""
Verify the split preserved every definition verbatim.

For each top-level class/function in appv2.py, find its source span with ast,
then confirm the same *normalised* text appears inside the UI2 modules.

Normalisation = drop comment lines and blank lines only. No code is altered,
renamed, reordered or reformatted, so any real edit would be caught.
"""
import ast, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ORIG = os.path.join(HERE, "..", "appv2.py")
MODULES = ["core.py", "tools.py", "plugins.py", "brain.py", "ui.py", "main.py"]

orig_src = open(ORIG, encoding="utf-8").read()
orig_lines = orig_src.splitlines()
tree = ast.parse(orig_src)

combined = []
for m in MODULES:
    combined.extend(open(os.path.join(HERE, m), encoding="utf-8").read().splitlines())


def norm(lines):
    return [ln.rstrip() for ln in lines
            if ln.strip() and not ln.lstrip().startswith("#")]


combined_norm = norm(combined)
joined = "\n".join(combined_norm)

missing = []
checked = 0
for node in tree.body:
    if not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        continue
    start = node.lineno
    if getattr(node, "decorator_list", None):
        start = min(d.lineno for d in node.decorator_list)
    body = norm(orig_lines[start - 1:node.end_lineno])
    if not body:
        continue
    checked += 1
    text = "\n".join(body)
    if text not in joined:
        missing.append(node.name)

print(f"definitions checked: {checked}")
if missing:
    print(f"NOT FOUND VERBATIM ({len(missing)}): {missing}")
    sys.exit(1)
print("ALL DEFINITIONS PRESERVED VERBATIM")
