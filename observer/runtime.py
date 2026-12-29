"""Alpaca paper and IEX sampling with fixed GET-only endpoint allowlist."""
import argparse
import fcntl
import json
import os
import shutil
import signal
import sqlite3
import socket
import threading
import time
from pathlib import Path

from paper_shadow import DATA, PAPER, get
from observer import store

ACCOUNT = PAPER+'account'
FILLS = PAPER+'account/activities/FILL'
CLOCK = PAPER+'clock'
POSITIONS = PAPER+'positions'
IEX = DATA+'v2/stocks/quotes/latest'
SECOND = 10**6
DAY = SECOND*86400
CREDENTIALS = ('APCA_API_KEY_ID','APCA_API_SECRET_KEY')


def now_us():
    return time.time_ns()//1000


def credentials(root):
    values = {}
    for name in CREDENTIALS:
        path = Path(root)/name
        if path.is_symlink() or not path.is_file():
            raise ValueError('credential path')
        if path.stat().st_mode&0o077:
            raise ValueError('credential permissions')
        raw = path.read_text().strip()
        if not 8<=len(raw)<=256 or not raw.isascii() or not raw.isprintable() or ' ' in raw:
            raise ValueError('credential format')
        values[name]=raw
    os.environ.update(values)


def provider(url, params):
    if url not in {ACCOUNT,FILLS,CLOCK,POSITIONS,IEX}:
        raise ValueError('unknown endpoint')
    if url==IEX and params.get('feed')!='iex':
        raise ValueError('source')
    return get(url,params)


def account(fetch, expected):
    row = fetch(ACCOUNT,{})
    if row.get('id')!=expected:
        raise ValueError('account changed')
    if row.get('status')!='ACTIVE':
        raise ValueError('inactive account')


def freeze(root, filename, data):
    stage = root/('.'+filename+'.partial')
    stage.unlink(missing_ok=True)
    with stage.open('xb') as stream:
        stream.write(store.wire(data))
        stream.flush()
        os.fsync(stream.fileno())
    stage.replace(root/filename)
    fd = os.open(root,os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def notify(message):
    address = os.getenv('NOTIFY_SOCKET')
    if address:
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as link:
            dest = address.replace('@','\0',1) if address.startswith('@') else address
            link.sendto(message.encode(),dest)


def schedule(db, feed, now, error, period, retry_after=0):
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT last_ok,opened,attempts,streak FROM retry WHERE feed=?',
                         (feed,)).fetchone()
        ok,opened,attempts,streak = row or (0,None,0,0)
        if now<ok or (opened and now<opened):
            raise ValueError('clock regression')
        if error:
            opened = opened or now
            streak = 0
            attempts += 1
            period = max(min(300,5*2**min(attempts,6)),retry_after)
            store.log(db,now,'failure',dict(feed=feed,reason=error,attempt=attempts))
        else:
            ok = now
            if opened:
                streak += 1
                if streak>=3:
                    db.execute('INSERT INTO outage(feed,opened,closed,failures) VALUES(?,?,?,?)',
                               (feed,opened,now,attempts))
                    store.log(db,now,'restored',dict(feed=feed,opened=opened,attempts=attempts))
                    opened = None
                    attempts = streak = 0
                else:
                    error='recovering'
        due = now+period*SECOND
        db.execute('INSERT OR REPLACE INTO retry VALUES(?,?,?,?,?,?,?)',
                   (feed,due,ok,opened,attempts,streak,error))
        return due


def retry_hint(exc):
    if getattr(exc,'code',0)!=429:
        return 0
    try:
        value = int(exc.headers['Retry-After'])
    except (AttributeError,ValueError,KeyError,TypeError):
        return 60
    return min(86400,max(1,value))


def status(db,now):
    data = {}
    for feed,due,ok,opened,attempts,streak,error in db.execute('SELECT * FROM retry ORDER BY feed'):
        data[feed]=dict(ok=ok,due=due,opened=opened,failures=attempts,
                        successes_since_error=streak,error=error)
    newest = db.execute("SELECT body FROM runs WHERE channel='clock' ORDER BY seq DESC LIMIT 1").fetchone()
    opened = json.loads(newest[0])['open'] if newest else None
    needed = ['clock','account','fills','positions']
    if opened is True:
        needed.append('iex')
    healthy = all(
        k in data and data[k]['error'] is None and data[k]['ok']>0
        and 0<=now-data[k]['ok']<=180*SECOND for k in needed)
    caught_up = db.execute('SELECT token IS NULL FROM progress').fetchone()[0]
    mismatch = db.execute('SELECT mismatches FROM positions_audit ORDER BY received DESC LIMIT 1').fetchone()
    latest = db.execute('SELECT max(received) FROM tape').fetchone()[0]
    seq,proof = store.head(db)
    return dict(schema=1,shadow=True,heartbeat=now,open=opened,feeds=data,latest_quote=latest,
                state='polling' if healthy and caught_up else 'degraded',
                reconciled=bool(healthy and caught_up and mismatch and not mismatch[0]),
                sequence=seq,head=proof)


class Session:
    def __init__(self, db, cfg, fetch=provider, clock=now_us):
        self.db = db
        self.config = store.settings(cfg)
        self.fetch = fetch
        self.clock = clock
        self.open = None
        self.trusted = False
        self.interval = cfg['interval']
        self.previous = clock()
        store.bind(db,cfg,self.previous)

    def check_account(self):
        self.trusted = False
        account(self.fetch,self.config['account'])
        self.trusted = True
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            store.log(self.db,self.clock(),'account',dict(matches=True))
        return 60

    def market_clock(self):
        self.open = None
        clock = self.fetch(CLOCK,{})
        received = self.clock()
        skew = received-store.micros(clock['timestamp'])
        if abs(skew)>10*SECOND or type(clock['is_open']) is not bool:
            raise ValueError('market clock')
        self.open = clock['is_open']
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            store.log(self.db,received,'clock',dict(open=self.open,skew_us=skew))
        return 30 if self.open else 60

    def sample(self):
        tickers = self.config['symbols']
        response = self.fetch(IEX,dict(feed='iex',symbols=','.join(tickers)))
        store.capture(self.db,tickers,response,self.clock())
        return self.interval

    def fills(self):
        window = store.request_page(self.db,store.micros(self.config['since']),self.clock())
        payload = self.fetch(FILLS,window['params'])
        _,more = store.accept_page(self.db,window,payload,self.clock())
        return 2 if more else 30

    def inventory(self):
        rows = self.fetch(POSITIONS,{})
        store.compare_inventory(self.db,rows,self.clock())
        return 90

    def invoke(self, feed, call, initial=False):
        now = self.clock()
        row = self.db.execute('SELECT next_due,opened FROM retry WHERE feed=?',(feed,)).fetchone()
        if row and now<row[0] and (not initial or row[1] is not None):
            return
        try:
            period = call()
        except (sqlite3.Error,MemoryError):
            raise
        except Exception as exc:
            code = getattr(exc,'code',None)
            tag = 'HTTP'+str(code) if type(code) is int else type(exc).__name__
            schedule(self.db,feed,self.clock(),tag,0,retry_hint(exc))
        else:
            schedule(self.db,feed,self.clock(),None,period)

    def tick(self):
        now = self.clock()
        if now<self.previous:
            raise ValueError('host clock regression')
        self.previous = now
        self.invoke('account',self.check_account,not self.trusted)
        if self.trusted:
            self.invoke('clock',self.market_clock,self.open is None)
            if self.open:
                self.invoke('iex',self.sample)
            self.invoke('fills',self.fills)
            if self.db.execute('SELECT token FROM progress').fetchone()[0] is None:
                self.invoke('positions',self.inventory)
        return status(self.db,self.clock())


def rotate(db, root, now):
    day = now//DAY
    target = root/f'paper-{day}.sqlite'
    if target.exists():
        return
    temp = root/'snapshot.partial'
    temp.unlink(missing_ok=True)
    dest = sqlite3.connect(temp)
    try:
        db.backup(dest,pages=512,progress=lambda *_:notify('WATCHDOG=1'))
        if dest.execute('PRAGMA quick_check').fetchone()!=('ok',):
            raise ValueError('backup check')
        if store.head(dest)!=store.head(db):
            raise ValueError('inconsistent backup')
    finally:
        dest.close()
    temp.replace(target)
    for old in root.glob('paper-*.sqlite'):
        suffix = old.stem[6:]
        if suffix.isdigit() and int(suffix)<day-6:
            old.unlink()


def serve(root,cfg):
    stop = threading.Event()
    for signum in (signal.SIGTERM,signal.SIGINT):
        signal.signal(signum,lambda *_:stop.set())
    with (root/'observer.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        db = store.open_db(root/'paper.db')
        try:
            session = Session(db,cfg)
            notify('READY=1')
            while not stop.is_set():
                now = now_us()
                reserve = max(512*1024**2,2*(root/'paper.db').stat().st_size)
                if shutil.disk_usage(root).free<reserve:
                    freeze(root,'status.json',dict(state='storage_pressure',heartbeat=now,shadow=True))
                    raise RuntimeError('disk reserve')
                report = session.tick()
                freeze(root,'status.json',report)
                notify('WATCHDOG=1')
                rotate(db,root,now)
                stop.wait(2)
        finally:
            db.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('config',type=Path)
    parser.add_argument('state',type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    credentials(Path(os.environ['CREDENTIALS_DIRECTORY']))
    serve(args.state,json.loads(args.config.read_bytes()))


if __name__=='__main__':
    main()
