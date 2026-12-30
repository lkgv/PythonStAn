__all__ = ["entry"]
import asyncio
import probes

async def fanout():
    active = (probes.DnsProbe(), probes.TlsProbe())
    vals = await asyncio.gather(*(probes.run_probe(p) for p in active))
    return vals[0] + vals[1]

def entry():
    return asyncio.run(fanout())
