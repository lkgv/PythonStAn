__all__ = ["entry"]
import factory

def run_pg():
    drv = factory.make_driver("pg")
    return drv.exec_sql()

def entry():
    return run_pg()
