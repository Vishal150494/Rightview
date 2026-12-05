from functools import wraps
from threading import RLock


shared_lock = RLock()


def locked(function):
    @wraps(function)
    def run(*args, **kwargs):
        with shared_lock:
            return function(*args, **kwargs)

    return run
