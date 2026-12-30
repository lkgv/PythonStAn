class HttpGw:
    def serve(self):
        return 8080

class GrpcDecoyGw:
    def serve(self):
        return -1

class Factory:
    @classmethod
    def build(cls):
        return HttpGw()
