import json
import os
import sqlite3
from unittest.mock import patch
from urllib.error import HTTPError

from observer import proof, runtime, setup, store
from observer.test_store import Temporary, quotes, fill, CFG, NOW, S


class Source:
    """A deterministic five-endpoint venue. Reject any unexpected network operation."""
    def __init__(self):
        self.now = NOW
        self.open = True
        self.account = CFG['account']
        self.last = []
        self.broker = []
        self.page = []
        self.skew = 0
        self.errors = {}
        self.stale = False
        self.back = 0

    def clock(self):
        return self.now

    def fetch(self,url,params):
        self.last.append(url)
        if url in self.errors:
            raise self.errors[url]
        if url==runtime.ACCOUNT:
            return dict(id=self.account,status='ACTIVE')
        if url==runtime.CLOCK:
            return dict(timestamp=store.utc(self.now+self.skew),is_open=self.open)
        if url==runtime.IEX:
            if params!={'feed':'iex','symbols':'QQQ,SPY'}:
                raise AssertionError('feed')
            return quotes(NOW if self.stale else self.now-self.back)
        if url==runtime.FILLS:
            return self.page
        if url==runtime.POSITIONS:
            return self.broker
        raise AssertionError('unapproved endpoint')


class Worker(Temporary):
    def setUp(self):
        super().setUp()
        self.source = Source()
        self.session = self.make()

    def make(self):
        return runtime.Session(self.db,CFG,self.source.fetch,self.source.clock)

    def tick(self,offset):
        self.source.now = NOW+offset*S
        return self.session.tick()

    def test_known_destinations(self):
        result = self.tick(0)
        self.assertEqual(result['state'],'polling')
        self.assertTrue(result['reconciled'])
        self.assertEqual(self.source.last,[runtime.ACCOUNT,runtime.CLOCK,runtime.IEX,
                                          runtime.FILLS,runtime.POSITIONS])
        self.assertEqual(proof.audit(self.db)['quotes'],2)
        with self.assertRaises(ValueError):
            runtime.provider(runtime.PAPER+'orders',{})
        with self.assertRaises(ValueError):
            runtime.provider(runtime.IEX,dict(feed='sip'))

    def test_bad_account_locks_every_feed(self):
        self.source.account='different'
        result = self.tick(0)
        self.assertEqual(result['state'],'degraded')
        self.assertFalse(result['reconciled'])
        self.assertEqual(self.source.last,[runtime.ACCOUNT])
        self.tick(1)
        self.assertEqual(self.source.last,[runtime.ACCOUNT])
        self.assertEqual(proof.audit(self.db)['quotes'],0)

    def test_disable_after_rotation(self):
        self.tick(0)
        self.source.account='other'
        self.source.last.clear()
        result = self.tick(61)
        self.assertEqual(self.source.last,[runtime.ACCOUNT])
        self.assertFalse(result['reconciled'])

    def test_independent_retry(self):
        self.source.errors[runtime.IEX]=TimeoutError('never log this detail')
        first = self.tick(0)
        self.assertEqual(first['feeds']['iex']['error'],'TimeoutError')
        self.assertNotIn('never log',json.dumps(first))
        self.assertEqual(first['feeds']['fills']['ok'],NOW)
        self.assertEqual(first['feeds']['iex']['due'],NOW+10*S)
        self.tick(10)
        self.assertEqual(self.source.last.count(runtime.IEX),2)
        self.source.errors.clear()
        for t in (30,45):
            result = self.tick(t)
            self.assertEqual(result['feeds']['iex']['error'],'recovering')
        result = self.tick(60)
        self.assertEqual(result['state'],'polling')
        self.assertEqual(self.db.execute('SELECT failures FROM outage').fetchone()[0],2)

    def test_rate_limit_respected_across_reopen(self):
        self.source.errors[runtime.FILLS]=HTTPError(
            runtime.FILLS,429,'slow',{'Retry-After':'120'},None)
        self.tick(0)
        self.session=self.make()
        self.source.last.clear()
        self.tick(70)
        self.assertNotIn(runtime.FILLS,self.source.last)
        self.assertIn(runtime.IEX,self.source.last)
        self.tick(120)
        self.assertIn(runtime.FILLS,self.source.last)

    def test_bad_hint(self):
        error = HTTPError(runtime.IEX,429,'slow',{'Retry-After':'later'},None)
        self.assertEqual(runtime.retry_hint(error),60)

    def test_market_close(self):
        self.source.open=False
        result = self.tick(0)
        self.assertFalse(result['open'])
        self.assertTrue(result['reconciled'])
        self.assertNotIn(runtime.IEX,self.source.last)
        self.source.open=True
        self.tick(60)
        self.assertIn(runtime.IEX,self.source.last)

    def test_clock_failure_isolated(self):
        self.source.skew=30*S
        result = self.tick(0)
        self.assertEqual(result['state'],'degraded')
        self.assertNotIn(runtime.IEX,self.source.last)
        self.assertIn(runtime.FILLS,self.source.last)

    def test_wall_clock_backwards(self):
        self.tick(0)
        with self.assertRaisesRegex(ValueError,'regression'):
            self.tick(-1)

    def test_backlog_defers_inventory(self):
        self.source.page=[fill(i) for i in range(100)]
        result = self.tick(0)
        self.assertFalse(result['reconciled'])
        self.assertNotIn(runtime.POSITIONS,self.source.last)
        self.source.page=[]
        self.source.broker=[dict(symbol='QQQ',qty='200',side='long')]
        self.assertTrue(self.tick(2)['reconciled'])

    def test_inventory_mismatch_records_but_blocks_pnl(self):
        self.source.page=[fill(1)]
        result = self.tick(0)
        self.assertFalse(result['reconciled'])
        self.assertEqual(proof.audit(self.db)['fills'],1)

    def test_atomic_health(self):
        for index in (0,31,62):
            result = self.tick(index)
            runtime.freeze(self.root,'state.json',result)
            self.assertEqual(json.loads((self.root/'state.json').read_bytes()),result)
        self.assertFalse(list(self.root.glob('*.partial')))

    def test_snapshots_rotate(self):
        self.tick(0)
        for day in range(10):
            runtime.rotate(self.db,self.root,NOW+day*runtime.DAY)
        paths = list(self.root.glob('paper-*.sqlite'))
        self.assertEqual(len(paths),7)
        for path in paths:
            with sqlite3.connect(path) as other:
                self.assertEqual(proof.audit(other)['quotes'],2)
            other.close()

    def test_restart_offline(self):
        self.tick(0)
        self.db.close()
        self.connect()
        self.session = self.make()
        self.tick(3)
        self.assertEqual(proof.audit(self.db)['quotes'],2)
        self.tick(16)
        self.assertEqual(proof.audit(self.db)['quotes'],4)


class Bootstrap(Temporary):
    def test_preflight(self):
        source = Source()
        with patch.object(setup,'now_us',source.clock):
            result = setup.preflight(source.fetch,CFG['symbols'],CFG['since'],NOW)
        self.assertEqual(result,source.account)

    def test_closed_preflight(self):
        source = Source()
        source.open=False
        source.stale=True
        source.now+=86400*S
        account = setup.preflight(source.fetch,CFG['symbols'],CFG['since'],source.now)
        self.assertEqual(account,source.account)

    def test_bad_clock_preflight(self):
        source = Source()
        source.skew = -60*S
        with self.assertRaises(RuntimeError):
            setup.preflight(source.fetch,CFG['symbols'],CFG['since'],source.now)

    def test_secret_modes(self):
        with patch.dict(os.environ,{},clear=True):
            for name in runtime.CREDENTIALS:
                setup.private_file(self.root/name,b'offline-fixture')
            runtime.credentials(self.root)
            for name in runtime.CREDENTIALS:
                self.assertEqual(os.environ[name],'offline-fixture')
            (self.root/runtime.CREDENTIALS[0]).chmod(0o644)
            with self.assertRaises(ValueError):
                runtime.credentials(self.root)

    def test_existing_configuration_remains_intact(self):
        path = self.root/'config.json'
        setup.private_file(path,b'{}')
        with self.assertRaises(FileExistsError):
            setup.private_file(path,b'different')
        self.assertEqual(path.read_bytes(),b'{}')

    def test_no_symlink(self):
        dest = self.root/'link'
        dest.symlink_to(self.root/'elsewhere')
        with self.assertRaises(FileExistsError):
            setup.private_file(dest,b'data')
        self.assertFalse((self.root/'elsewhere').exists())
