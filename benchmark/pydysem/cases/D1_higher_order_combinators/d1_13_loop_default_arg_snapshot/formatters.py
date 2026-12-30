class StripFormatter:
    def apply(self, s):
        return len(s.strip()) + 40

class FinalOverwriteDecoy:
    def apply(self, s):
        return -1

def make_chain():
    out = []
    for cls in (StripFormatter, FinalOverwriteDecoy):
        def step(raw, c=cls):
            from operator import methodcaller
            return methodcaller("apply", raw)(c())
        out.append(step)
    return out
