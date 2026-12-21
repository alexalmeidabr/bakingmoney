"""Controlled before/after broker-I/O benchmark. Never connects to TWS.

Run with the project's Python from the repository root. Both adapters use
temporary databases and fake broker responses with identical fixed latencies.
This isolates request orchestration; it does not predict live TWS elapsed time.
"""
import asyncio
from contextlib import nullcontext, closing
import json
from pathlib import Path
import subprocess
import sys
import time
import types

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import paper_broker
from paper_preparation import Preparation
from test_paper_broker import BrokerFixture, FakeIB
from test_paper_performance import ConcurrentIB

BASE = '7a129c77666f81df9a1d7ac4b797a15db85e05d0'


class TimedIB(ConcurrentIB):
    def qualifyContracts(self, c):
        return [self.reqContractDetails(c)[0].contract]

    def reqContractDetails(self, c):
        time.sleep(self.delay)
        self.details_calls += 1
        return [self.detail(c)]

    async def reqContractDetailsAsync(self, c):
        await asyncio.sleep(self.delay)
        self.details_calls += 1
        return [self.detail(c)]

    def reqMarketRule(self, rule):
        time.sleep(self.delay)
        return super().reqMarketRule(rule)

    async def reqMarketRuleAsync(self, rule):
        await asyncio.sleep(self.delay)
        return ConcurrentIB.reqMarketRule(self,rule)

    def sleep(self, seconds):
        time.sleep(seconds)
        super().sleep(seconds)

    def whatIfOrder(self, c, order):
        time.sleep(self.delay)
        return FakeIB.whatIfOrder(self,c,order)


def sample(adapter, optimized):
    fixture=BrokerFixture('runTest');fixture.setUp()
    loop=asyncio.new_event_loop();asyncio.set_event_loop(loop)
    try:
        broker=adapter(fixture.web);broker.ib=ib=TimedIB()
        symbols=[f'S{i:02}' for i in range(75)]
        fixture.web.list_analysis_symbols=lambda conn:[dict(symbol=s,analysis_version_id=1) for s in symbols]
        fixture.web.save_positions_cache=lambda *args,**kwargs:None
        fixture.web.save_portfolio_summary_cache=lambda *args,**kwargs:None
        fixture.web.build_action_plan=lambda *args,**kwargs:dict(
            linear_action_plan=[dict(symbol=s,action='Add',linear_model_version=paper_broker.LINEAR_MODEL_V2) for s in symbols[:17]],
            summary={},settings={'action_min_executable_trade_amount':300})
        with closing(fixture.conn()) as conn:
            paper_broker.action_plan_prices.init_schema(conn)
            conn.commit()
        snapshot=dict(account='DU123',observed_at=paper_broker.utcnow().isoformat(),positions={},nav=117000,cash=117000,settled_cash=117000,available_funds=117000)
        progress=Preparation()
        start=time.perf_counter()
        with broker.preparation(progress) if optimized else nullcontext():
            plan=broker.plan(snapshot)
            for row in plan['rows']:
                if row.get('execution_blocked_reason'): raise AssertionError(row)
                broker.quote(row,snapshot)
                contract=row['execution_contract']
                broker.preview_order(dict(account='DU123',client_id=21,ref='bm-paper-preview',
                    conid=contract['conid'],symbol=row['symbol'],side='BUY',quantity=3,limit_price=100.15))
        elapsed=time.perf_counter()-start
        if any(call[0]=='place' for call in ib.calls): raise AssertionError('Unexpected order submission')
        return dict(elapsed_seconds=round(elapsed,3),contract_details=ib.details_calls,market_rules=ib.rule_calls,
                    quote_streams=ib.stream_calls,peak_streams=ib.peak_streams,
                    proposed_symbols=[r['symbol'] for r in plan['rows']])
    finally:
        loop.close();asyncio.set_event_loop(None);fixture.tearDown()


if __name__=='__main__':
    baseline=types.ModuleType('baseline_paper_broker')
    source=subprocess.check_output(['git','show',BASE+':paper_broker.py'],text=True,encoding='utf-8')
    exec(compile(source,'baseline_paper_broker.py','exec'),baseline.__dict__)
    before=sample(baseline.PaperBroker,False)
    after=sample(paper_broker.PaperBroker,True)
    assert before['proposed_symbols']==after['proposed_symbols']
    print(json.dumps(dict(context='Mocked broker I/O: 75 companies, 17 proposed trades, 10ms metadata latency; no real TWS/model calls',
                         before=before,after=after),indent=2))
