__all__ = ["entry"]
import rpc_scan

def entry():
    svc = rpc_scan.BillingService()
    router = rpc_scan.RpcRouter()
    return router.call(svc, "pay", 90)
