"""Single-writer, no-listener paper collector. All provider calls use RSI's GET client."""
import fcntl
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import threading
import time
from pathlib import Path

from intelligence import reconcile, evaluate
from paper_shadow import DATA, PAPER, get, initialize, number, poll_chat, poll_fills, quotes, stamp
from scorpion_paper import parser
from research import publish
from trust import fingerprint
from shadow05.journal import observe, open_store, backup
from shadow05.metrics import name


def environment(folder, chat):
    keys = ['APCA_API_KEY_ID','APCA_API_SECRET_KEY']
    if chat:
        keys.append('SCORPION_DISCORD_BOT_TOKEN')
    for key in keys:
        raw = (Path(folder)/key).read_text().strip()
        if not raw or len(raw)>4096 or not raw.isascii() or not raw.isprintable():
            raise ValueError('credential format')
        os.environ[key] = raw


def configure(cfg):
    if cfg['system'] not in ('mff','stock','hive') or cfg['shadow'] is not True:
        raise ValueError('paper scope')
    if cfg['feed'] not in ('iex','sip'):
        raise ValueError('feed')
    symbols = cfg['stocks']+cfg['options']
    if not 1<=len(symbols)<=100 or len(set(symbols))!=len(symbols):
        raise ValueError('watchlist')
    if any(not re.fullmatch('[A-Z0-9.]{1,32}',s) for s in symbols):
        raise ValueError('symbol')
    if type(cfg['discord']) is not bool:
        raise ValueError('chat flag')
    name(cfg['account'])
    stamp(cfg['start'])
    if cfg['discord']:
        for key in ('channel','author','after_message'):
            if not re.fullmatch('[0-9]{1,22}',cfg[key]):
                raise ValueError('discord scope')
    return cfg


def iex(db, symbols, fetch, clock):
    # Keep single-exchange data out of consolidated-book experiments.
    reply = fetch(DATA+'v2/stocks/quotes/latest',dict(symbols=','.join(symbols),feed='iex'))
    now = clock()
    captured = []
    for symbol in symbols:
        row = reply['quotes'][symbol]
        lag = now-stamp(row['t']).timestamp()
        if not 0<=lag<=60 or number(row['bp'])>number(row['ap']):
            raise ValueError('invalid quote')
        for key in ('bs','as'):
            if type(row[key]) is not int or not 0<row[key]<=10**9:
                raise ValueError('displayed size')
        captured.append((symbol,int(now*1000000),row['t'],str(row['bp']),
                         str(row['ap']),row['bs'],row['as'],'iex'))
    with db:
        db.executemany('INSERT INTO tape VALUES(?,?,?,?,?,?,?,?)',captured)
    return len(captured)


def ring(db, destination):
    destination = Path(destination)
    temp = destination.with_suffix('.partial')
    temp.unlink(missing_ok=True)
    target = sqlite3.connect(temp)
    try:
        db.backup(target)
        if target.execute('PRAGMA quick_check').fetchall()!=[('ok',)]:
            raise ValueError('corrupt snapshot')
    finally:
        target.close()
    temp.replace(destination)


class Collector:
    def __init__(self, root, cfg, fetch=get, clock=time.time, parse=None):
        self.cfg = configure(cfg)
        self.root = root
        self.clock = clock
        self.fetch = fetch
        self.parse = parse
        self.journal = sqlite3.connect(root/'paper.db')
        self.store = open_store(root/'observations.db')
        try:
            self.setup()
        except BaseException:
            self.close()
            raise

    def setup(self):
        db = self.journal
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA synchronous=FULL')
        if db.execute('PRAGMA quick_check').fetchall()!=[('ok',)]:
            raise ValueError('invalid journal')
        db.executescript("""
            CREATE TABLE IF NOT EXISTS pins(scope TEXT PRIMARY KEY, proof TEXT);
            CREATE TABLE IF NOT EXISTS tape(
                symbol TEXT, received INTEGER, source TEXT, bid TEXT, ask TEXT,
                bs INTEGER, offers INTEGER, feed TEXT,
                PRIMARY KEY(symbol,received,source)) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS tape_time ON tape(received);
            CREATE TABLE IF NOT EXISTS service_state(
                feed TEXT PRIMARY KEY, last_ok INTEGER, due INTEGER, seen INTEGER, error TEXT);
        """)
        scope = {k:self.cfg[k] for k in ('system','feed','discord','account','start')}
        with db:
            db.execute("INSERT OR IGNORE INTO pins VALUES('scope',?)",(fingerprint(scope),))
            if db.execute("SELECT proof FROM pins WHERE scope='scope'").fetchone()[0]!=fingerprint(scope):
                raise ValueError('changed collection scope')
        defaults = dict(channel='0',author='0',after_message='0')
        initialize(db,dict(defaults,**self.cfg))
        if self.cfg['discord'] and self.parse is None:
            raise ValueError('parser required')

    def close(self):
        self.journal.close()
        self.store.close()

    def market(self,kind):
        if self.fetch(PAPER+'clock',{})['is_open'] is not True:
            return 0
        if kind=='stocks' and self.cfg['feed']=='iex':
            return iex(self.journal,self.cfg['stocks'],self.fetch,self.clock)
        return quotes(self.journal,self.cfg,kind,self.fetch)

    def jobs(self):
        jobs = {
            'fills':lambda:poll_fills(self.journal,self.cfg,self.fetch),
            'positions':lambda:reconcile(self.journal,self.fetch),
        }
        for kind in ('stocks','options'):
            if self.cfg[kind]:
                jobs[kind] = lambda kind=kind:self.market(kind)
        if self.cfg['discord']:
            jobs['chat'] = lambda:poll_chat(self.journal,self.cfg,self.parse,self.fetch)
        return jobs

    def tick(self):
        now = int(self.clock())
        db = self.journal
        status = {}
        for feed,job in self.jobs().items():
            last,due,seen,error = db.execute(
                'SELECT last_ok,due,seen,error FROM service_state WHERE feed=?',
                (feed,)).fetchone() or (0,0,0,'startup')
            if due>now+600 or last>now:
                raise ValueError('clock step')
            if now>=due:
                try:
                    count = job()
                    error = None
                    last = int(self.clock())
                    seen += count
                except (sqlite3.Error,MemoryError):
                    raise
                except Exception as exc:
                    error = type(exc).__name__
                due = observe(self.store,self.cfg['system'],feed,error is None,int(self.clock()))
                if not error and feed in ('fills','chat') and count==100:
                    error = 'backlog'
                    due = now+2
                elif not error and feed in ('stocks','options') and not count:
                    due = now+60
                with db:
                    db.execute('INSERT OR REPLACE INTO service_state VALUES(?,?,?,?,?)',
                               (feed,last,due,seen,error))
            status[feed] = dict(last_ok=last,next_due=due,observations=seen,error=error)
        faults = self.store.execute('SELECT count(*) FROM failures').fetchone()[0]
        now = int(self.clock())
        healthy = not faults and all(not v['error'] and now-v['last_ok']<=150
                                     for v in status.values())
        if healthy and self.cfg['discord'] and self.cfg.get('book'):
            evaluate(db,json.loads(Path(self.cfg['book']).read_bytes()),now)
        head = db.execute('SELECT max(received) FROM tape').fetchone()[0]
        result = dict(shadow=True,heartbeat=now,system=self.cfg['system'],
                      feed=self.cfg['feed'],feeds=status,open_incidents=faults,
                      last_quote_us=head,state='polling' if healthy else 'degraded')
        publish(self.root/'health.json',result)
        return result

    def maintain(self):
        day = int(self.clock())//86400
        target = self.root/f'paper-{day}.sqlite'
        audit = self.root/f'metrics-{day}.sqlite'
        if not target.exists():
            ring(self.journal,target)
        if not audit.exists():
            backup(self.store,audit)
        for prefix in ('paper','metrics'):
            for file in self.root.glob(prefix+'-*.sqlite'):
                date = file.stem.split('-')[-1]
                if date.isdigit() and int(date)<day-6:
                    file.unlink()
                    file.with_suffix('.checkpoint').unlink(missing_ok=True)


def notify(body):
    address = os.environ.get('NOTIFY_SOCKET')
    if address:
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as channel:
            channel.sendto(body.encode(),address.replace('@','\0',1) if address.startswith('@') else address)


def serve(cfg, root):
    configure(cfg)
    environment(os.environ['CREDENTIALS_DIRECTORY'],cfg['discord'])
    parse = None
    if cfg['discord']:
        parse,channel = parser(Path(cfg['mff']))
        if channel!=cfg['channel']:
            raise ValueError('channel does not match parser')
    stop = threading.Event()
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:stop.set())
    with (root/'collector.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        worker = Collector(root,cfg,parse=parse)
        try:
            notify('READY=1')
            day = None
            while not stop.is_set():
                if shutil.disk_usage(root).free<512*1024**2:
                    publish(root/'health.json',dict(state='storage_pressure',shadow=True,
                                                   heartbeat=int(time.time())))
                    raise RuntimeError('disk reserve')
                worker.tick()
                current = int(time.time())//86400
                if day!=current:
                    worker.maintain()
                    day = current
                notify('WATCHDOG=1')
                stop.wait(2)
        finally:
            worker.close()
