__all__ = ["entry"]
import locator

def billing_flow(amount):
    svc = locator.resolve("billing")
    return svc.charge(amount)

def entry():
    _ = locator.resolve("mailer")
    return billing_flow(50)
