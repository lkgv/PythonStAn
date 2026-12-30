class EuQuicEndpoint:
    def open(self):
        return 4430

class UsQuicDecoy:
    def open(self):
        return -1

class EuTcpDecoy:
    def open(self):
        return -2

TABLE = {
    "eu": {"quic": EuQuicEndpoint(), "tcp": EuTcpDecoy()},
    "us": {"quic": UsQuicDecoy(), "tcp": EuTcpDecoy()},
}

def select_region(region):
    return TABLE[region]

def resolve_ep(region, proto):
    sub = select_region(region)
    return sub[proto]
