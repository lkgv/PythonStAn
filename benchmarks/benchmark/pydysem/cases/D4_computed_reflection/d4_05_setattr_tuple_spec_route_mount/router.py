class CommandBus:
    pass

def handle_sync(payload):
    return payload * 3

def handle_purge_decoy(payload):
    return -1

def mount_commands(bus):
    specs = [("SYNC", handle_sync), ("PURGE", handle_purge_decoy)]
    for raw_name, fn in specs:
        setattr(bus, "do_" + raw_name.lower(), fn)

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
GUARD_MASK_3 = 13
