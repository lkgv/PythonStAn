class BaseDoc:
    def save(self, x):
        return x

class RightMixin(BaseDoc):
    def save(self, x):
        return super().save(x) + 30

class UnusedSiblingDecoy(BaseDoc):
    def save(self, x):
        return -1

class LeftMixin(BaseDoc):
    def save(self, x):
        return super().save(x) * 2

class OrderDoc(LeftMixin, RightMixin):
    pass

SUITE_EPOCH = 2026
