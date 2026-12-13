import difflib
d = "/Users/aacellular/Downloads/TMX UI2/"
a = open(d + "ui.py.bak-20261213-013000").read().splitlines()
b = open(d + "ui.py").read().splitlines()
print("\n".join(difflib.unified_diff(a, b, "before", "after", lineterm="", n=2)))
print("--- lines:", len(a), "->", len(b))
