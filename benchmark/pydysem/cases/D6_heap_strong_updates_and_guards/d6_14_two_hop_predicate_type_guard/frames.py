class MtlsFrame:
    tag = "mtls"
    def open_payload(self):
        return 740

class PlainFrameDecoy:
    tag = "plain"
    def open_payload(self):
        return -1

def is_valid_mtls_frame(f):
    return isinstance(f, MtlsFrame) and f.tag == "mtls"
