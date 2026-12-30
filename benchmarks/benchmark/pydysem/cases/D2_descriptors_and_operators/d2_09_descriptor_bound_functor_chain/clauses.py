class PgClauseCompiler:
    def compile(self, row_id):
        return row_id * 10

class MockClauseDecoy:
    def compile(self, row_id):
        return -1

class BoundClause:
    def __init__(self, compiler):
        self.compiler = compiler

    def __call__(self, row_id):
        return self.compiler.compile(row_id)

class ClauseDesc:
    def __init__(self, compiler_cls):
        self.compiler_cls = compiler_cls

    def __get__(self, inst, owner=None):
        return BoundClause(self.compiler_cls())

class QueryModel:
    where_id = ClauseDesc(PgClauseCompiler)
