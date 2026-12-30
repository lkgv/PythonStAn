__all__ = ["entry"]
import visitors

from operator import methodcaller

def eval_node(ev, tag, val):
    stem = tag.removeprefix("NODE_").lower()
    caller = methodcaller("visit_" + stem, val)
    return caller(ev)

def entry():
    ev = visitors.ExprEvaluator()
    return eval_node(ev, "NODE_CALL_EXPR", 30)
