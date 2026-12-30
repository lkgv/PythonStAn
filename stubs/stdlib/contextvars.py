"""Syntax-only stub declarations for contextvars."""


class Token:
    pass


class ContextVar:
    def __init__(self, name, *, default=None):
        pass

    def get(self, default=None):
        return default

    def set(self, value) -> Token:
        return Token()

    def reset(self, token) -> None:
        return None


class Context:
    def run(self, callable, *args, **kwargs):
        return None


def copy_context() -> Context:
    return Context()
