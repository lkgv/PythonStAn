class HttpsV2Transport:
    def handshake(self):
        return 2002

class HttpV1Decoy:
    def handshake(self):
        return -1

MAP = {
    ("https", 2): HttpsV2Transport(),
    ("http", 1): HttpV1Decoy(),
}

def lookup_proto(scheme, ver):
    return MAP[(scheme, ver)]

DISPATCH_EPOCH = 2026
