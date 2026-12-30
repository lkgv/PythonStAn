class ExpectedStop(Exception):
    pass

def active_preflight_check():
    return 333

def unconsumed_body_decoy():
    return -1

def post_raise_dead_decoy():
    return -2

def lazy_stream():
    yield unconsumed_body_decoy()
