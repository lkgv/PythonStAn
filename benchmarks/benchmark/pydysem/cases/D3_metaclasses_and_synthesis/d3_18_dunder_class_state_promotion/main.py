__all__ = ["entry"]
import sessions

def entry():
    sess = sessions.UnverifiedSessionDecoy()
    sess.promote()
    return sess.exec_admin()
