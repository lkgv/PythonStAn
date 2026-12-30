__all__ = ["entry"]
import quorum

def commit_round(holder):
    st = object.__getattribute__(holder, "_st")
    return st.replicate()

def entry():
    h = quorum.run_election()
    return commit_round(h)
