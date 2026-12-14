"""Bounded single-owner TWS executor. A submitted operation is never replayed."""
import asyncio
from concurrent.futures import Future
from contextvars import copy_context
import queue
import threading


class TwsCapacity(ValueError):
    pass


class TwsWorker:
    def __init__(self, on_close, capacity=16):
        self.on_close = on_close
        self.queue = queue.Queue(capacity)
        self.lock = threading.Lock()
        self.closed = False
        self.thread = threading.Thread(target=self._work, name='BakingMoney-TWS', daemon=True)
        self.thread.start()

    def is_owner(self):
        return threading.current_thread() is self.thread

    def call(self, callback):
        if self.is_owner():
            return callback()
        future = Future()
        with self.lock:
            if self.closed or not self.thread.is_alive():
                raise TwsCapacity('TWS worker is stopped')
            try:
                self.queue.put_nowait((future, copy_context(), callback))
            except queue.Full:
                raise TwsCapacity('TWS queue is full; wait for current refreshes to finish') from None
        # Do not time out and claim cancellation: the operation may still be running.
        return future.result()

    def _work(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            while True:
                item = self.queue.get()
                try:
                    if item is None:
                        return
                    future, context, callback = item
                    try:
                        future.set_result(context.run(callback))
                    except BaseException as exc:
                        future.set_exception(exc)
                finally:
                    self.queue.task_done()
        finally:
            try:
                self.on_close()
            finally:
                loop.close()

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
        self.queue.put(None)
        self.thread.join()
