__all__ = ["entry"]
import faults

def entry():
    try:
        raise faults.TimeoutFault("slow")
    except KeyError:
        return faults.handle_key_err_decoy()
    except faults.TimeoutFault:
        return faults.handle_timeout_retry()
