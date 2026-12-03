from core.reasoning_task import is_reasoning_task as r

cases = [
    ("If a farmer has 17 sheep and all but 9 die, how many are left?", True),
    ("If it takes 5 machines 5 minutes to make 5 widgets, how long would it take 100 machines to make 100 widgets?", True),
    ("explain the difference between mitosis and meiosis", True),
    ("what is the weather today", False),
    ("what's 2+2", False),
]

for q, expected in cases:
    got = r(q)
    status = "OK" if got == expected else "FAIL"
    print(f"{status}  expected={expected}  got={got}  query={q[:60]!r}")