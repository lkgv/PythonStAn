def refresh_oauth_grant():
    return 4010

def revoke_account_decoy():
    return -1

class AuthError(Exception):
    def __init__(self, repair_fn):
        object.__setattr__(self, "_repair", repair_fn)

class TokenExpiredError(AuthError):
    pass

def check_token():
    raise TokenExpiredError(refresh_oauth_grant)
