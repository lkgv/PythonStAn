__all__ = ["entry"]
import clauses

def entry():
    qm = clauses.QueryModel()
    return qm.where_id(9)
