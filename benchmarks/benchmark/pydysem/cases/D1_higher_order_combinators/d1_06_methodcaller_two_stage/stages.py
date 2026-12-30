class TrimStage:
    def run_step(self, text):
        return text.strip()

class HashStage:
    def run_step(self, text):
        return len(text) * 17

class DeadStage:
    def run_step(self, text):
        return -99

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
