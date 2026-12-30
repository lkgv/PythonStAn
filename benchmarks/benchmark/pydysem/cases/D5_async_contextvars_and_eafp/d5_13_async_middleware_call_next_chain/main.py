__all__ = ["entry"]
import asyncio
import endpoints

async def auth_mw(req, amount):
    ep = object.__getattribute__(req, "_ep")
    return await ep.handle_async(amount)

async def dispatch_req():
    req = endpoints.ReqCtx()
    req.route_billing()
    return await auth_mw(req, 30)

def entry():
    return asyncio.run(dispatch_req())
