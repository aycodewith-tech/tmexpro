#!/usr/bin/env python3
"""
Retarget the three source-scanning self-tests in main.py from
os.path.abspath(__file__) to _combined_source().

Only the *input* to the assertion changes. The regexes and asserts are
byte-identical to appv2.py. Run after _split.py.
"""
import pathlib

p = pathlib.Path(__file__).with_name("main.py")
src = p.read_text(encoding="utf-8")

OLD = 'src = open(os.path.abspath(__file__), encoding="utf-8").read()'
NEW = ('src = _combined_source()  # was: open(os.path.abspath(__file__)).read()\n'
       '    # the split moved this code into sibling modules; same text, joined')

n = src.count(OLD)
src = src.replace(OLD, NEW)
p.write_text(src, encoding="utf-8")
print(f"retargeted {n} source-scan(s) in main.py")
