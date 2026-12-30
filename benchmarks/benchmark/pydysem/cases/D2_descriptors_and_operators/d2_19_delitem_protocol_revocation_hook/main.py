__all__ = ["entry"]
import sessions

def revoke_user(store, uid):
    del store[uid]
    return store.audit[0]

def entry():
    st = sessions.SessionStore(sessions.RevokeHook())
    return revoke_user(st, "usr_9")
