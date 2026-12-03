from core.openr_verifier import OpenRVerifier

class Critic:

    def __init__(self, brain):
        self.brain = brain
        self.verifier = OpenRVerifier()

    def validate(self, query, answers):
        if not answers:
            return None
            
        if isinstance(answers, str):
            answers = [answers]

        # Use OpenR Majority Voting to find the most consistent answer
        result = self.verifier.evaluate_candidates(answers)
        return result["best_response"]
