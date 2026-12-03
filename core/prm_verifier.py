"""
core/prm_verifier.py

PRM (Process Reward Model) verifier — loads the Qwen2.5-1.5B LoRA adapter
trained on Kaggle, scores reasoning traces step by step.

Latency warning:
  CPU: ~5-10s per step (Qwen 1.5B at 4-bit on consumer CPU)
  GPU: ~0.1-0.2s per step
  For a 5-step trace: 25-50s on CPU. For 3 traces: 75-150s.

Do NOT use in the default reasoning path. Only use where latency is acceptable:
  - `agent --verify <query>` (opt-in, user expects to wait)
  - Offline batch scoring
  - Logging confidence for later analysis

Installation:
  1. Extract prm_adapter.zip from Kaggle to: C:\\Neo AI\\models\\prm_adapter\\
  2. Expected files inside:
       adapter_config.json
       adapter_model.safetensors
       tokenizer.json
       tokenizer_config.json
       special_tokens_map.json

Usage:
  from core.prm_verifier import get_prm_verifier
  prm = get_prm_verifier()          # lazy loads on first call, ~60-90s
  if prm is not None:
      score = prm.score_trace(problem, [step1, step2, ...])
      best_idx, scores = prm.rerank(problem, [trace1, trace2, trace3])
"""

import os
import re
import threading
from pathlib import Path
from typing import List, Optional, Tuple


ADAPTER_DIR = Path("C:/Neo AI/models/prm_adapter")
BASE_MODEL_ID = "Qwen/Qwen2.5-1.5B-Instruct"
MAX_STEPS_PER_TRACE = 12   # cap to bound latency


class PRMVerifier:
    """Wrapper around a LoRA adapter trained to score reasoning steps."""

    def __init__(self, adapter_dir: Path = ADAPTER_DIR):
        self.adapter_dir = Path(adapter_dir)
        self._model = None
        self._tokenizer = None
        self._lock = threading.Lock()
        self._load_attempted = False
        self._load_error: Optional[str] = None

    # ---- loading ----

    def _ensure_loaded(self) -> bool:
        if self._model is not None:
            return True
        if self._load_attempted:
            return False

        with self._lock:
            if self._model is not None:
                return True
            if self._load_attempted:
                return False
            self._load_attempted = True

            if not self.adapter_dir.exists():
                self._load_error = f"adapter dir missing: {self.adapter_dir}"
                print(f"[PRM] {self._load_error}")
                return False

            adapter_cfg = self.adapter_dir / "adapter_config.json"
            if not adapter_cfg.exists():
                self._load_error = f"adapter_config.json missing in {self.adapter_dir}"
                print(f"[PRM] {self._load_error}")
                return False

            try:
                import torch
                from transformers import AutoTokenizer, AutoModelForCausalLM
                from peft import PeftModel

                print(f"[PRM] Loading base {BASE_MODEL_ID} (this takes ~60-90s on CPU)...")
                tokenizer = AutoTokenizer.from_pretrained(
                    str(self.adapter_dir), local_files_only=False,
                )
                if tokenizer.pad_token is None:
                    tokenizer.pad_token = tokenizer.eos_token

                # Load base in fp32 (CPU) or fp16 (GPU)
                use_gpu = torch.cuda.is_available()
                dtype = torch.float16 if use_gpu else torch.float32
                base = AutoModelForCausalLM.from_pretrained(
                    BASE_MODEL_ID,
                    torch_dtype=dtype,
                    device_map="auto" if use_gpu else "cpu",
                    trust_remote_code=True,
                )
                model = PeftModel.from_pretrained(base, str(self.adapter_dir))
                model.eval()

                self._model = model
                self._tokenizer = tokenizer
                self._device = "cuda" if use_gpu else "cpu"
                print(f"[PRM] Ready on {self._device}")
                return True

            except Exception as e:
                self._load_error = f"{type(e).__name__}: {e}"
                print(f"[PRM] Load failed: {self._load_error}")
                return False

    # ---- scoring ----

    def score_step(self, problem: str, prefix: str, step: str) -> float:
        """Return P(step is correct) in [0, 1]. 5-10s per call on CPU."""
        if not self._ensure_loaded():
            return 0.5  # neutral on failure

        import torch

        prompt = (
            f"Problem: {problem}\n\n"
            f"Solution so far:\n{prefix if prefix else '(none)'}\n\n"
            f"Step 1: {step}\n\n"
            f"Is this step correct? Reply with just + (correct) or - (incorrect).\n"
            f"Answer:"
        )
        ids = self._tokenizer(prompt, return_tensors="pt").to(self._device)
        with torch.no_grad():
            logits = self._model(**ids).logits[0, -1]

        plus_id = self._tokenizer.encode(" +", add_special_tokens=False)[-1]
        minus_id = self._tokenizer.encode(" -", add_special_tokens=False)[-1]
        p_plus = torch.exp(logits[plus_id]).item()
        p_minus = torch.exp(logits[minus_id]).item()
        denom = p_plus + p_minus
        return p_plus / denom if denom > 0 else 0.5

    def score_trace(
        self,
        problem: str,
        steps: List[str],
        aggregation: str = "min",
    ) -> float:
        """
        Aggregate per-step scores into a trace score.

        aggregation:
          - "min"  : worst step (defensive, catches single-error traces) ← recommended
          - "mean" : average
          - "last" : only the final step
          - "all"  : returns nothing, use score_trace_detailed() instead
        """
        if not steps:
            return 0.5
        steps = steps[:MAX_STEPS_PER_TRACE]

        scores = []
        for i, step in enumerate(steps):
            prefix = "\n".join(f"Step {k+1}: {steps[k]}" for k in range(i))
            scores.append(self.score_step(problem, prefix, step))

        if aggregation == "min":
            return min(scores)
        if aggregation == "mean":
            return sum(scores) / len(scores)
        if aggregation == "last":
            return scores[-1]
        return min(scores)

    def score_trace_detailed(
        self, problem: str, steps: List[str],
    ) -> dict:
        """Return per-step scores plus aggregate. Useful for debugging."""
        steps = steps[:MAX_STEPS_PER_TRACE]
        per_step = []
        for i, step in enumerate(steps):
            prefix = "\n".join(f"Step {k+1}: {steps[k]}" for k in range(i))
            per_step.append(self.score_step(problem, prefix, step))
        if not per_step:
            return {"steps": [], "min": 0.5, "mean": 0.5, "last": 0.5}
        return {
            "steps": per_step,
            "min": min(per_step),
            "mean": sum(per_step) / len(per_step),
            "last": per_step[-1],
        }

    def rerank(
        self,
        problem: str,
        traces: List[str],
        aggregation: str = "min",
    ) -> Tuple[int, List[float]]:
        """
        Score each trace and return (best_index, all_scores).
        Uses aggregation="min" by default (most robust to single errors).
        """
        if not traces:
            return 0, []
        scores = [
            self.score_trace(problem, _split_steps(t), aggregation=aggregation)
            for t in traces
        ]
        best = max(range(len(scores)), key=lambda i: scores[i])
        return best, scores


def _split_steps(text: str) -> List[str]:
    """Same step-splitting rule as gen_prm_data.py so training and inference match."""
    if not text:
        return []
    parts = re.split(r"\n\n+|\nStep \d+:", text)
    return [p.strip() for p in parts if p.strip() and len(p.strip()) > 20]


# ---- singleton ----

_prm_instance: Optional[PRMVerifier] = None
_prm_lock = threading.Lock()


def get_prm_verifier(adapter_dir: Path = ADAPTER_DIR) -> Optional[PRMVerifier]:
    """
    Return a lazy-loaded singleton PRMVerifier.
    Returns None if the adapter directory doesn't exist (safe no-op).
    """
    global _prm_instance
    if _prm_instance is not None:
        return _prm_instance

    with _prm_lock:
        if _prm_instance is not None:
            return _prm_instance
        if not Path(adapter_dir).exists():
            print(f"[PRM] adapter not installed at {adapter_dir} — PRM disabled")
            _prm_instance = False   # type: ignore
            return None
        _prm_instance = PRMVerifier(adapter_dir)
        return _prm_instance