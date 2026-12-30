class CandidateDecoyState:
    def replicate(self):
        return -1

class LeaderState:
    def replicate(self):
        return 900

class RaftHolder:
    pass

def run_election():
    holder = RaftHolder()
    cand = CandidateDecoyState()
    leader = LeaderState()
    object.__setattr__(holder, "_st", cand)
    round_id = 0
    while round_id < 3:
        if round_id == 2:
            object.__setattr__(holder, "_st", leader)
        round_id += 1
    return holder
