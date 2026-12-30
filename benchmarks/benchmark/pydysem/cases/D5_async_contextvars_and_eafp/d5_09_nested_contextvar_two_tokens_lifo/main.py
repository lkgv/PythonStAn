__all__ = ["entry"]
import asyncio
import spans

async def mid_coro():
    tok1 = spans.SPAN_VAR.set(spans.TierOneSpan())
    tok2 = spans.SPAN_VAR.set(spans.TierTwoDecoy())
    spans.SPAN_VAR.reset(tok2)
    res = spans.SPAN_VAR.get().record()
    spans.SPAN_VAR.reset(tok1)
    return res

def entry():
    return asyncio.run(mid_coro())
