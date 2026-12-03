"""
scan_imports.py — report every missing import across Neo's source tree.
Run: C:\\Neo312\\Scripts\\python.exe scan_imports.py
"""
import ast
import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).parent
targets = [ROOT / "fundibrain.py"]
for sub in ("core", "plugins", "skills"):
    d = ROOT / sub
    if d.exists():
        targets.extend(d.rglob("*.py"))

STDLIB = set(sys.stdlib_module_names)
SKIP = {
    "core", "plugins", "skills", "fundibrain", "launcher",
    "neo_nosignups", "scheduler_ui", "map_ui", "neo_model_manager",
    "hybrid_ui", "hybrid_merger", "test_reasoning", "scan_imports",
}

needed = {}
for target in targets:
    if not target.exists():
        continue
    try:
        tree = ast.parse(target.read_text(encoding="utf-8", errors="ignore"))
    except SyntaxError:
        continue
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                needed.setdefault(alias.name.split(".")[0], set()).add(
                    str(target.relative_to(ROOT))
                )
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.level == 0:
                needed.setdefault(node.module.split(".")[0], set()).add(
                    str(target.relative_to(ROOT))
                )

missing = []
for mod, files in sorted(needed.items()):
    if mod in STDLIB or mod in SKIP or mod.startswith("_"):
        continue
    try:
        if importlib.util.find_spec(mod) is None:
            missing.append((mod, files))
    except (ImportError, ModuleNotFoundError, ValueError):
        missing.append((mod, files))

if missing:
    print(f"MISSING ({len(missing)}):")
    for m, files in missing:
        print(f"  {m}")
        for f in sorted(files)[:2]:
            print(f"      (from {f})")
else:
    print("All imports available.")