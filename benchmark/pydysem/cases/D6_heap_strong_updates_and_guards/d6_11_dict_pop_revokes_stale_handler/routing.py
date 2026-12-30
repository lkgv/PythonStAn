class PoppedV1Decoy:
    def serve(self):
        return -1

class FallbackV2Handler:
    def serve(self):
        return 202

def make_table():
    return {"v1": PoppedV1Decoy()}

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
