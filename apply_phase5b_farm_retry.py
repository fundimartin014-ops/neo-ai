import ast, pathlib, re, shutil, time
TARGET = pathlib.Path.cwd() / "core" / "plugins" / "farm_scheduler_plugin.py"
if not TARGET.exists():
    print(f"ERROR: {TARGET} not found"); raise SystemExit(1)
src = TARGET.read_text(encoding="utf-8")
# Look for the retry-on-failure sleep, typically `time.sleep(60)` right after
# a "brief failed; retry on next tick" log line.
patterns = [
    (r'(brief failed[^\n]*\n[^\n]*\n[^\n]*?)time\.sleep\(60\)',
     r'\1time.sleep(3600)  # was 60s, 60-min backoff'),
    (r'(retry on next tick[^\n]*\n[^\n]*\n[^\n]*?)time\.sleep\(60\)',
     r'\1time.sleep(3600)'),
]
changed = False
for pat, repl in patterns:
    if re.search(pat, src):
        src = re.sub(pat, repl, src)
        changed = True
        break
if not changed:
    print("Could not auto-locate retry sleep — manual patch needed")
    for i, line in enumerate(src.split("\n"), 1):
        if "sleep" in line or "60" in line:
            print(f"  line {i}: {line!r}")
    raise SystemExit(1)
try: ast.parse(src)
except SyntaxError as e:
    print(f"ERROR: {e}"); raise SystemExit(1)
backup = TARGET.parent / (TARGET.name + f".bak_{int(time.time())}")
shutil.copy2(TARGET, backup)
TARGET.write_text(src, encoding="utf-8")
print(f"Patched, backup: {backup.name}")
