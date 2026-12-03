"""
core/reasoning_task.py

Single source of truth for "does this query need the ReAct + OpenR path?"
Both launcher.py and core/orchestrator.py import from here so their veto
lists cannot drift out of sync.
"""

# Patterns that mark a query as requiring reasoning / OpenR self-consistency
# instead of a fast skill lookup or NeoToolPlugin template.
_REASONING_MARKERS = (
    # Riddles / word problems
    "riddle", "how many", "how much", "all but", "left alive",
    "if a farmer", "if a man", "if a woman", "if a shepherd",
    "which is more", "which weighs more",

    # Quantity word-problem shapes
    "machines", "widgets", "workers", "how long would",
    "how long does", "how long will", "minutes to",
    "hours to", "days to", "if it takes",

    # Explanation / comparison
    "explain", "why does", "why is", "why do", "why are",
    "difference between", "how does", "how do", "how can",

    # Math / algebra
    "integrate", "differentiate", "solve for", "simplify",
    "factor", "derivative", "integral", "equation", "polynomial",

    # Logic / proof
    "prove", "theorem", "lemma", "contradiction", "implies",
    "prove that", "show that",
)


def is_reasoning_task(text: str) -> bool:
    """Return True if `text` needs the reasoning pipeline (OpenR, 3 samples)."""
    if not text:
        return False
    low = text.lower()
    return any(marker in low for marker in _REASONING_MARKERS)