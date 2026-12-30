__all__ = ["entry"]
import coro_sm

def entry():
    worker = coro_sm.coro_loop()
    next(worker)
    return worker.send(coro_sm.DispatchCmd(coro_sm.LiveHandler()))
