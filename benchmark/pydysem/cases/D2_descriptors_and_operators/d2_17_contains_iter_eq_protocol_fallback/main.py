__all__ = ["entry"]
import tokens

def verify_in(tok, box):
    if tok in box:
        return 111
    return tokens.DeadContainsDecoy().check()

def entry():
    box = tokens.StreamBox((tokens.SignedTok("k1"), tokens.SignedTok("k2")))
    needle = tokens.SignedTok("k2")
    return verify_in(needle, box)
