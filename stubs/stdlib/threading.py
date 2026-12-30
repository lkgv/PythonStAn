"""Standard-library stub declarations for threading primitives and Thread callbacks."""

from __future__ import annotations


class Thread:
    def __init__(self, group=None, target=None, name=None, args=(), kwargs=None, *, daemon=None):
        self._target = target
        self.name = name or "Thread"
        self._args = args
        self._kwargs = kwargs if kwargs is not None else {}
        self.daemon = bool(daemon)
        self.ident = 1
        self._started = False

    def start(self):
        self._started = True
        self.run()

    def run(self):
        if self._target is not None:
            self._target(*self._args, **self._kwargs)

    def join(self, timeout=None):
        return None

    def is_alive(self) -> bool:
        return self._started


class Timer(Thread):
    def __init__(self, interval, function, args=None, kwargs=None):
        Thread.__init__(self, target=function, args=args if args is not None else (), kwargs=kwargs)
        self.interval = interval

    def cancel(self):
        self._started = False


class Lock:
    def acquire(self, blocking=True, timeout=-1) -> bool:
        return True

    def release(self):
        return None

    def locked(self) -> bool:
        return False

    def __enter__(self) -> Lock:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        return False


class RLock(Lock):
    def __enter__(self) -> RLock:
        return self


class Condition(Lock):
    def __init__(self, lock=None):
        self._lock = lock if lock is not None else Lock()

    def wait(self, timeout=None) -> bool:
        return True

    def wait_for(self, predicate, timeout=None):
        return predicate()

    def notify(self, n=1):
        return None

    def notify_all(self):
        return None


class Semaphore(Lock):
    def __init__(self, value=1):
        self._value = value


class BoundedSemaphore(Semaphore):
    pass


class Event:
    def is_set(self) -> bool:
        return False

    def set(self):
        return None

    def clear(self):
        return None

    def wait(self, timeout=None) -> bool:
        return True


class local:
    pass


def current_thread() -> Thread:
    return Thread()

def main_thread() -> Thread:
    return Thread()

def active_count() -> int:
    return 1

def enumerate() -> list:
    return [Thread()]
