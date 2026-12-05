import errno
import os
from contextlib import contextmanager


class InstanceBusy(RuntimeError):
    pass


@contextmanager
def instance_lock(data_dir):
    data_dir.mkdir(parents=True, exist_ok=True)
    # Keep the path stable. Closing the handle (including on exit) releases the lock.
    with (data_dir / "rightview.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            raise InstanceBusy("Another Rightview process is using this data folder") from error
        yield
