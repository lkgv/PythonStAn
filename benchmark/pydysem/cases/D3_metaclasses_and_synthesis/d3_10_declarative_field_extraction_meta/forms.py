class FieldBase:
    pass

class EmailField(FieldBase):
    def run_clean(self, s):
        return len(s) + 50

class UnusedFaxDecoy(FieldBase):
    def run_clean(self, s):
        return -1

class FormMeta(type):
    def __new__(mcls, name, bases, ns):
        cls = super().__new__(mcls, name, bases, dict(ns))
        fields = {}
        for k, v in ns.items():
            if isinstance(v, FieldBase):
                fields[k] = v
        setattr(cls, "_field_" + "email", fields.get("email"))
        return cls

class SignupForm(metaclass=FormMeta):
    email = EmailField()

    def clean(self, raw):
        return getattr(self, "_field_" + "email").run_clean(raw)
