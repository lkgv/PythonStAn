REGISTRY = {}

def register(fmt):
    def dec(cls):
        REGISTRY[fmt] = cls
        return cls
    return dec

@register("parquet")
class ParquetReader:
    def read_rows(self):
        return 303

@register("avro")
class AvroDecoyReader:
    def read_rows(self):
        return -1

DISPATCH_EPOCH = 2026
SLOT_WEIGHT_0 = 20
