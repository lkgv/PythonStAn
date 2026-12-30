__all__ = ["entry"]
import buckets_mod

def fire_auth(buckets):
    cb = buckets["auth"][0]
    return cb(30)

def entry():
    return fire_auth(buckets_mod.build_buckets())
