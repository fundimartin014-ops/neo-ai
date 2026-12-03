import pathlib
import time

p = pathlib.Path(r"C:\Neo AI\fundibrain.py")
src = p.read_text(encoding="utf-8")

old = 'db_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "brain.db")'
new = 'db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "brain.db")'

if new in src:
    print("already patched")
    raise SystemExit(0)

if old not in src:
    print("ERROR: expected line not found")
    for i, line in enumerate(src.split("\n"), 1):
        if "brain.db" in line and "db_path" in line:
            print(f"  line {i}: {line!r}")
    raise SystemExit(1)

backup = p.with_suffix(p.suffix + f".bak_db_{int(time.time())}")
backup.write_text(src, encoding="utf-8")
print(f"backup: {backup.name}")

p.write_text(src.replace(old, new, 1), encoding="utf-8")
print("patched fundibrain.py")