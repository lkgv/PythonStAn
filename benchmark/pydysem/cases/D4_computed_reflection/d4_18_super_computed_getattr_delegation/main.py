__all__ = ["entry"]
import forms

def entry():
    f = forms.SubForm()
    return f.check("tax_id", "US-9910")
