class MetricsExporter:
    def flush(self, sink):
        sink.append(888)

class AlertDecoyExporter:
    def flush(self, sink):
        sink.append(-1)

def on_done(exporter_cls, sink, fut):
    exporter_cls().flush(sink)
