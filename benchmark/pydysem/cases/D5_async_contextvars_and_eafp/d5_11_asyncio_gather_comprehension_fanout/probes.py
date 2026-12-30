class DnsProbe:
    async def check(self):
        return 10

class TlsProbe:
    async def check(self):
        return 25

class SmtpDecoyProbe:
    async def check(self):
        return -1

from operator import methodcaller

async def run_probe(p):
    return await methodcaller("check")(p)
