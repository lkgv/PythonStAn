class StripHtmlStage:
    def apply(self, s):
        return s.strip()

class TokenizeStage:
    def apply(self, s):
        return len(s) + 800

class DropAllDecoyStage:
    def apply(self, s):
        return -1
