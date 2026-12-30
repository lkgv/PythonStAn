__all__ = ["entry"]
import asyncio
from functools import partial
import chunk_codecs

async def offload():
    loop = asyncio.get_running_loop()
    job = partial(chunk_codecs.compress_chunk, chunk_codecs.ZstdCodec)
    return await loop.run_in_executor(None, job, b"frame_data")

def entry():
    return asyncio.run(offload())
