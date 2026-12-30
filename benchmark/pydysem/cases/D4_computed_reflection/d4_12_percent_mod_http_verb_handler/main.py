__all__ = ["entry"]
import http_ext

from operator import methodcaller

def serve_req(srv, verb, body_len):
    mname = "handle_%s" % verb.strip().upper()
    return methodcaller(mname, body_len)(srv)

def entry():
    return serve_req(http_ext.HttpHandler(), " patch ", 16)
