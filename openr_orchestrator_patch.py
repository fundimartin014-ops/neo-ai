import logging
from core.openr_verifier import OpenRVerifier

logger = logging.getLogger(__name__)

class OpenRReasoningOrchestrator:
    """
    Wraps Neo's existing LLM Router with OpenR Self-Consistency.
    """
    def __init__(self, llm_router, num_samples=3):
        self.llm_router = llm_router
        self.verifier = OpenRVerifier()
        self.num_samples = num_samples

    def execute(self, prompt, complexity="high"):
        if complexity == "high":
            logger.info(f"[OpenR] Running Self-Consistency ({self.num_samples} samples)...")
            raw_responses = []
            
            # 1. Generate multiple candidates via the LLM Router
            for _ in range(self.num_samples):
                try:
                    # We call the router. If your router has a specific method like .generate() or .chat(), change it here.
                    res = self.llm_router.generate(prompt) 
                    raw_responses.append(res)
                except Exception as e:
                    logger.error(f"[OpenR] Sample failed: {e}")
            
            if not raw_responses:
                return "I encountered an error while thinking."

            # 2. Use OpenR to select the best one
            result = self.verifier.evaluate_candidates(raw_responses)
            logger.info(f"[OpenR] Selected best answer using {result['strategy_used']}")
            
            return result["best_response"]
        else:
            # Fast mode for simple queries
            return self.llm_router.generate(prompt)

# ---------------------------------------------------------
# INSTRUCTIONS TO WIRE THIS:
# ---------------------------------------------------------
# 1. Open your main Orchestrator file: $orchestratorPath
# 2. Find where you initialize your LLM (e.g., self.llm = ...)
# 3. Add these lines:
#
#    from openr_orchestrator_patch import OpenRReasoningOrchestrator
#    self.reasoning_engine = OpenRReasoningOrchestrator(llm_router=self.llm)
#
# 4. Find your main chat processing function (e.g., def process_input(query):)
# 5. Replace your single LLM call with:
#
#    response = self.reasoning_engine.execute(query, complexity="high")
#
# ---------------------------------------------------------
