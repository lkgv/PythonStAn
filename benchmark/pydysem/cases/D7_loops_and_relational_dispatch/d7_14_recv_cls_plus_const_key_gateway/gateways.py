class PgWriteCompiler:
    def emit(self):
        return 501

class PgReadDecoy:
    def emit(self):
        return -1

class MySqlWriteDecoy:
    def emit(self):
        return -2

class BaseGateway:
    def pick(self, op_key):
        return self._table[op_key]

class PgGateway(BaseGateway):
    _table = {"write": PgWriteCompiler(), "read": PgReadDecoy()}

class MySqlGateway(BaseGateway):
    _table = {"write": MySqlWriteDecoy(), "read": PgReadDecoy()}
