import bounds

class Model:
    def __init__(self, init_v):
        self._score = 0
        self.score = init_v

    @property
    def score(self):
        return self._score

    @score.setter
    def score(self, val):
        self._score = bounds.clamp_val(val)
