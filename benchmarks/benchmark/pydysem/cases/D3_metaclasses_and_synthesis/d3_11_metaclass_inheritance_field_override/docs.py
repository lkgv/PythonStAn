class BaseSimpleDecoy:
    def run(self, text):
        return -1

class NgramAnalyzer:
    def run(self, text):
        return len(text) * 4

class DocMeta(type):
    def __new__(mcls, name, bases, ns):
        merged = {}
        for b in bases:
            merged.update(getattr(b, "_analyzers", {}))
        if "analyzer" in ns:
            merged["default"] = ns["analyzer"]
        cls = super().__new__(mcls, name, bases, dict(ns))
        setattr(cls, "_act_" + "default", merged.get("default"))
        return cls

class BaseDoc(metaclass=DocMeta):
    analyzer = BaseSimpleDecoy()

class SubDoc(BaseDoc):
    analyzer = NgramAnalyzer()

    def tokenize(self, s):
        return getattr(self, "_act_" + "default").run(s)
