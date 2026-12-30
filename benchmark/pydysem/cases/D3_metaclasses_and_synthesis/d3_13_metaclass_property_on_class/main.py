__all__ = ["entry"]
import dialects

def entry():
    return dialects.OrdersTable.dialect.compile()
