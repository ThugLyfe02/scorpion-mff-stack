"""Contract, fault-injection, accounting and recovery tests using private temporary stores."""
import copy
import datetime
import json
import random
import sqlite3
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from paper_shadow import DATA, PAPER, put
from trust import fingerprint
from shadow05 import adapters, journal, metrics
from shadow05.collect import Collector, configure, iex

WEEK = 604800
NOW = 1800000000


def pair(index, **fields):
    start = (index+2)*WEEK
    row = dict(system='stock',kind='pair',id=str(index),strategy='test',
               candidate='a',baseline='b',decision=str(index),model=fingerprint('model'),
               cohort='v1',regime='tight',chosen_usd='2',control_usd='1',
               start=start,end=start+60,at=start+61,split=2*WEEK,phase='holdout',
               proof=fingerprint(index))
    return dict(row,**fields)


def order(**fields):
    fill = dict(id='part',at=50,price='11',quantity='2',fee='1')
    row = dict(system='mff',kind='execution',id='order',strategy='long',
               side='buy',forecast_usd='200',benchmark='10',quantity='4',
               fills=[fill],multiplier=100,predicted_at=49,closed=True,
               currency='USD',at=100)
    return dict(row,**fields)


def receipt(**fields):
    row = dict(system='stock',kind='experiment',id='exp',at=NOW-10,
               program='p',trial='t1',cost_usd='3',accepted=False,outcome=None)
    return dict(row,**fields)


def transfer(**fields):
    row = dict(system='mff',kind='transfer',id='transfer',donor='stock',recipient='mff',
               packet=fingerprint('policy'),accepted=True,local_usd='1',imported_usd='2',
               reason='qualified',cutoff=1,window_start=2,at=100)
    return dict(row,**fields)


class Accounting(unittest.TestCase):
    def compute(self,rows):
        return metrics.compute(rows,0,NOW)

    def test_empty(self):
        result = self.compute([])
        self.assertTrue(result['shadow'])
        self.assertEqual(result['execution_error'],[])
        self.assertEqual(result['research_yield'],[])
        self.assertEqual(result['strategy_improvement'],[])

    def test_amounts(self):
        for value in (True,1.1,'NaN','inf','1e9','0002','-0.0000000000001','2 '):
            with self.subTest(value=value),self.assertRaises(ValueError):
                metrics.amount(value)
        self.assertEqual(metrics.amount('0.000000000001'),Decimal('0.000000000001'))

    def test_large_week_cannot_qualify(self):
        rows = [pair(i,chosen_usd='0') for i in range(20)]
        rows.append(pair(20,chosen_usd='99999'))
        card = self.compute(rows)['strategy_improvement'][0]
        self.assertEqual(card['without_best_week_usd'],'-20.000000')
        self.assertFalse(card['supported'])

    def test_independent_blocks(self):
        rows = [pair(i,start=2*WEEK+i,end=2*WEEK+i+10) for i in range(100)]
        card = self.compute(rows)['strategy_improvement'][0]
        self.assertEqual(card['blocks'],1)
        self.assertFalse(card['supported'])

    def test_multiple_candidates(self):
        rows = [pair(i) for i in range(20)]
        rows += [pair(i,id='other'+str(i),candidate='other') for i in range(20)]
        cards = self.compute(rows)['strategy_improvement']
        self.assertEqual(len(cards),2)
        for card in cards:
            self.assertTrue(card['supported'])
            self.assertEqual(card['adjusted_p'],2/2**20)

    def test_real_spend(self):
        rows = [pair(i) for i in range(20)]
        card = self.compute(rows)['strategy_improvement'][0]
        outcome = metrics.evidence_key(card)
        rows.append(receipt())
        rows.append(receipt(id='ok',trial='t2',cost_usd='2',accepted=True,outcome=outcome))
        program = self.compute(rows)['research_yield'][0]
        self.assertEqual(program['cost_per_success'],'5.000000')
        self.assertEqual(program['paired_usd_per_dollar'],'4.000000')
        self.assertEqual(program['verified_per_dollar'],'0.200000')
        rows.append(receipt(id='dup',trial='t3',accepted=True,outcome=outcome))
        with self.assertRaisesRegex(ValueError,'double research'):
            self.compute(rows)

    def test_zero_cost_suppressed(self):
        card = self.compute([receipt(cost_usd='0')])['research_yield'][0]
        self.assertIsNone(card['verified_per_dollar'])
        self.assertIsNone(card['cost_per_success'])

    def test_unverified_research(self):
        card = self.compute([receipt(accepted=True,outcome='1'*64)])['research_yield'][0]
        self.assertEqual(card['unresolved'],1)
        self.assertIsNone(card['paired_usd_per_dollar'])

    def test_censored_incidents(self):
        rows = [journal.incident('stock','feed',10,50,50),
                journal.incident('stock','feed',30,70,70),
                journal.incident('stock','feed',90,None,90)]
        result = metrics.compute(rows,20,100)['recovery'][0]
        self.assertEqual(result['impaired_seconds'],60)
        self.assertEqual(result['resolved_mean_seconds'],'40.000000')
        self.assertEqual(result['oldest_open_seconds'],10)
        self.assertEqual(result['open'],1)

    def test_outage_fraction_property(self):
        rng = random.Random(44)
        for _ in range(40):
            rows = []
            occupied = set()
            for start in rng.sample(range(50),12):
                end = rng.randint(start,70)
                rows.append(journal.incident('stock','feed',start,end,end))
                occupied.update(range(start,end))
            result = metrics.compute(rows,0,71)['recovery'][0]
            self.assertEqual(result['impaired_seconds'],len(occupied))

    def test_clock_reversal(self):
        with self.assertRaises(ValueError):
            self.compute([journal.incident('hive','api',20,10,30)])

    def test_unscored_attempts_in_denominator(self):
        rows = [transfer(),transfer(id='unscored',packet='1'*64,accepted=False,
                                    local_usd=None,imported_usd=None,reason='missing')]
        result = self.compute(rows)['transfer_success'][0]
        self.assertEqual(result['success_rate'],'0.500000')
        self.assertEqual(result['conditional_win_rate'],'1.000000')

    def test_transfer_guards(self):
        for change in (dict(donor='mff'),dict(cutoff=3),dict(imported_usd='0'),
                       dict(imported_usd=None),dict(packet='bad')):
            with self.assertRaises(ValueError):
                self.compute([transfer(**change)])

    def test_partial_cost_scaling(self):
        card = self.compute([order()])['execution_error'][0]
        self.assertEqual(card['partial'],1)
        self.assertEqual(card['mae_usd'],'101.000000')
        self.assertEqual(card['weighted_absolute_bps'],'505.000000')
        self.assertEqual(card['rmse_usd'],'101.000000')

    def test_sell_sign(self):
        card = self.compute([order(side='sell')])['execution_error'][0]
        self.assertEqual(card['actual_minus_predicted_usd'],'-299.000000')

    def test_execution_pending(self):
        rows = [order(closed=False),order(id='empty',fills=[])]
        card = self.compute(rows)['execution_error'][0]
        self.assertEqual((card['pending'],card['unfilled']),(1,1))
        self.assertIsNone(card['mae_usd'])

    def test_bad_fills(self):
        for change in (dict(predicted_at=51),dict(quantity='1'),dict(multiplier=10),
                       dict(benchmark='0'),dict(currency='EUR')):
            with self.assertRaises(ValueError):
                self.compute([order(**change)])
        with self.assertRaisesRegex(ValueError,'reused fill'):
            self.compute([order(),order(id='again')])

    def test_deterioration_at_fixed_mix(self):
        rows = []
        for i in range(40):
            old = i<20
            wide = i<5 if old else i<35
            start = i*WEEK
            rows.append(pair(i,regime='wide' if wide else 'tight',
                             phase='reference' if old else 'holdout',
                             split=20*WEEK,start=start,end=start+60,
                             chosen_usd='2' if wide else '5'))
        decay = self.compute(rows)['out_of_sample_decay'][0]
        self.assertEqual(decay['deterioration_usd'],'0.000000')
        self.assertEqual(decay['reference_usd'],'3.250000')
        rows.pop()
        self.assertIsNone(self.compute(rows)['out_of_sample_decay'][0]['deterioration_usd'])

    def test_phase_boundaries(self):
        for change in (dict(phase='reference'),dict(start=WEEK),dict(start=8*WEEK),
                       dict(split=2*WEEK+1),dict(control_usd='inf')):
            with self.assertRaises(ValueError):
                self.compute([pair(0,**change)])

    def test_replay_identifiers(self):
        with self.assertRaisesRegex(ValueError,'duplicate event'):
            self.compute([pair(0),pair(0,id='other')])
        with self.assertRaisesRegex(ValueError,'reused evidence'):
            self.compute([pair(0),pair(1,proof=fingerprint(0))])


class Persistence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.db = journal.open_store(self.path/'ledger')
        self.addCleanup(self.db.close)
        self.private = self.path/'secret'
        self.public = self.path/'public'
        key = Ed25519PrivateKey.generate()
        self.private.write_bytes(key.private_bytes_raw())
        self.public.write_bytes(key.public_key().public_bytes_raw())

    def test_batch_atomic(self):
        with self.assertRaises(ValueError):
            journal.batch(self.db,[pair(0),pair(1,model='wrong')])
        self.assertEqual(journal.tip(self.db)[0],0)
        self.assertEqual(journal.batch(self.db,[pair(0),pair(0)]),1)
        with self.assertRaises(ValueError):
            journal.batch(self.db,[pair(0,chosen_usd='17')])

    def test_semantic_duplicate(self):
        with self.assertRaises(sqlite3.IntegrityError):
            journal.batch(self.db,[pair(0),pair(0,id='other')])
        self.assertEqual(journal.tip(self.db)[0],0)

    def test_rollback_after_tamper(self):
        journal.batch(self.db,[pair(0),pair(1)])
        head = journal.tip(self.db)[1]
        self.assertEqual(journal.verify(self.db,head),head)
        self.db.execute('DELETE FROM records WHERE seq=2')
        with self.assertRaises(ValueError):
            journal.verify(self.db,head)

    def test_content_tamper(self):
        journal.batch(self.db,[pair(0)])
        head = journal.tip(self.db)[1]
        self.db.execute('UPDATE records SET body=?',(json.dumps(pair(0,control_usd='15')),))
        with self.assertRaises(ValueError):
            journal.verify(self.db,head)

    def test_receive_chain(self):
        p = journal.envelope([pair(0)],'stock',1,'0'*64,NOW,self.private)
        q = journal.envelope([pair(1)],'stock',2,fingerprint(p),NOW,self.private)
        def receive(packet):
            return journal.receive(self.db,packet,'stock',self.public,NOW)
        with self.assertRaises(ValueError):
            receive(q)
        self.assertEqual(receive(p),1)
        self.assertEqual(receive(p),0)
        self.assertEqual(receive(q),1)
        fork = journal.envelope([pair(3)],'stock',2,fingerprint(p),NOW,self.private)
        with self.assertRaises(ValueError):
            receive(fork)
        self.assertEqual(journal.tip(self.db)[0],2)

    def test_signature_and_freshness(self):
        packet = journal.envelope([pair(0)],'stock',1,'0'*64,NOW,self.private)
        with self.assertRaises(ValueError):
            journal.receive(self.db,packet,'mff',self.public,NOW)
        with self.assertRaises(ValueError):
            journal.receive(self.db,packet,'stock',self.public,NOW+86401)
        packet['body']['rows'][0]['chosen_usd']='0'
        with self.assertRaises(InvalidSignature):
            journal.receive(self.db,packet,'stock',self.public,NOW)

    def test_incident_hysteresis(self):
        def tick(at,ok):
            return journal.observe(self.db,'stock','quotes',ok,at)
        self.assertEqual(tick(100,False),110)
        self.assertEqual(tick(105,True),110)
        tick(110,True)
        tick(125,True)
        self.assertEqual(journal.summarize(self.db,'stock',0,130)['recovery'][0]['open'],1)
        tick(140,False)
        tick(160,True)
        tick(175,True)
        tick(190,True)
        result = journal.summarize(self.db,'stock',0,191)['recovery'][0]
        self.assertEqual(result['resolved_mean_seconds'],'90.000000')
        self.assertEqual(result['open'],0)

    def test_snapshot_restore(self):
        journal.batch(self.db,[pair(i) for i in range(10)])
        checkpoint = journal.backup(self.db,self.path/'copy.db')
        with self.assertRaises(FileExistsError):
            journal.backup(self.db,self.path/'copy.db')
        replica = journal.open_store(self.path/'copy.db')
        self.addCleanup(replica.close)
        self.assertEqual(journal.verify(replica,checkpoint),checkpoint)


class Collection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.cfg = dict(system='stock',shadow=True,feed='iex',account='paper',
                        stocks=['QQQ'],options=[],discord=False,start='2026-01-01T00:00:00Z')
        self.now = NOW
        self.calls = []
        self.market_open = True
        self.price = 99
        self.worker = self.make()

    def make(self):
        worker = Collector(self.path,self.cfg,self.fetch,lambda:self.now)
        self.addCleanup(worker.close)
        return worker

    def fetch(self,url,params):
        self.calls.append(url)
        if url==PAPER+'account':
            return {'id':'paper'}
        if url==PAPER+'clock':
            return {'is_open':self.market_open}
        if url in (PAPER+'positions',PAPER+'account/activities/FILL'):
            return []
        if url==DATA+'v2/stocks/quotes/latest':
            self.assertEqual(params['feed'],'iex')
            t = datetime.datetime.fromtimestamp(self.now,datetime.timezone.utc).isoformat()
            return {'quotes':{'QQQ':{'bp':self.price,'ap':100,'bs':10,'as':12,'t':t}}}
        self.fail('unexpected request')

    def test_real_scope(self):
        result = self.worker.tick()
        self.assertEqual(result['state'],'polling')
        self.assertEqual(result['feed'],'iex')
        self.assertNotIn('chat',result['feeds'])
        self.assertEqual(result['last_quote_us'],NOW*10**6)
        self.assertEqual(self.worker.journal.execute('SELECT feed FROM tape').fetchone()[0],'iex')
        self.assertFalse(any('orders' in x for x in self.calls))

    def test_closed_market(self):
        self.market_open = False
        result = self.worker.tick()
        self.assertTrue(result['shadow'])
        self.assertIsNone(result['last_quote_us'])
        self.assertEqual(result['feeds']['stocks']['next_due'],NOW+60)

    def test_restore(self):
        self.worker.tick()
        self.worker.maintain()
        self.worker.close()
        self.now += 5
        worker = self.make()
        self.calls.clear()
        result = worker.tick()
        self.assertEqual(result['last_quote_us'],NOW*10**6)
        self.assertEqual(self.calls,[])
        self.assertEqual(len(list(self.path.glob('*.sqlite'))),2)

    def test_pinned_source(self):
        self.worker.tick()
        self.worker.close()
        self.cfg['feed']='sip'
        with self.assertRaises(ValueError):
            self.make()

    def test_recovery(self):
        self.price = 101
        self.assertEqual(self.worker.tick()['state'],'degraded')
        self.price = 99
        for after in (10,25,40):
            self.now = NOW+after
            result = self.worker.tick()
        self.assertEqual(result['state'],'polling')
        self.assertEqual(journal.tip(self.worker.store)[0],1)

    def test_scope_errors(self):
        for change in (dict(shadow=False),dict(feed='delayed'),dict(stocks=[]),
                       dict(stocks=['QQQ','QQQ']),dict(options=['q?'])):
            with self.assertRaises(ValueError):
                configure(dict(self.cfg,**change))

    def test_fill_adapter(self):
        db = self.worker.journal
        with db:
            put(db,'fill','fill-1',dict(order_id='broker',symbol='QQQ',side='buy',
                                        qty='2',price='100',transaction_time='2026-12-29T15:00:00Z'))
        forecast = dict(symbol='QQQ',strategy='test',side='buy',quantity='2',
                        forecast_usd='1',benchmark='99',multiplier=1,predicted_at=1)
        completed = dict(status='filled',at=NOW,filled='2')
        orders,summary = adapters.execution_rows(db,{'broker':forecast},{'broker':completed},
                                                {'fill-1':'0.03'},'stock')
        self.assertEqual(summary['unmapped'],0)
        self.assertEqual(metrics.settle(orders[0])[3],Decimal('1.03'))
        with self.assertRaises(ValueError):
            adapters.execution_rows(db,{'broker':forecast},{'broker':completed},{},'stock')
        completed['filled']='1'
        with self.assertRaises(ValueError):
            adapters.execution_rows(db,{'broker':forecast},{'broker':completed},
                                    {'fill-1':'0.03'},'stock')


class Integration(unittest.TestCase):
    def test_release_identity(self):
        from shadow05.review import compare
        reports = []
        for source in metrics.SYSTEMS:
            summary = dict(system=source,rsi='release',shadow=True,source='head',
                           parity_errors=0,replayed=10)
            identity = dict(system=source,rsi='release',bridge='a'*64)
            summary['proof'] = fingerprint(summary)
            reports.append((identity,summary))
        self.assertTrue(compare(reports,'release')['shadow'])
        with self.assertRaises(ValueError):
            compare(reports[:2],'release')
        with self.assertRaises(ValueError):
            compare(reports,'other')
        reports[0][0]['bridge']='b'*64
        with self.assertRaisesRegex(ValueError,'incomplete'):
            compare(reports,'release')
        reports[0][1]['replayed']=100
        with self.assertRaisesRegex(ValueError,'tampered'):
            compare(reports,'release')

    def test_replay_adapter(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript("""
        CREATE TABLE events(kind,id,payload,PRIMARY KEY(kind,id));
        CREATE TABLE tape(symbol,received,source,bid,ask,bs,offers,feed);
        """)
        for i in (100,200,300):
            put(db,'decision',str(i),dict(registered=i,multiplier=1,
                plan=dict(strategy='a',quantity=1,action='take',horizon=60,symbol='SPY')))
            for t in (i+1,i+61):
                when = datetime.datetime.fromtimestamp(t,datetime.timezone.utc).isoformat()
                db.execute("INSERT INTO tape VALUES('SPY',?,?,'99','100',1,1,'sip')",
                           (t*1000000,when))
        cfg = dict(system='stock',cap=50,begin=0,split=250,until=400,strategy='a',
                   baseline='b',cohort='hold',
                   model=dict(sip_size_unit=1,opra_size_unit=1,fee_micros=0,
                              latency_ms=0,slippage_bps=0))
        rows = list(adapters.pair_rows(db,cfg))
        self.assertEqual([r['phase'] for r in rows],['reference','holdout'])
        self.assertEqual(metrics.delta(rows[0]),1)

    def test_donor_evaluation(self):
        card = dict(name='donor-hive',validation={'delta':'5'},passed=True,versus_local='3')
        event, = adapters.transfer_rows(dict(board=[card],proposal={'source':'donor-hive'}),
                     {'hive':dict(pin='a'*64,system='hive',cutoff=10)},'stock',20,30)
        self.assertEqual(event['local_usd'],'2.000000')
        self.assertTrue(event['accepted'])


class Forecasts(unittest.TestCase):
    def setUp(self):
        self.db = journal.open_store(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE events(kind,id,payload,PRIMARY KEY(kind,id))')
        self.plan = dict(symbol='SPY',strategy='test',side='buy',quantity='10',
                         benchmark='100',forecast_usd='2',multiplier=1)

    def test_immutable_forecast(self):
        before = journal.reserve(self.db,{'id':self.plan},150)
        after = journal.reserve(self.db,{'id':self.plan},200)
        self.assertEqual(before,after)
        with self.assertRaises(ValueError):
            journal.reserve(self.db,{'id':dict(self.plan,benchmark='101')},250)
        self.assertEqual(journal.forecasts(self.db,self.db)['id']['predicted_at'],150)

    def test_forecast_after_fill(self):
        journal.reserve(self.db,{'id':self.plan},NOW)
        put(self.db,'fill','1',dict(order_id='id',transaction_time='2026-12-01T15:00:00Z'))
        with self.assertRaises(ValueError):
            journal.forecasts(self.db,self.db)

    def test_tampered_forecast(self):
        journal.reserve(self.db,{'id':self.plan},100)
        self.db.execute('UPDATE forecasts SET recorded=1')
        with self.assertRaises(ValueError):
            journal.forecasts(self.db,self.db)
