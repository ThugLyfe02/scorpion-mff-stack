import json
import sqlite3
from unittest.mock import patch

from observer import runtime, proof, setup, store
from observer.test_store import CFG, Temporary, S, NOW, fill, quotes
from observer.test_runtime import Source


class Audit(Temporary):
    def setUp(self):
        super().setUp()
        self.source = Source()
        self.worker = runtime.Session(self.db,CFG,self.source.fetch,self.source.clock)

    def tick(self,second):
        self.source.now=NOW+second*S
        self.worker.tick()
        return proof.capture(self.db,CFG,self.source.now)

    def test_two_independent_connections(self):
        self.tick(0)
        first = proof.inspect(self.root,CFG,NOW+S)
        self.assertEqual(first['state'],'baseline')
        for i in range(15,121,15):
            self.tick(i)
        second = proof.inspect(self.root,CFG,NOW+121*S)
        self.assertEqual(second['state'],'open_verified')
        self.assertEqual(second['new_iex'],dict(QQQ=8,SPY=8))
        self.assertEqual(second['new_paper_fills'],0)
        self.assertTrue(second['fill_poll_advanced'])
        self.assertEqual(second['last_day']['counts']['fills'],5)
        self.assertEqual(second['last_day']['counts']['quote_rows'],18)
        self.assertEqual(proof.audit(self.db,second['head'])['quotes'],18)

    def test_live_fill_difference(self):
        first = self.tick(0)
        self.source.page=[fill(1,NOW+5*S)]
        self.source.broker=[dict(symbol='QQQ',qty='2',side='long')]
        second = self.tick(91)
        result = proof.compare(first,second)
        self.assertEqual(result['new_paper_fills'],1)
        third = self.tick(181)
        self.assertEqual(proof.compare(second,third)['new_paper_fills'],0)

    def test_closed_session_polling(self):
        self.source.open=False
        first = self.tick(0)
        second = self.tick(120)
        result = proof.compare(first,second)
        self.assertEqual(result['state'],'closed_polling')
        self.assertEqual(result['new_iex'],{'SPY':0,'QQQ':0})

    def test_repeated_provider_quotes(self):
        first = self.tick(0)
        self.source.stale=True
        second = self.tick(31)
        result = proof.compare(first,second)
        self.assertEqual(result['state'],'degraded')
        self.assertIn('no_new_QQQ',result['issues'])

    def test_no_work_heartbeat(self):
        first = self.tick(0)
        second = proof.capture(self.db,CFG,NOW+240*S)
        result = proof.compare(first,second)
        self.assertIn('no_commit',result['issues'])
        self.assertIn('fill_poll_stalled',result['issues'])
        self.assertIn('account_stale',result['issues'])

    def test_forked_checkpoint(self):
        before = self.tick(0)
        after = dict(before,head='1'*64,at=NOW+S)
        with self.assertRaisesRegex(ValueError,'fork'):
            proof.compare(before,after)
        with self.assertRaisesRegex(ValueError,'ancestor'):
            proof.anchored(self.db,after)

    def test_checkpoint_scope(self):
        before = self.tick(0)
        after = self.tick(120)
        with self.assertRaises(ValueError):
            proof.compare(before,dict(after,scope='other'))
        with self.assertRaises(ValueError):
            proof.compare(after,before)
        with self.assertRaises(ValueError):
            proof.compare(before,dict(after,fills=-1))

    def test_missing_aggregate(self):
        self.tick(0)
        self.db.execute('DELETE FROM runs WHERE seq=2')
        with self.assertRaisesRegex(ValueError,'gap'):
            proof.audit(self.db)

    def test_changed_bid(self):
        self.tick(0)
        self.db.execute("UPDATE tape SET bid='9'")
        with self.assertRaisesRegex(ValueError,'quote mismatch'):
            proof.audit(self.db)

    def test_missing_activity(self):
        self.source.page=[fill(1)]
        self.tick(0)
        self.db.execute("DELETE FROM events WHERE kind='fill'")
        with self.assertRaisesRegex(ValueError,'fill mismatch'):
            proof.audit(self.db)

    def test_changed_position(self):
        self.tick(0)
        self.db.execute('UPDATE positions_audit SET mismatches=99')
        with self.assertRaisesRegex(ValueError,'inventory'):
            proof.audit(self.db)

    def test_modified_log(self):
        self.tick(0)
        self.db.execute("UPDATE runs SET body='{}' WHERE seq=1")
        with self.assertRaisesRegex(ValueError,'modification'):
            proof.audit(self.db)

    def test_untracked_row(self):
        self.tick(0)
        self.db.execute("INSERT INTO events VALUES('fill','bogus','{}')")
        with self.assertRaisesRegex(ValueError,'untracked'):
            proof.audit(self.db)

    def test_external_pin(self):
        self.tick(0)
        pin = proof.audit(self.db)['head']
        self.tick(15)
        with self.assertRaisesRegex(ValueError,'checkpoint'):
            proof.audit(self.db,pin)

    def test_read_only(self):
        self.tick(0)
        reader = proof.read_only(self.path)
        self.addCleanup(reader.close)
        with self.assertRaises(sqlite3.OperationalError):
            reader.execute('DELETE FROM tape')

    def test_poll_coverage_includes_missing_intervals(self):
        self.tick(0)
        self.tick(121)
        self.tick(370)
        report = proof.window(self.db,NOW,NOW+480*S,15)
        self.assertEqual(report['observed_buckets'],3)
        self.assertEqual(report['full_buckets'],4)
        self.assertEqual(report['fill_poll_coverage'],.75)
        self.assertEqual(report['maximum_gap_seconds']['fills'],249)

    def test_no_zero_on_empty(self):
        report = proof.window(self.db,NOW,NOW+S,15)
        self.assertIsNone(report['fill_poll_coverage'])
        self.assertIsNone(proof.latency([])['p95_ms'])

    def test_wait_rejects_old_report(self):
        runtime.freeze(self.root,'proof.json',dict(checked_at=NOW,state='open_verified',
                                                  fill_poll_advanced=True,observed_seconds=120))
        with patch.object(setup.time,'monotonic',side_effect=[0,1,3]),patch.object(setup.time,'sleep'):
            with self.assertRaises(RuntimeError):
                setup.wait_for_proof(self.root,NOW+1,2)


class DayQualification(Temporary):
    def test_simulated_full_day(self):
        from observer import readiness
        source = Source()
        session = runtime.Session(self.db,CFG,source.fetch,source.clock)
        for offset in range(0,86400,30):
            source.now = NOW+offset*S
            source.open = 18000<=offset<41400
            session.tick()
        report = readiness.qualify(self.db,CFG,NOW+runtime.DAY)
        self.assertTrue(report['meets_sampling_target'],report)
        self.assertEqual(report['symbols']['SPY']['open_minutes'],390)
        self.assertEqual(report['paper_fills'],0)
        with self.db:
            self.db.execute("DELETE FROM tape WHERE symbol='SPY'")
        report = readiness.qualify(self.db,CFG,NOW+runtime.DAY)
        self.assertIn('open_gap_SPY',report['issues'])

    def test_no_false_24h(self):
        from observer import readiness
        source = Source()
        worker = runtime.Session(self.db,CFG,source.fetch,source.clock)
        worker.tick()
        report = readiness.qualify(self.db,CFG,NOW+120*S)
        self.assertFalse(report['meets_sampling_target'])
        self.assertIn('less_than_one_day',report['issues'])
        self.assertIn('clock_coverage',report['issues'])

    def test_stopped_clock_expires(self):
        from observer import readiness
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            store.log(self.db,NOW,'clock',dict(open=True))
        spans = readiness.timeline(self.db,NOW,NOW+600*S)
        expected,coverage = readiness.session_buckets(spans,NOW,NOW+600*S)
        self.assertEqual(expected,{0,1})
        self.assertEqual(coverage,.2)
