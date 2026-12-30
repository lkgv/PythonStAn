class ParquetRow:
    def to_dict(self):
        return 612

class CsvDecoyRow:
    def to_dict(self):
        return -1

async def row_stream(factory):
    item = factory()
    yield item

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
