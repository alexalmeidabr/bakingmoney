"""Short admission locks; never hold a global mutex during network or model I/O."""
from contextlib import contextmanager
import threading


def overlaps(left, right):
    def match(a, b):
        return (a == '*' or b == '*' or a == b
                or a.endswith(':*') and b.startswith(a[:-1])
                or b.endswith(':*') and a.startswith(b[:-1]))
    return any(match(a, b) for a in left for b in right)


class MaintenanceBusy(ValueError):
    pass


class ActivityGate:
    """Restore/export requires quiescence, including requests that only read files."""
    def __init__(self):
        self.lock = threading.Lock()
        self.active = 0
        self.exclusive = False

    @contextmanager
    def enter(self, exclusive=False):
        with self.lock:
            if self.exclusive or exclusive and self.active:
                raise MaintenanceBusy('Backup maintenance conflicts with active requests; retry when they finish')
            if exclusive:
                self.exclusive = True
            else:
                self.active += 1
        try:
            yield
        finally:
            with self.lock:
                if exclusive:
                    self.exclusive = False
                else:
                    self.active -= 1
