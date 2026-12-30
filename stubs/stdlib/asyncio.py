"""Syntax-only stub declarations for asyncio combinators and event loops."""


class Task:
    def add_done_callback(self, fn, *, context=None):
        return None


class AbstractEventLoop:
    async def run_in_executor(self, executor, func, *args):
        return None


def run(main, *, debug=None):
    return None


async def to_thread(func, /, *args, **kwargs):
    return None


def create_task(coro, *, name=None, context=None) -> Task:
    return Task()


async def gather(*aws, return_exceptions=False):
    return list()


def get_running_loop() -> AbstractEventLoop:
    return AbstractEventLoop()


def get_event_loop() -> AbstractEventLoop:
    return AbstractEventLoop()
