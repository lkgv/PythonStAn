class Ed25519Signer:
    def sign(self, v):
        return v + 900

class HmacLegacyDecoy:
    def sign(self, v):
        return -1

SIGNERS = {"strict": Ed25519Signer(), "legacy": HmacLegacyDecoy()}
SCALES = {"strict": 2, "legacy": 0}

def fetch_scale(profile):
    return SCALES[profile]

def fetch_signer(profile):
    return SIGNERS[profile]
