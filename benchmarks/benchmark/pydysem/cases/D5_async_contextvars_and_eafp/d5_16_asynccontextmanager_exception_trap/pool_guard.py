from contextlib import asynccontextmanager

class DisconnectError(Exception):
    pass

class BrokenPoolRecycler:
    def recover(self, out):
        out.append(505)

class FatalCrashDecoy:
    def recover(self, out):
        out.append(-1)

@asynccontextmanager
async def lifespan_guard(out, recycler):
    try:
        yield out
    except DisconnectError:
        recycler.recover(out)
    except ValueError:
        FatalCrashDecoy().recover(out)
