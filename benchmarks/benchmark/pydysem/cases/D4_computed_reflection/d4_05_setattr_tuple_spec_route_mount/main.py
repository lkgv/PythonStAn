__all__ = ["entry"]
import router

def entry():
    bus = router.CommandBus()
    router.mount_commands(bus)
    return bus.do_sync(14)
