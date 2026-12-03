import json
from core.openr_verifier import OpenRVerifier

class ReasoningPlanner:

    def __init__(self, llm):
        self.llm = llm
        self.verifier = OpenRVerifier()

    def create_plan(self, goal, num_candidates=3):
        prompt = f"""
You are an AI planner.
Break this goal into clear steps.
Each step should include:
- action
- tool (if needed)

Goal: {goal}

Return STRICTLY a JSON list like:
[
  {{"step": "...", "tool": "..."}}
]
"""
        raw_responses = []
        for _ in range(num_candidates):
            try:
                response = self.llm.generate(prompt)
                raw_responses.append(response)
            except Exception as e:
                pass
        
        if not raw_responses:
            return [{"step": goal, "tool": None}]

        # Use OpenR logic to select best plan
        best_result = self.verifier.evaluate_candidates(raw_responses)
        best_plan_str = best_result["best_response"]

        # Safe JSON extraction (removes markdown formatting)
        try:
            start = best_plan_str.find('[')
            end = best_plan_str.rfind(']') + 1
            if start != -1 and end != 0:
                clean_json = best_plan_str[start:end]
                return json.loads(clean_json)
        except Exception:
            pass

        return [{"step": goal, "tool": None}]
