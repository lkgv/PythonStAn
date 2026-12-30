__all__ = ["entry"]
import phases

def run_phase(reg, phase, val):
    slot = "hook_" + phase.lower()
    setattr(reg, slot, phases.default_stub_decoy)
    setattr(reg, slot, phases.live_capture_hook)
    return getattr(reg, slot)(val)

def entry():
    return run_phase(phases.PhaseRegistry(), "COLLECT", 18)
