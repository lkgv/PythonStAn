from functools import singledispatch

class DecimalMsg:
    def __init__(self, amount):
        self.amount = amount

class TextMsg:
    def __init__(self, body):
        self.body = body

@singledispatch
def encode_msg(msg):
    return encode_generic_decoy(msg)

def encode_generic_decoy(msg):
    return -1

@encode_msg.register(DecimalMsg)
def encode_decimal_msg(msg):
    return msg.amount + 70
