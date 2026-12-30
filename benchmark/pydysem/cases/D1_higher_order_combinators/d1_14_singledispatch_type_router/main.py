__all__ = ["entry"]
import router

def entry():
    pkt = router.DecimalMsg(30)
    return router.encode_msg(pkt)
