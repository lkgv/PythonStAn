__all__ = ["entry"]
import asyncio
from contextvars import copy_context
import workers

async def go():
    tok = workers.SIGNER.set(workers.EdSigner())
    try:
        return await asyncio.to_thread(copy_context().run, workers.work, 10)
    finally:
        workers.SIGNER.reset(tok)

def entry():
    return asyncio.run(go())
