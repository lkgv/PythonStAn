def route(tag):
    def dec(fn):
        fn._route = tag
        return fn
    return dec

class ServiceMeta(type):
    def __new__(mcls, name, bases, ns):
        routes = {}
        for v in ns.values():
            tag = getattr(v, "_route", None)
            if tag is not None:
                routes[tag] = v
        cls = super().__new__(mcls, name, bases, dict(ns))
        cls._routes = routes
        return cls

class BillingService(metaclass=ServiceMeta):
    @route("pay")
    def handle_pay(self, cents):
        return cents + 10

    def internal_decoy(self, cents):
        return -1

from functools import partial

class RpcRouter:
    def call(self, svc, key, arg):
        fn = svc._routes[key]
        return partial(fn, svc)(arg)
