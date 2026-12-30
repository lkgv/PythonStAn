__all__ = ["entry"]
import hooks

def entry():
    box = hooks.HookBox()
    setattr(box, "hook", hooks.run_live)
    return box.hook(9)
