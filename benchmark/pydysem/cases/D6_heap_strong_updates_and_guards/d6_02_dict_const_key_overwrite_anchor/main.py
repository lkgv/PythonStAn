__all__ = ["entry"]
import verifiers

def entry():
    reg = {"auth": verifiers.LegacyDecoyVerifier()}
    reg["auth"] = verifiers.OAuthVerifier()
    return reg["auth"].verify("bearer_ok")
