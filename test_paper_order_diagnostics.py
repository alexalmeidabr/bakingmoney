"""Order-check evidence is durable without changing execution eligibility."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as N
import unittest

from ib_insync import IB, OrderState, LimitOrder, Stock
from ib_insync.wrapper import RequestError
from eventkit import Event
from paper_broker import PaperBroker
from paper_execution import PaperEngine, PaperStore, TradingBlocked
from paper_preparation import PreparationCancelled
from test_paper_execution import FakeBroker, NOW, quote, row, execute_preview


class CommissionDiagnosticsTests(unittest.TestCase):
    def test_matching_size_limit_error_blocks_preview_even_with_a_valid_fee(self):
        state = OrderState(status='PreSubmitted', commission=1.25, commissionCurrency='USD')
        broker = self.broker(state)
        def preview(*args):
            request_id = broker.ib.client.getReqId()
            broker.ib.errorEvent.emit(request_id, 383, '719 exceeds the Size Limit of 500', None)
            return state
        broker.ib.whatIfOrder = preview
        with self.assertRaisesRegex(ValueError, 'TWS error 383') as raised:
            broker.preview_order({})
        self.assertEqual(raised.exception.diagnostics['broker_preview']['messages'][0]['code'], 383)
        self.assertEqual(len(broker.ib.errorEvent), 0)

    def test_foreign_size_limit_error_cannot_block_a_different_preview(self):
        state = OrderState(status='PreSubmitted', commission=1.25, commissionCurrency='USD')
        broker = self.broker(state)
        def preview(*args):
            request_id = broker.ib.client.getReqId()
            broker.ib.errorEvent.emit(request_id + 1, 383, 'Foreign Size Limit error', None)
            return state
        broker.ib.whatIfOrder = preview
        self.assertEqual(broker.preview_order({})['commission'], 1.25)

    def broker(self,state):
        broker=object.__new__(PaperBroker)
        broker._intent=lambda intent:(None,None)
        broker._check_preparation=lambda:None
        broker._preparation=None
        broker.ib=N(whatIfOrder=lambda *args:state,client=N(getReqId=lambda:77),errorEvent=Event())
        return broker

    def test_unset_commission_uses_validated_usd_range_maximum_and_retains_warning(self):
        state=OrderState(status='PreSubmitted',minCommission=1,maxCommission=3,
                         commissionCurrency='USD',warningText='Broker preview warning')
        result=self.broker(state).preview_order({})
        self.assertEqual(result['commission'],3)
        detail=result['broker_preview']
        self.assertEqual(detail['commission_source'],'maximum_range')
        self.assertEqual(detail['reserved_commission'],3)
        self.assertEqual(detail['commission'],1.7976931348623157e308)
        self.assertEqual((detail['minCommission'],detail['maxCommission']),(1,3))
        self.assertEqual(detail['warningText'],'Broker preview warning')
        self.assertEqual(detail['status'],'PreSubmitted')
        json.dumps(detail,allow_nan=False)

    def test_missing_or_invalid_ranges_never_replace_an_unset_estimate(self):
        for low,high,currency,status in [(None,3,'USD','PreSubmitted'),(1,None,'USD','PreSubmitted'),
                (3,1,'USD','PreSubmitted'),(-1,3,'USD','PreSubmitted'),(True,3,'USD','PreSubmitted'),
                (1,float('inf'),'USD','PreSubmitted'),(1,1.7976931348623157e308,'USD','PreSubmitted'),
                (1,3,'EUR','PreSubmitted'),(1,3,'USD','Inactive'),(1,3,'USD','')]:
            with self.subTest(low=low,high=high,currency=currency,status=status):
                state=OrderState(status=status,minCommission=low,maxCommission=high,commissionCurrency=currency)
                with self.assertRaises(ValueError):self.broker(state).preview_order({})

    def test_range_cannot_hide_a_malformed_or_negative_main_estimate(self):
        for fee in [-1,True,float('nan'),float('inf'),'bad']:
            with self.subTest(fee=fee):
                state=OrderState(status='PreSubmitted',commission=fee,minCommission=1,maxCommission=3,commissionCurrency='USD')
                with self.assertRaises(ValueError):self.broker(state).preview_order({})

    def test_valid_commission_retains_warning_without_changing_fee(self):
        state=OrderState(status='PreSubmitted',commission=1.25,commissionCurrency='USD',
                         warningText='<b>Broker caution</b>')
        result=self.broker(state).preview_order({})
        self.assertEqual(result['commission'],1.25)
        self.assertEqual(result['broker_preview']['warningText'],'<b>Broker caution</b>')

    def test_missing_nonfinite_negative_or_foreign_commission_remains_blocked(self):
        for value,currency in [(None,'USD'),(float('nan'),'USD'),(float('inf'),'USD'),
                               (-1,'USD'),(1,'EUR'),(True,'USD')]:
            with self.subTest(value=value,currency=currency):
                state=N(commission=value,commissionCurrency=currency,warningText='Unavailable')
                with self.assertRaisesRegex(ValueError,'commission') as raised:
                    self.broker(state).preview_order({})
                json.dumps(raised.exception.diagnostics,allow_nan=False)

    def test_broker_rejection_keeps_the_error_code_and_reason(self):
        broker=self.broker(None)
        error=ValueError('Order rejected by TWS');error.errorCode=201
        def rejected(*args):raise error
        broker.ib.whatIfOrder=rejected
        with self.assertRaisesRegex(ValueError,'Order rejected by TWS') as raised:
            broker.preview_order({})
        self.assertEqual(raised.exception.diagnostics['broker_preview']['error_code'],201)
        self.assertIn('Order rejected',raised.exception.diagnostics['broker_preview']['error'])

    def test_native_request_error_keeps_its_structured_code(self):
        broker=self.broker(None)
        error=RequestError(77,201,'Order rejected by TWS')
        def rejected(*args):raise error
        broker.ib.whatIfOrder=rejected
        with self.assertRaises(RequestError) as raised:broker.preview_order({})
        self.assertIs(raised.exception,error)
        self.assertEqual(raised.exception.diagnostics['broker_preview']['error_code'],201)
        self.assertIn('Order rejected by TWS',raised.exception.diagnostics['broker_preview']['error'])

    def test_connection_failure_keeps_its_hard_failure_type(self):
        broker=self.broker(None)
        allocate=broker.ib.client.getReqId
        def disconnected(*args):raise ConnectionError('TWS disconnected')
        broker.ib.whatIfOrder=disconnected
        with self.assertRaises(ConnectionError) as raised:broker.preview_order({})
        self.assertIn('disconnected',raised.exception.diagnostics['broker_preview']['error'])
        self.assertIs(broker.ib.client.getReqId,allocate)
        self.assertEqual(len(broker.ib.errorEvent),0)

    def test_control_cancellation_is_not_reclassified_as_a_broker_rejection(self):
        broker=self.broker(None)
        allocate=broker.ib.client.getReqId
        def cancelled(*args):raise PreparationCancelled('Stopped locally')
        broker.ib.whatIfOrder=cancelled
        with self.assertRaises(PreparationCancelled):broker.preview_order({})
        self.assertIs(broker.ib.client.getReqId,allocate)
        self.assertEqual(len(broker.ib.errorEvent),0)

    def test_native_warning_events_are_scoped_and_handlers_restored(self):
        import asyncio
        loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
        self.addCleanup(asyncio.set_event_loop, None); self.addCleanup(loop.close)
        native=IB()
        native.RequestTimeout=.5
        native.client.getReqId=lambda:77
        allocate=native.client.getReqId
        contract=Stock('AAA','SMART','USD',conId=123)
        state=OrderState(status='PreSubmitted',initMarginChange='0',commission=1.25,commissionCurrency='USD')
        def place(req_id,c,order):
            order.orderId=req_id
            native.errorEvent.emit(req_id+1,399,'Other request warning',c)
            native.wrapper.error(req_id,399,'Exact request warning','')
            native.wrapper.openOrder(req_id,c,order,state)
        native.client.placeOrder=place
        broker=self.broker(state);broker.ib=native
        broker._intent=lambda intent:(contract,LimitOrder('BUY',3,100))
        before=len(native.errorEvent)
        result=broker.preview_order({})
        self.assertEqual(result['commission'],1.25)
        self.assertEqual(result['broker_preview']['messages'],[{'code':399,'message':'Exact request warning'}])
        self.assertIs(native.client.getReqId,allocate)
        self.assertEqual(len(native.errorEvent),before)


class DurableOrderDiagnosticsTests(unittest.TestCase):
    def test_range_maximum_controls_sizing_and_pending_cash_reservation(self):
        native=CommissionDiagnosticsTests().broker(OrderState(status='PreSubmitted',
            minCommission=1,maxCommission=3,commissionCurrency='USD'))
        self.broker.preview_order=native.preview_order
        # $1,000 reserve already covers the $100 floor. Only the maximum fee rules out share four.
        self.broker.data.update(cash=1402,settled_cash=1402,available_funds=1402)
        self.engine.command('preview')
        preview=self.store.status()['current_plan']['preview_results'][0]
        self.assertEqual(preview['quantity'],3)
        self.assertEqual(preview['estimated_fee'],3)
        execute_preview(self.engine, self.broker.account);self.engine.step()
        self.assertEqual(len(self.broker.sent),1)
        self.assertEqual(self.broker.sent[0]['quantity'],3)
        self.assertEqual(self.store.orders()[0]['estimated_fee'],3)
        self.assertAlmostEqual(self.store.buy_commitments(self.broker.account),303.3)

    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.store=PaperStore(Path(temp.name)/'paper.db')
        self.broker=FakeBroker()
        self.engine=PaperEngine(self.store,self.broker,clock=lambda:NOW)
        self.engine.startup()
        self.store.configure({'schedule_mode':'manual'})

    def test_spread_block_records_the_checked_quote_and_limit_after_reload(self):
        self.broker.quote=lambda *a,**kw:quote(bid=99,ask=101)
        self.engine.command('preview')
        plan=PaperStore(self.store.path).status()['current_plan']
        result=plan['preview_results'][0]
        self.assertEqual(result['state'],'blocked')
        self.assertIn('2%',result['reason'])
        self.assertIn('0.5%',result['reason'])
        check=plan['checks']['0']
        self.assertEqual(check['quote']['bid'],99)
        self.assertEqual(check['quote']['ask'],101)
        self.assertEqual(check['spread_pct'],2)
        self.assertEqual(check['max_spread_pct'],.5)
        self.assertEqual(check['quote']['observed_at'],NOW.isoformat())
        self.assertEqual(self.broker.sent,[])

    def test_unavailable_fee_and_warning_survive_preview_and_execution_blocking(self):
        invalid=CommissionDiagnosticsTests().broker(OrderState(warningText='No fee returned'))
        self.broker.preview_order=invalid.preview_order
        self.engine.command('preview')
        saved=self.store.status()['current_plan']
        self.assertEqual(saved['preview_results'][0]['state'],'blocked')
        self.assertEqual(saved['checks']['0']['broker_preview']['warningText'],'No fee returned')
        execute_preview(self.engine, self.broker.account);self.engine.step()
        saved=PaperStore(self.store.path).status()['current_plan']
        self.assertIn('commission',saved['blocked'][0]['reason'])
        self.assertEqual(saved['checks']['0']['broker_preview']['warningText'],'No fee returned')
        self.assertEqual(self.broker.sent,[])

    def test_multiple_rows_retain_their_own_quote_and_successful_fee_receipt(self):
        original=self.broker.plan
        def plan(*args,**kwargs):
            result=original(*args,**kwargs);result['rows']=[row(),{**row(),'symbol':'BBB'}];return result
        self.broker.plan=plan
        self.broker.quote=lambda item,*a,**kw:quote() if item['symbol']=='AAA' else quote(symbol='BBB',conid=2,bid=99,ask=101)
        receipt={'status':'PreSubmitted','commission':1,'warningText':'Broker caution'}
        self.broker.preview_order=lambda intent:{'commission':1,'broker_preview':receipt}
        self.engine.command('preview')
        saved=PaperStore(self.store.path).status()['current_plan']
        self.assertEqual([r['state'] for r in saved['preview_results']],['planned','blocked'])
        self.assertEqual(saved['checks']['0']['broker_preview']['warningText'],'Broker caution')
        self.assertEqual(saved['checks']['0']['quote']['conid'],1)
        self.assertEqual(saved['checks']['1']['quote']['conid'],2)
        self.assertEqual(saved['checks']['1']['spread_pct'],2)
        self.assertNotIn('broker_preview',saved['checks']['1'])


if __name__=='__main__':unittest.main()
