class PayJob:
    def settle_funds(self):
        return 723

class NotifyDecoyJob:
    def settle_funds(self):
        return -1

def build_index():
    raw = (("pay", PayJob()), ("notify", NotifyDecoyJob()))
    index = {}
    i = 0
    while i < len(raw):
        tag, job = raw[i]
        index[tag] = job
        i += 1
    return index

def fetch_job(index, tag):
    return index[tag]
