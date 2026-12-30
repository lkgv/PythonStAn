__all__ = ["entry"]
import formatters

def run_first(steps):
    first = steps[0]
    return first("  hi  ")

def entry():
    chain = formatters.make_chain()
    return run_first(chain)
