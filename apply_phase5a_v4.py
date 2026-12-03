"""
apply_phase5a_v4.py — fix deprecated judge models.

1. Groq judge: llama-3.1-8b-instant -> openai/gpt-oss-20b (2026-08-16 deprecation)
2. Groq reader: fall back to message.reasoning if content is empty
3. OpenRouter judge: gemini-2.5-flash-preview:free -> gemini-2.0-flash-exp:free
4. Groq max_tokens: 100 -> 300 (reasoning models need headroom)

Run from C:\\Neo AI: C:\\Neo312\\Scripts\\python.exe apply_phase5a_v4.py
"""

import ast
import pathlib
import re
import shutil
import time

AV = pathlib.Path.cwd() / "core" / "answer_verifiers.py"
if not AV.exists():
    print(f"ERROR: {AV} not found. Run from C:\\Neo AI\\")
    raise SystemExit(1)

src = AV.read_text(encoding="utf-8")
ts = int(time.time())

changes = []

# 1. Groq model ID
if '"llama-3.1-8b-instant"' in src:
    src = src.replace('"llama-3.1-8b-instant"', '"openai/gpt-oss-20b"')
    changes.append("groq model -> openai/gpt-oss-20b")
elif '"openai/gpt-oss-20b"' in src:
    changes.append("groq model already gpt-oss-20b")

# 2. Groq reader: reasoning fallback
old_read = 'return r.json()["choices"][0]["message"].get("content", "")'
new_read = (
    'msg = r.json()["choices"][0]["message"]\n'
    '                    content = (msg.get("content") or "").strip()\n'
    '                    if not content:\n'
    '                        content = (msg.get("reasoning") or "").strip()\n'
    '                    return content'
)
if old_read in src:
    # Preserve indentation from the line itself
    m = re.search(r'([ \t]+)return r\.json\(\)\["choices"\]\[0\]\["message"\]\.get\("content", ""\)', src)
    if m:
        indent = m.group(1)
        # Build replacement with matching indent for continuation lines
        new_read_indented = new_read.replace('\n                    ', '\n' + indent)
        src = src.replace(m.group(0), indent + new_read_indented, 1)
        changes.append("groq reader falls back to reasoning field")

# 3. OpenRouter model ID
if '"google/gemini-2.5-flash-preview:free"' in src:
    src = src.replace(
        '"google/gemini-2.5-flash-preview:free"',
        '"google/gemini-2.0-flash-exp:free"',
    )
    changes.append("openrouter model -> google/gemini-2.0-flash-exp:free")
elif '"google/gemini-2.0-flash-exp:free"' in src:
    changes.append("openrouter model already gemini-2.0-flash-exp:free")

# 4. Groq max_tokens 100 -> 300 (only inside _call_groq)
groq_fn_start = src.find("async def _call_groq(")
if groq_fn_start >= 0:
    groq_fn_end = src.find("\n    async def", groq_fn_start + 1)
    if groq_fn_end < 0:
        groq_fn_end = len(src)
    groq_body = src[groq_fn_start:groq_fn_end]
    if '"max_tokens": 100' in groq_body:
        new_groq_body = groq_body.replace('"max_tokens": 100', '"max_tokens": 300', 1)
        src = src[:groq_fn_start] + new_groq_body + src[groq_fn_end:]
        changes.append("groq max_tokens 100 -> 300")

if not changes:
    print("No changes made — file may already be on v4 or drifted.")
    raise SystemExit(0)

try:
    ast.parse(src)
except SyntaxError as e:
    print(f"ERROR: line {e.lineno}: {e.text!r}")
    print("File NOT modified.")
    raise SystemExit(1)

backup = AV.parent / (AV.name + f".bak_phase5a_v4_{ts}")
shutil.copy2(AV, backup)
AV.write_text(src, encoding="utf-8")

print("=== Phase 5a v4 applied ===")
for c in changes:
    print(f"  ✓ {c}")
print(f"Backup: {backup.name}")