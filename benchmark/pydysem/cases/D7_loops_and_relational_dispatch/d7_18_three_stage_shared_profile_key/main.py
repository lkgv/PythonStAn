__all__ = ["entry"]
import profiles

def run_tx(profile, n):
    sc = profiles.fetch_scale(profile)
    signer = profiles.fetch_signer(profile)
    return signer.sign(n * sc)

def entry():
    _ = profiles.fetch_signer("legacy")
    return run_tx("strict", 15)
