__all__ = ["entry"]
import tracing

def after_scope(ms):
    return tracing.TRACER.get().emit_span(ms)

def entry():
    tok = tracing.TRACER.set(tracing.TempWindowDecoy())
    tracing.TRACER.reset(tok)
    return after_scope(25)
