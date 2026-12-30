class AsyncTransport:
    pass

class AsyncUvicornTransport(AsyncTransport):
    def send(self):
        return 816

class SyncWsgiDecoy:
    def send(self):
        return -1
