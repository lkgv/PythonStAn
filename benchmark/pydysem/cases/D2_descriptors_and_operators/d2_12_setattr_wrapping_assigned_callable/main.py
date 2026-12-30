__all__ = ["entry"]
import validated

def entry():
    box = validated.TaskBox()
    box.op = validated.core_settle
    return box.op(20)
