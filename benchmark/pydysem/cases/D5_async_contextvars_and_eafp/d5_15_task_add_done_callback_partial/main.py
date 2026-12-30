__all__ = ["entry"]
import asyncio
from functools import partial
import exporters

async def job():
    return 1

async def run_with_cb():
    sink = []
    task = asyncio.create_task(job())
    task.add_done_callback(partial(exporters.on_done, exporters.MetricsExporter, sink))
    await task
    await asyncio.sleep(0)
    return sink[0]

def entry():
    return asyncio.run(run_with_cb())
