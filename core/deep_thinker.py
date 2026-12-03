from core.openr_verifier import OpenRVerifier

class DeepThinker:

    def __init__(self, llm=None):
        self.llm = llm
        self.verifier = OpenRVerifier()

    def think(self, goal, context="", depth=3):
        thoughts = []
        current = goal

        for i in range(depth):
            prompt = f"""
You are an advanced reasoning AI.
Goal: {goal}
Context: {context}
Current thought: {current}

Step {i+1}:
- Break down the goal
- Identify risks
- Suggest next action
Answer concisely.
"""
            # Generate multiple internal thoughts
            responses = []
            for _ in range(2): # Self-Consistency
                try:
                    res = self.llm.generate(prompt) if self.llm else None
                    if res: responses.append(res)
                except:
                    pass

            if not responses:
                break
            
            # Pick the best thought using OpenR verifier logic
            best_thought = self.verifier.evaluate_candidates(responses)["best_response"]
            thoughts.append(best_thought)
            current = best_thought

        return thoughts

    def decide(self, thoughts):
        if not thoughts:
            return None
        return thoughts[-1]
