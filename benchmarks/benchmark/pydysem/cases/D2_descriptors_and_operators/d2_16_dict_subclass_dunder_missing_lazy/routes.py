class LazyQuotaHandler:
    def run(self, req_cost):
        return req_cost + 40

class StaticDecoyHandler:
    def run(self, req_cost):
        return -1

class RouteTable(dict):
    def __missing__(self, key):
        h = LazyQuotaHandler()
        self[key] = h
        return h
