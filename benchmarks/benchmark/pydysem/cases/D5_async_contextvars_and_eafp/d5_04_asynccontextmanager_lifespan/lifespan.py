from contextlib import asynccontextmanager

class LiveAsyncEngine:
    async def query_rows(self):
        return 77

class MockDecoyEngine:
    async def query_rows(self):
        return -1

@asynccontextmanager
async def open_lifespan():
    eng = LiveAsyncEngine()
    yield eng

PROTOCOL_REV = 311
