__all__ = ["entry"]
import asyncio
import pool_guard

async def run_session():
    out = []
    async with pool_guard.lifespan_guard(out, pool_guard.BrokenPoolRecycler()):
        raise pool_guard.DisconnectError("eof")
    return out[0]

def entry():
    return asyncio.run(run_session())
