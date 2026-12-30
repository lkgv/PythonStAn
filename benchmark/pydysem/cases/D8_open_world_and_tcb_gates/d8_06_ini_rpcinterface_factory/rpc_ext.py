class XmlRpcServer:
    def serve_call(self):
        return 9001

class FastcgiDecoyServer:
    def serve_call(self):
        return -1

def make_xmlrpc_server():
    return XmlRpcServer()
