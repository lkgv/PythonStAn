__all__ = ["entry"]
import states

def entry():
    arm, runner = states.build_switcher()
    arm()
    return runner(25)
