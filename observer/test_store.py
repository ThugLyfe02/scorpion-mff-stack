from pathlib import Path
import random
import tempfile
import unittest

from observer import proof, store

S = 1000000
NOW = 1798563600*S
CFG = dict(symbols=['QQQ','SPY'],account='paper-account-id',
           since=store.utc(NOW-86400*S),target='634829326',interval=15,shadow=True)


def quotes(t=NOW):
    return dict(quotes={k:{'t':store.utc(t-5000),'bp':300,'ap':301,'bs':20,'as':25}
                        for k in CFG['symbols']})


def fill(i,when=NOW-S):
    return dict(activity_type='FILL',side='buy',symbol='QQQ',qty='2',price='350.02',
                id='20261229-'+str(i),order_id='order-'+str(i),transaction_time=store.utc(when))


class Temporary(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root/'paper.db'
        self.connect()
        store.bind(self.db,CFG,NOW)

    def connect(self):
        self.db = store.open_db(self.path)
        self.addCleanup(self.db.close)

    def request(self,when=NOW):
        return store.request_page(self.db,store.micros(CFG['since']),when)

    def ingest(self,items,now=NOW):
        return store.accept_page(self.db,self.request(now),items,now)


class Configuration(Temporary):
    def test_scope_locked(self):
        for change in (dict(symbols=['SPY']),dict(account='other'),
                       dict(since=store.utc(NOW-100)),dict(interval=20)):
            with self.subTest(change=change),self.assertRaises(ValueError):
                store.bind(self.db,dict(CFG,**change),NOW)
        store.bind(self.db,dict(CFG,symbols=['SPY','QQQ']),NOW)

    def test_bad_config(self):
        for patch in (dict(interval=True),dict(interval=5),dict(interval=90),
                      dict(target='other'),dict(shadow=1),dict(account=''),
                      dict(symbols=[]),dict(symbols=['QQQ','QQQ']),
                      dict(symbols=['SPY?']),dict(endpoint='alternate')):
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                store.settings(dict(CFG,**patch))

    def test_dates_utc(self):
        self.assertEqual(store.micros('2026-01-01T00:00:00Z'),
                         store.micros('2025-12-31T19:00:00-05:00'))
        for raw in [NOW,NOW+1,NOW-100,NOW+999999]:
            self.assertEqual(store.micros(store.utc(raw)),raw)
        for value in ('2026-01-01',None,'bad'):
            with self.assertRaises(ValueError):
                store.micros(value)

    def test_decimal_boundary(self):
        self.assertEqual(store.money('0.0000010'),'0.000001')
        for val in (True,0,-1,'Infinity','NaN','0.00000000000001',10**13):
            with self.assertRaises(ValueError):
                store.money(val)

    def test_log_requires_transaction(self):
        with self.assertRaises(RuntimeError):
            store.log(self.db,NOW,'test',{})


class Book(Temporary):
    def test_unseen_rows(self):
        for i in range(1,6):
            now = NOW+i*S
            self.assertEqual(store.capture(self.db,CFG['symbols'],quotes(now),now),2)
        self.assertEqual(proof.audit(self.db)['quotes'],10)

    def test_repeats_not_credited(self):
        for i in range(5):
            n = store.capture(self.db,CFG['symbols'],quotes(),NOW+i*S)
            self.assertEqual(n,2 if i==0 else 0)
        report = proof.audit(self.db)
        self.assertEqual(report['sequence'],5)
        self.assertEqual(report['quotes'],2)

    def test_conflicting_book_rolls_back_batch(self):
        store.capture(self.db,CFG['symbols'],quotes(),NOW)
        data = quotes(NOW+S)
        data['quotes']['SPY'] = quotes()['quotes']['SPY']
        data['quotes']['SPY']['bp']=299
        with self.assertRaisesRegex(ValueError,'revision'):
            store.capture(self.db,CFG['symbols'],data,NOW+S)
        self.assertEqual(proof.audit(self.db)['quotes'],2)

    def test_stale_crossed_and_missing(self):
        cases = [
            dict(t=store.utc(NOW+1)),
            dict(t=store.utc(NOW-61*S)),
            dict(bs=0),
            dict(bs=True),
            dict(ap=298),
            dict(bp='NaN'),
        ]
        for change in cases:
            data = quotes()
            data['quotes']['SPY'].update(change)
            with self.assertRaises(ValueError):
                store.capture(self.db,CFG['symbols'],data,NOW)
        with self.assertRaises(ValueError):
            store.capture(self.db,['QQQ'],quotes(),NOW)
        self.assertEqual(proof.audit(self.db)['sequence'],0)

    def test_reversal(self):
        store.capture(self.db,CFG['symbols'],quotes(),NOW)
        with self.assertRaises(ValueError):
            store.capture(self.db,CFG['symbols'],quotes(NOW-1),NOW+1)

    def test_submicrosecond_change(self):
        for index in range(2):
            data = quotes()
            for item in data['quotes'].values():
                item['t']=item['t'][:-1]+f'00{index}Z'
            store.capture(self.db,CFG['symbols'],data,NOW+index)
        self.assertEqual(proof.audit(self.db)['quotes'],4)

    def test_random_duplicates(self):
        rng = random.Random(20261229)
        t = NOW
        for index in range(100):
            if rng.random()>.5:
                t = NOW+index*S
            store.capture(self.db,CFG['symbols'],quotes(t),NOW+index*S)
        total = self.db.execute('SELECT count(DISTINCT source) FROM tape').fetchone()[0]
        self.assertEqual(proof.audit(self.db)['quotes'],2*total)


class BrokerActivity(Temporary):
    def test_empty_page_is_not_a_fill(self):
        self.assertEqual(self.ingest([]),(0,False))
        self.assertEqual(proof.audit(self.db)['fills'],0)
        self.assertEqual(self.db.execute('SELECT watermark FROM progress').fetchone()[0],NOW)

    def test_fill_replay(self):
        self.assertEqual(self.ingest([fill(0)]),(1,False))
        self.assertEqual(self.ingest([fill(0)],NOW+30*S),(0,False))
        self.assertEqual(proof.audit(self.db)['fills'],1)

    def test_overlapping_windows(self):
        self.ingest([fill(0)])
        next_page = self.request(NOW+30*S)
        self.assertEqual(next_page['lower'],NOW-3600*S)
        late = fill(1,NOW-600*S)
        self.assertEqual(self.ingest([late,fill(0)],NOW+30*S),(1,False))
        report = proof.window(self.db,NOW-S,NOW+60*S,15)
        self.assertEqual(report['counts']['inserted_fills'],2)
        self.assertEqual(report['counts']['replayed_fills'],1)

    def test_nightly_deep_window(self):
        self.ingest([])
        self.assertFalse(self.request(NOW+31*S)['deep'])
        next_page = self.request(NOW+86401*S)
        self.assertTrue(next_page['deep'])
        self.assertEqual(next_page['lower'],store.micros(CFG['since']))

    def test_full_page_persists_across_restart(self):
        page = [fill(i) for i in range(100)]
        self.assertEqual(self.ingest(page),(100,True))
        token = page[-1]['id']
        self.db.close()
        self.connect()
        resumed = self.request(NOW+300*S)
        self.assertEqual(resumed['params']['page_token'],token)
        self.assertEqual(resumed['upper'],NOW)
        self.assertEqual(self.ingest([fill(100)],NOW+300*S),(1,False))
        self.assertNotIn('page_token',self.request(NOW+301*S)['params'])
        self.assertEqual(proof.audit(self.db)['fills'],101)

    def test_repeated_cursor(self):
        page = [fill(i) for i in range(100)]
        self.ingest(page)
        with self.assertRaisesRegex(ValueError,'cursor loop'):
            self.ingest(page,NOW+1)
        self.assertEqual(proof.audit(self.db)['fills'],100)

    def test_page_order_and_duplicates(self):
        for items in ([fill(1),fill(1)],[fill(1),fill(2,NOW-2*S)],
                      [fill(i) for i in range(101)],[fill(0,NOW+S)]):
            with self.assertRaises(ValueError):
                self.ingest(items)
        self.assertEqual(proof.audit(self.db)['fills'],0)

    def test_not_fill(self):
        for field in (dict(activity_type='DIV'),dict(side='unknown'),dict(price='-1'),
                      dict(qty='0'),dict(order_id='\n')):
            with self.assertRaises(ValueError):
                self.ingest([dict(fill(0),**field)])

    def test_conflicting_fill(self):
        self.ingest([fill(1)])
        with self.assertRaises(ValueError):
            self.ingest([fill(2),dict(fill(1),qty='900')],NOW+S)
        self.assertEqual(proof.audit(self.db)['fills'],1)

    def test_stale_request(self):
        previous = self.request()
        self.ingest([fill(1)])
        with self.assertRaises(ValueError):
            store.accept_page(self.db,previous,[fill(2)],NOW+S)

    def test_balance(self):
        self.ingest([fill(0),dict(fill(1),qty='0.5',side='sell')])
        positions = [dict(symbol='QQQ',qty='1.5',side='long')]
        self.assertEqual(store.compare_inventory(self.db,positions,NOW+1),0)
        self.assertEqual(store.compare_inventory(self.db,[],NOW+2),1)
        self.assertEqual(proof.audit(self.db)['fills'],2)

    def test_short_account(self):
        self.ingest([dict(fill(0),side='sell')])
        positions = [dict(symbol='QQQ',qty='-2',side='short')]
        self.assertEqual(store.compare_inventory(self.db,positions,NOW+1),0)
        with self.assertRaises(ValueError):
            store.compare_inventory(self.db,positions*2,NOW+2)
