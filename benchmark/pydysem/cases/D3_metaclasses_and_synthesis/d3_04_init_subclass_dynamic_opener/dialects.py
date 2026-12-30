class BaseEngine:
    def __init_subclass__(cls, tag="", **kwargs):
        super().__init_subclass__(**kwargs)
        if tag:
            setattr(BaseEngine, "open_" + tag, cls)

class PgEngine(BaseEngine, tag="pg"):
    def query(self):
        return 5432

class MySqlDecoyEngine(BaseEngine, tag="mysql"):
    def query(self):
        return -1

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
STEP_FACTOR_4 = 6
