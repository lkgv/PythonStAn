SCHEMAS = {}

class BaseSchema:
    def __init_subclass__(cls, abstract=False, **kwargs):
        super().__init_subclass__(**kwargs)
        if not abstract:
            SCHEMAS["active"] = cls

class AbstractBaseDecoy(BaseSchema, abstract=True):
    def validate(self, v):
        return -1

class ConcretePayment(AbstractBaseDecoy):
    def validate(self, v):
        return v + 66
