class ChecksumVerifier:
    def check(self, code):
        return code + 200

class SkipChecksumDecoy:
    def check(self, code):
        return -1

from operator import methodcaller

class StrictRule:
    def validate(self, code, strict=False):
        v = ChecksumVerifier() if strict else SkipChecksumDecoy()
        return methodcaller("check", code)(v)

SUITE_EPOCH = 2026
