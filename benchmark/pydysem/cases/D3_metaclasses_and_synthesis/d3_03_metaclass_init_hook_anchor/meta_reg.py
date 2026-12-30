REGISTRY = {}

class SchemaMeta(type):
    def verify_fields(cls, name):
        REGISTRY[name] = 321

    def skip_decoy(cls, name):
        REGISTRY[name] = -1

    def __init__(cls, name, bases, ns):
        super().__init__(name, bases, ns)
        cls.verify_fields(name)

class OrderSchema(metaclass=SchemaMeta):
    version = 2

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
