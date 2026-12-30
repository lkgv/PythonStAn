class PostgresDialect:
    def compile(self):
        return 901

class OracleDecoyDialect:
    def compile(self):
        return -1

class TableMeta(type):
    @property
    def dialect(cls):
        return PostgresDialect()

class OrdersTable(metaclass=TableMeta):
    pass

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
