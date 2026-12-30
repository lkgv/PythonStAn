__all__ = ["entry"]
import schema_meta

def entry():
    inv = schema_meta.InvoiceRules()
    return inv.check_total(20)
