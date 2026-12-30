__all__ = ["entry"]
import sinks

@sinks.add_offset(7)
@sinks.with_sink(sinks.TraceSink)
def wrapped_api(sink, x):
    return sink.record(x)

def entry():
    return wrapped_api(10)
