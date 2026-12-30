__all__ = ["entry"]
import log_ctx

def audit_cold(code):
    sink = log_ctx.LOG_VAR.get()
    return sink.write(code)

def entry():
    return audit_cold(40)
