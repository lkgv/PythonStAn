class FaultRecorder:
    def record(self, buf):
        buf.append(707)

class FatalUnhandledDecoy:
    def record(self, buf):
        buf.append(-1)

class FaultShield:
    def __init__(self, buf, rec):
        self.buf = buf
        object.__setattr__(self, "_rec", rec)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None and issubclass(exc_type, KeyError):
            object.__getattribute__(self, "_rec").record(self.buf)
            return True
        FatalUnhandledDecoy().record(self.buf)
        return False
