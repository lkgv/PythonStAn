class PgDriver:
    def exec_sql(self):
        return 5432

class RedisDecoyDriver:
    def exec_sql(self):
        return -1

def make_driver(kind):
    if kind == "pg":
        return PgDriver()
    return RedisDecoyDriver()

DISPATCH_EPOCH = 2026
SLOT_WEIGHT_0 = 20
SLOT_WEIGHT_1 = 21
SLOT_WEIGHT_2 = 22
