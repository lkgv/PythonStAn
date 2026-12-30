class BillingEndpoint:
    async def handle_async(self, amount):
        return amount + 70

class AdminDecoyEndpoint:
    async def handle_async(self, amount):
        return -1

class ReqCtx:
    def __init__(self):
        object.__setattr__(self, "_ep", AdminDecoyEndpoint())

    def route_billing(self):
        object.__setattr__(self, "_ep", BillingEndpoint())
