"""Durable read-only observation journal compatible with RSI 0.5 events and tape."""
import datetime as dt
import hashlib
import json
import re
import sqlite3
from decimal import Decimal
from pathlib import Path

from paper_shadow import number, stamp, put

GENESIS = '0'*64
MAX_US = 2**63-1


def wire(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(wire(value)).hexdigest()


def us(value):
    if type(value) is not int or not 0<value<=MAX_US:
        raise ValueError('time bounds')
    return value


def micros(raw):
    if not isinstance(raw,str) or len(raw)>64:
        raise ValueError('timestamp')
    epoch = dt.datetime(1970,1,1,tzinfo=dt.timezone.utc)
    delta = stamp(raw)-epoch
    return us((delta.days*86400+delta.seconds)*1000000+delta.microseconds)


def utc(value):
    epoch = dt.datetime(1970,1,1,tzinfo=dt.timezone.utc)
    return (epoch+dt.timedelta(microseconds=us(value))).isoformat().replace('+00:00','Z')


def identifier(value):
    if type(value) is not str or not re.fullmatch(r'[A-Za-z0-9._:-]{1,160}',value):
        raise ValueError('identifier')
    return value


def money(value):
    if type(value) not in (int,float,str):
        raise ValueError('numeric type')
    if len(str(value))>48:
        raise ValueError('precision')
    amount = number(value)
    if amount.as_tuple().exponent < -12:
        raise ValueError('unsupported precision')
    return format(amount.normalize(),'f')


def symbols(items):
    if not isinstance(items,list) or not 1<=len(items)<=50:
        raise ValueError('symbol count')
    if any(not isinstance(k,str) or not re.fullmatch('[A-Z][A-Z.]{0,9}',k) for k in items):
        raise ValueError('stock symbol')
    if len(set(items))!=len(items):
        raise ValueError('duplicate symbol')
    return sorted(items)


def settings(cfg):
    if set(cfg)!={'symbols','account','since','target','interval','shadow'}:
        raise ValueError('config schema')
    if cfg['shadow'] is not True or cfg['target']!='634829326':
        raise ValueError('wrong deployment')
    if type(cfg['interval']) is not int or not 10<=cfg['interval']<=60:
        raise ValueError('interval')
    identifier(cfg['account'])
    micros(cfg['since'])
    return dict(cfg,symbols=symbols(cfg['symbols']))


def open_db(path):
    db = sqlite3.connect(path, timeout=10)
    db.execute('PRAGMA journal_mode=WAL')
    db.execute('PRAGMA synchronous=FULL')
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA busy_timeout=10000')
    if db.execute('PRAGMA quick_check').fetchone()!=('ok',):
        db.close()
        raise ValueError('journal damaged')
    db.executescript("""
    CREATE TABLE IF NOT EXISTS events(
      kind TEXT, id TEXT, payload TEXT NOT NULL, PRIMARY KEY(kind,id)
    );
    CREATE TABLE IF NOT EXISTS cursors(kind TEXT PRIMARY KEY,value TEXT);
    CREATE TABLE IF NOT EXISTS health(kind TEXT PRIMARY KEY,seen INTEGER,error TEXT);
    CREATE TABLE IF NOT EXISTS tape(
      symbol TEXT,received INTEGER,source TEXT,bid TEXT,ask TEXT,
      bs INTEGER,offers INTEGER,feed TEXT,
      PRIMARY KEY(symbol,received,source)
    ) WITHOUT ROWID;
    CREATE UNIQUE INDEX IF NOT EXISTS unique_iex
      ON tape(symbol,source) WHERE feed='iex';
    CREATE INDEX IF NOT EXISTS tape_receipt ON tape(received);
    CREATE TABLE IF NOT EXISTS identity(
      slot INTEGER PRIMARY KEY CHECK(slot=1), config TEXT, created INTEGER
    );
    CREATE TABLE IF NOT EXISTS progress(
      slot INTEGER PRIMARY KEY CHECK(slot=1), watermark INTEGER,
      lower_bound INTEGER, ceiling INTEGER, token TEXT, pages INTEGER,
      last_deep INTEGER, deep INTEGER
    );
    CREATE TABLE IF NOT EXISTS page_tokens(
      token TEXT PRIMARY KEY
    );
    CREATE TABLE IF NOT EXISTS activity_time(
      id TEXT PRIMARY KEY, broker INTEGER, received INTEGER
    );
    CREATE INDEX IF NOT EXISTS by_receipt ON activity_time(received);
    CREATE TABLE IF NOT EXISTS runs(
      seq INTEGER PRIMARY KEY,received INTEGER,channel TEXT,body TEXT,
      previous TEXT,head TEXT UNIQUE
    );
    CREATE INDEX IF NOT EXISTS by_feed ON runs(channel,received);
    CREATE TABLE IF NOT EXISTS retry(
      feed TEXT PRIMARY KEY, next_due INTEGER,last_ok INTEGER,
      opened INTEGER,attempts INTEGER,streak INTEGER,error TEXT
    );
    CREATE TABLE IF NOT EXISTS outage(
      id INTEGER PRIMARY KEY,feed TEXT,opened INTEGER,closed INTEGER,failures INTEGER
    );
    CREATE TABLE IF NOT EXISTS positions_audit(
      received INTEGER PRIMARY KEY, broker_count INTEGER,
      journal_count INTEGER,mismatches INTEGER
    );
    CREATE TABLE IF NOT EXISTS marks(
      seq INTEGER PRIMARY KEY,received INTEGER,head TEXT,report TEXT
    );
    """)
    return db


def bind(db, cfg, now):
    scope = digest(settings(cfg))
    start = micros(cfg['since'])
    if start>us(now):
        raise ValueError('future start')
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('INSERT OR IGNORE INTO identity VALUES(1,?,?)',(scope,now))
        if db.execute('SELECT config FROM identity').fetchone()[0]!=scope:
            raise ValueError('account or scope changed')
        db.execute('INSERT OR IGNORE INTO progress VALUES(1,?,NULL,NULL,NULL,0,0,0)',(start,))


def head(db):
    return db.execute('SELECT seq,head FROM runs ORDER BY seq DESC LIMIT 1').fetchone() or (0,GENESIS)


def log(db, received, channel, body):
    if not db.in_transaction:
        raise RuntimeError('explicit transaction required')
    seq,prior = head(db)
    token = digest([seq+1,us(received),channel,body,prior])
    db.execute('INSERT INTO runs VALUES(?,?,?,?,?,?)',
               (seq+1,received,channel,wire(body).decode(),prior,token))
    return token


def read_book(row, now):
    source = micros(row['t'])
    if not 0<=us(now)-source<=60000000:
        raise ValueError('quote clock')
    bid = money(row['bp'])
    ask = money(row['ap'])
    if Decimal(bid)>Decimal(ask):
        raise ValueError('crossed quote')
    for field in ('bs','as'):
        if type(row[field]) is not int or not 0<row[field]<=10**9:
            raise ValueError('invalid size')
    return [row['t'],bid,ask,row['bs'],row['as']]


def capture(db, requested, response, now):
    books = response['quotes']
    wanted = symbols(requested)
    if sorted(books)!=wanted:
        raise ValueError('incomplete IEX batch')
    rows = []
    repeats = 0
    with db:
        db.execute('BEGIN IMMEDIATE')
        for ticker in wanted:
            item = read_book(books[ticker],now)
            old = db.execute(
                "SELECT source,bid,ask,bs,offers FROM tape WHERE symbol=? AND feed='iex' "
                "ORDER BY received DESC LIMIT 1",(ticker,)).fetchone()
            if old:
                if item[0]==old[0]:
                    if list(old)!=item:
                        raise ValueError('quote revision')
                    repeats+=1
                    continue
                if micros(item[0])<micros(old[0]):
                    raise ValueError('quote reversal')
            db.execute("INSERT INTO tape VALUES(?,?,?,?,?,?,?,'iex')",(ticker,now,*item))
            rows.append([ticker,*item])
        log(db,now,'iex',dict(inserted=len(rows),repeated=repeats,
                              digest=digest(rows),symbols=wanted))
    return len(rows)


def normalize_fill(raw, lower, upper, now):
    if raw['activity_type']!='FILL' or raw['side'] not in ('buy','sell'):
        raise ValueError('fill scope')
    when = micros(raw['transaction_time'])
    if not lower<=when<=upper or when>now:
        raise ValueError('fill clock')
    ref = identifier(raw['id'])
    row = dict(order_id=identifier(raw['order_id']),symbol=identifier(raw['symbol']),
               side=raw['side'],price=money(raw['price']),qty=money(raw['qty']),
               transaction_time=raw['transaction_time'])
    return ref,row,when


def request_page(db, start, now):
    """Freeze a paging window. Replay the trailing hour and recheck seven days nightly."""
    watermark,lower,upper,token,pages,last_deep,deep = db.execute(
        'SELECT watermark,lower_bound,ceiling,token,pages,last_deep,deep FROM progress').fetchone()
    if upper is None:
        deep = int(now-last_deep>=86400*1000000)
        overlap = (7*86400 if deep else 3600)*1000000
        lower = max(start,watermark-overlap)
        upper = now//1000000*1000000
        if upper<lower:
            raise ValueError('time reversal')
    if pages>=10000:
        raise ValueError('unbounded pagination')
    params = dict(direction='asc',after=utc(lower-1),until=utc(upper),page_size=100)
    if token:
        params['page_token']=token
    return dict(lower=lower,upper=upper,page=pages,deep=deep,params=params,
                expected=[watermark,token,last_deep])


def accept_page(db, request, payload, now):
    if type(payload) is not list or len(payload)>100:
        raise ValueError('fill page schema')
    lower,upper = request['lower'],request['upper']
    rows = [normalize_fill(item,lower,upper,now) for item in payload]
    if len({r[0] for r in rows})!=len(rows):
        raise ValueError('duplicate page ids')
    if any(b[2]<a[2] for a,b in zip(rows,rows[1:])):
        raise ValueError('unordered page')
    more = len(rows)==100
    added = []
    with db:
        db.execute('BEGIN IMMEDIATE')
        old = db.execute('SELECT watermark,token,last_deep FROM progress').fetchone()
        if list(old)!=request['expected']:
            raise ValueError('stale page')
        for ref,row,when in rows:
            put(db,'fill',ref,row)
            inserted = db.execute('INSERT OR IGNORE INTO activity_time VALUES(?,?,?)',
                                  (ref,when,now)).rowcount
            if inserted:
                added.append([ref,row])
        if more:
            token = rows[-1][0]
            if db.execute('SELECT 1 FROM page_tokens WHERE token=?',(token,)).fetchone():
                raise ValueError('cursor loop')
            db.execute('INSERT INTO page_tokens VALUES(?)',(token,))
            db.execute('UPDATE progress SET lower_bound=?,ceiling=?,token=?,pages=?,deep=?',
                       (lower,upper,token,request['page']+1,request['deep']))
        else:
            since = upper if request['deep'] else old[2]
            db.execute('UPDATE progress SET watermark=?, lower_bound=NULL,ceiling=NULL,'
                       'token=NULL,pages=0,last_deep=?,deep=0',(upper,since))
            db.execute('DELETE FROM page_tokens')
        log(db,now,'fills',dict(received=len(rows),inserted=len(added),
                                digest=digest(sorted(added)),more=more,upper=upper))
    return len(added),more


def compare_inventory(db, positions, now):
    actual = {}
    if type(positions) is not list:
        raise ValueError('positions')
    for item in positions:
        ticker = identifier(item['symbol'])
        if item['side'] not in ('long','short') or ticker in actual:
            raise ValueError('position schema')
        qty = Decimal(str(item['qty']))
        if not qty.is_finite() or not 0<abs(qty)<=10**12:
            raise ValueError('quantity')
        actual[ticker] = abs(qty) if item['side']=='long' else -abs(qty)
    journal = {}
    with db:
        db.execute('BEGIN IMMEDIATE')
        for payload, in db.execute("SELECT payload FROM events WHERE kind='fill'"):
            fill = json.loads(payload)
            ticker = fill['symbol']
            sign = 1 if fill['side']=='buy' else -1
            journal[ticker] = journal.get(ticker,Decimal(0))+sign*Decimal(fill['qty'])
        journal = {k:v for k,v in journal.items() if v}
        mismatches = sum(journal.get(k,0)!=actual.get(k,0) for k in set(actual)|set(journal))
        db.execute('INSERT INTO positions_audit VALUES(?,?,?,?)',
                   (now,len(actual),len(journal),mismatches))
        log(db,now,'positions',dict(mismatches=mismatches,positions=len(actual)))
    return mismatches
