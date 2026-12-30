__all__ = ["entry"]
import slots

def entry():
    form = slots.CheckoutForm()
    return form.charge_stripe(81)
