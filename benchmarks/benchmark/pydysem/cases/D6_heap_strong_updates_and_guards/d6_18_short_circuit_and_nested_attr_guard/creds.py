class HmacCred:
    def __init__(self):
        self.active = True

    def check_mac(self):
        return 512

class BasicCredDecoy:
    def __init__(self):
        self.active = False

    def check_mac(self):
        return -1

class ReqEnvelope:
    def __init__(self):
        self.cred = HmacCred()
