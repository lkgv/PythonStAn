__all__ = ["entry"]
import asyncio
import coros

async def main_coro():
    return await coros.async_fetch_token(45)

def entry():
    return asyncio.run(main_coro())
