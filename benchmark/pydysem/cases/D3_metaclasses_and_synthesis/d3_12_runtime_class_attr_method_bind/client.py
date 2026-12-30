def signed_send(self, payload):
    return self.prefix + payload

def unsigned_send_decoy(self, payload):
    return -1

class ApiClient:
    def __init__(self, prefix):
        self.prefix = prefix

ApiClient.send = signed_send

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
STEP_FACTOR_4 = 6
