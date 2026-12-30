__all__ = ["entry"]
import hook_client

def entry():
    c = hook_client.Client()
    c.arm_signed()
    return c.dispatch(12)
