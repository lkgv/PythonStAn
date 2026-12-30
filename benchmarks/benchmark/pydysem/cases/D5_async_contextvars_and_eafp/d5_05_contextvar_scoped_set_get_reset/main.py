__all__ = ["entry"]
import asyncio
import auth_ctx

async def verify_in_task(code):
    v = auth_ctx.VERIFIER.get()
    return v.verify(code)

async def handle_req():
    tok = auth_ctx.VERIFIER.set(auth_ctx.MtlsVerifier())
    try:
        task = asyncio.create_task(verify_in_task(12))
        return await task
    finally:
        auth_ctx.VERIFIER.reset(tok)

def entry():
    return asyncio.run(handle_req())
