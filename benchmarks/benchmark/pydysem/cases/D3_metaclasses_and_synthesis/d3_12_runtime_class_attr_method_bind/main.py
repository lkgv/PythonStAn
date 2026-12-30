__all__ = ["entry"]
import client

from operator import methodcaller

def entry():
    c = client.ApiClient(30)
    return methodcaller("send", 12)(c)
