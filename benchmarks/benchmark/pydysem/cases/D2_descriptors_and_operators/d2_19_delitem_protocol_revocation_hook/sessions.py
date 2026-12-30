class RevokeHook:
    def notify(self, key, log):
        log.append(len(key) + 30)

class NoopKeepDecoy:
    def notify(self, key, log):
        log.append(-1)

class SessionStore:
    def __init__(self, hook):
        self.audit = []
        object.__setattr__(self, "_hook", hook)

    def __delitem__(self, key):
        object.__getattribute__(self, "_hook").notify(key, self.audit)

SUITE_EPOCH = 2026
