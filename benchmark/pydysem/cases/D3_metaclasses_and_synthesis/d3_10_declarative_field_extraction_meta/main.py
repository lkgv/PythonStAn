__all__ = ["entry"]
import forms

def entry():
    f = forms.SignupForm()
    return f.clean("a@b.co")
