import ast, pathlib, shutil, time

TARGET = pathlib.Path("core/openr_verifier.py")
src = TARGET.read_text(encoding="utf-8")

if "HybridVerifier" in src:
    print("already patched")
    raise SystemExit(0)

# Match the 12-space clustering block. Everything inside, no module-level import.
old_cluster = (
    "            clusters = []\n"
    "            for i, ans_i in enumerate(extracted):\n"
    "                placed = False\n"
    "                for c in clusters:\n"
    "                    if self._math_equal(ans_i, c[\"rep\"]):\n"
    "                        c[\"idx\"].append(i)\n"
    "                        placed = True\n"
    "                        break\n"
    "                if not placed:\n"
    "                    clusters.append({\"rep\": ans_i, \"idx\": [i]})\n"
    "            clusters.sort(key=lambda c: (-len(c[\"idx\"]), c[\"idx\"][0]))\n"
    "            best_idx = clusters[0][\"idx\"][0]\n"
    "            strategy = (\n"
    "                \"SYMBOLIC_MAJORITY_VOTE\"\n"
    "                if self._grader_available\n"
    "                else \"MAJORITY_VOTE\"\n"
    "            )\n"
)

# New block: lazy import + HybridVerifier dispatch, same 12-space level.
new_cluster = (
    "            # Phase 4b: lazy import + HybridVerifier dispatch\n"
    "            try:\n"
    "                from core.answer_verifiers import (\n"
    "                    MathVerifier as _MV,\n"
    "                    ProseVerifier as _PV,\n"
    "                    HybridVerifier as _HV,\n"
    "                )\n"
    "            except Exception as _e:\n"
    "                _MV = _PV = _HV = None\n"
    "                print(f\"[OpenR] answer_verifiers import failed: {_e}\")\n"
    "\n"
    "            if _HV is not None:\n"
    "                _hv = _HV(_MV(self._math_equal_fn), _PV(), self.extract_final_answer)\n"
    "                clusters = _hv.cluster(raw_responses)\n"
    "                clusters.sort(key=lambda c: (-len(c[\"idx\"]), c[\"idx\"][0]))\n"
    "                best_idx = clusters[0][\"idx\"][0]\n"
    "                strategy = _hv.name_for(raw_responses)\n"
    "            else:\n"
    "                clusters = []\n"
    "                for i, ans_i in enumerate(extracted):\n"
    "                    placed = False\n"
    "                    for c in clusters:\n"
    "                        if self._math_equal(ans_i, c[\"rep\"]):\n"
    "                            c[\"idx\"].append(i)\n"
    "                            placed = True\n"
    "                            break\n"
    "                    if not placed:\n"
    "                        clusters.append({\"rep\": ans_i, \"idx\": [i]})\n"
    "                clusters.sort(key=lambda c: (-len(c[\"idx\"]), c[\"idx\"][0]))\n"
    "                best_idx = clusters[0][\"idx\"][0]\n"
    "                strategy = (\n"
    "                    \"SYMBOLIC_MAJORITY_VOTE\"\n"
    "                    if self._grader_available\n"
    "                    else \"MAJORITY_VOTE\"\n"
    "                )\n"
)

if old_cluster not in src:
    print("ERROR: clustering anchor still not found")
    idx = src.find("clusters = []")
    if idx >= 0:
        start = src.rfind("\n", 0, idx) + 1
        print("--- actual block starting at 'clusters = []' ---")
        for ln in src[start:start + 800].split("\n")[:30]:
            print(repr(ln))
    raise SystemExit(1)

new_src = src.replace(old_cluster, new_cluster, 1)

try:
    ast.parse(new_src)
except SyntaxError as e:
    print(f"break at line {e.lineno}: {e.text!r}")
    print("file NOT modified")
    raise SystemExit(1)

backup = TARGET.with_suffix(TARGET.suffix + f".bak_phase4b_{int(time.time())}")
shutil.copy2(TARGET, backup)
TARGET.write_text(new_src, encoding="utf-8")
print(f"patched core/openr_verifier.py (backup: {backup.name})")