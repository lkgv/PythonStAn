class JsonPayload:
    @classmethod
    def from_bytes(cls, raw):
        return len(raw) + 70

class XmlDecoyPayload:
    @classmethod
    def from_bytes(cls, raw):
        return -1

class BoundPacketCodec:
    def __init__(self, item_cls):
        object.__setattr__(self, "_loader", item_cls().from_bytes)

    def decode(self, raw):
        return object.__getattribute__(self, "_loader")(raw)

class Packet:
    def __class_getitem__(cls, item_cls):
        return BoundPacketCodec(item_cls)
