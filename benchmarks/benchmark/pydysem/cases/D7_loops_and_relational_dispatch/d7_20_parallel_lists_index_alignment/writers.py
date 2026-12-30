class ParquetWriter:
    def write_batch(self, rows):
        return rows + 400

class OrcDecoyWriter:
    def write_batch(self, rows):
        return -1

TAGS = ("parquet", "orc")
INSTS = (ParquetWriter(), OrcDecoyWriter())

def select_writer(req_tag):
    idx = TAGS.index(req_tag)
    return INSTS[idx]

DISPATCH_EPOCH = 2026
