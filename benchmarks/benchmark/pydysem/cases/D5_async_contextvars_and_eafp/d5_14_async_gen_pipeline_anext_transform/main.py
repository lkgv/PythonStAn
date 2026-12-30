__all__ = ["entry"]
import asyncio
import rows

async def consume_one():
    stream = rows.row_stream(rows.ParquetRow)
    first = await anext(stream)
    return first.to_dict()

def entry():
    return asyncio.run(consume_one())
