__all__ = ["entry"]
import rules_mod

from operator import attrgetter

def dispatch_rule(kind, cmd):
    target_name = f"match_{kind.strip().lower()}"
    fn = attrgetter(target_name)(rules_mod)
    return fn(cmd)

def entry():
    return dispatch_rule(" GIT_REBASE ", "git rebase -i")
