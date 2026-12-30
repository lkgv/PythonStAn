class JsonCodec:
    def decode(self, raw):
        return len(raw) + 10

class AvroDecoyCodec:
    def decode(self, raw):
        return -1

class CodecTable:
    pass

def build_table():
    tbl = CodecTable()
    names = ("json", "avro")
    insts = (JsonCodec(), AvroDecoyCodec())
    for tag, inst in zip(names, insts):
        setattr(tbl, "load_" + tag, inst.decode)
    return tbl
