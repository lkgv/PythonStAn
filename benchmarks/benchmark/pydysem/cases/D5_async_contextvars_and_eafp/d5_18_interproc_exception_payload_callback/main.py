__all__ = ["entry"]
import oauth_err

def run_client():
    try:
        oauth_err.check_token()
    except oauth_err.AuthError as exc:
        return object.__getattribute__(exc, "_repair")()
    return -1

def entry():
    return run_client()
