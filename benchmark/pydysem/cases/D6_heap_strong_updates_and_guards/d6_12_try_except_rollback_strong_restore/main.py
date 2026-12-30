__all__ = ["entry"]
import writers

def commit_out(sess):
    return object.__getattribute__(sess, "_w").flush()

def entry():
    sess = writers.TxSession()
    try:
        object.__setattr__(sess, "_w", writers.UnsafeFastWriter())
        raise writers.WriteFault("abort")
    except writers.WriteFault:
        object.__setattr__(sess, "_w", writers.JournalSafeWriter())
    return commit_out(sess)
