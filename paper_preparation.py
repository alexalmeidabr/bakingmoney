"""Operation-scoped progress and cancellation for the paper broker owner loop."""
import time


class PreparationCancelled(RuntimeError):
    pass


class Preparation:
    def __init__(self, report=lambda info: None, cancelled=lambda: False, *, max_quote_age_seconds=10,
                 quote_retries=3, quote_retry_seconds=2, quote_timeout_seconds=None):
        self.report, self.cancelled = report, cancelled
        self.quote_retries = int(quote_retries)
        self.quote_retry_seconds = quote_retry_seconds
        self.quote_timeout_seconds = quote_timeout_seconds
        self.quote_waits = {}
        self.quote_attempts = {}
        self.max_quote_age_seconds = min(10, max_quote_age_seconds)
        self.started = self.stage_started = time.monotonic()
        self.last_report = 0
        self.stage = None
        self.completed = 0
        self.total = None
        self.status = 'running'
        self.finished = None
        self.timings = {}
        self.counts = {}

    def check(self):
        if self.cancelled():
            raise PreparationCancelled('Paper preparation interrupted by a newer control change.')

    def begin(self, stage, total=None):
        now = time.monotonic()
        if self.stage is not None:
            self.timings[self.stage] = self.timings.get(self.stage, 0) + now - self.stage_started
        self.stage, self.completed, self.total = stage, 0, total
        self.stage_started = now
        self.publish(force=True)

    def advance(self, symbol=None):
        self.completed += 1
        self.publish(force=self.completed == self.total, symbol=symbol)

    def count(self, name):
        self.counts[name] = self.counts.get(name, 0) + 1

    def waiting(self, symbol, attempt, reason):
        self.quote_attempts[symbol] = attempt
        self.quote_waits[symbol] = dict(symbol=symbol, attempt=attempt, limit=self.quote_retries, reason=reason)
        self.count('quote_retries')
        self.publish(force=True, symbol=symbol)

    def summary(self):
        now = self.finished or time.monotonic()
        timings = dict(self.timings)
        if self.stage is not None and self.status == 'running':
            timings[self.stage] = timings.get(self.stage, 0) + now - self.stage_started
        return dict(stage=self.stage, completed=self.completed, total=self.total, status=self.status,
                    quote_waits=list(self.quote_waits.values()) if self.status == 'running' else [],
                    quote_attempts=dict(self.quote_attempts),
                    elapsed_seconds=round(now-self.started, 3),
                    timings_ms={k:round(v*1000, 1) for k,v in timings.items()}, counts=dict(self.counts))

    def publish(self, force=False, symbol=None):
        now = time.monotonic()
        if force or now - self.last_report >= .25:
            self.last_report = now
            self.report({**self.summary(), 'symbol': symbol})

    def finish(self, status='complete'):
        if self.stage is not None and self.status == 'running':
            self.timings[self.stage] = self.timings.get(self.stage, 0) + time.monotonic() - self.stage_started
        self.status = status
        self.finished = time.monotonic()
        self.publish(force=True)
