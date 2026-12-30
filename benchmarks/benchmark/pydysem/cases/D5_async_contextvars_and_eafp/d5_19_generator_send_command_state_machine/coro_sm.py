class LiveHandler:
    def execute(self):
        return 650

class IdleDecoyHandler:
    def execute(self):
        return -1

class DispatchCmd:
    def __init__(self, inst):
        object.__setattr__(self, "_inst", inst)

    def run(self):
        return object.__getattribute__(self, "_inst").execute()

def coro_loop():
    cmd = yield 0
    if cmd is not None:
        res = cmd.run()
        yield res
