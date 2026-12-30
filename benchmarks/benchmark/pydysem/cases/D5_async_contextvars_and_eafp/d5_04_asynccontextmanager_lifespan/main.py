__all__ = ["entry"]
import asyncio
import lifespan

async def serve_once():
    async with lifespan.open_lifespan() as db:
        return await db.query_rows()

def entry():
    return asyncio.run(serve_once())
