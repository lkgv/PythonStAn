__all__ = ["entry"]
import asyncio
from contextlib import AsyncExitStack
import shields

async def run_tx():
    log = []
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(shields.AsyncShield(log, shields.RollbackCompensator()))
        raise shields.TxAbort("abort")
    return log[0]

def entry():
    return asyncio.run(run_tx())
