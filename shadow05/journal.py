"""Private, transactional evidence storage. Inputs from different sources remain separate."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from research import publish
from trust import authenticate, canonical, fingerprint, seal

from shadow05.metrics import compute, digest, identity, name, seconds, validate


def open_store(path):
    db = sqlite3.connect(path,timeout=5)
    db.execute('PRAGMA journal_mode=WAL')
    db.execute('PRAGMA synchronous=FULL')
    db.execute('PRAGMA foreign_keys=ON')
    db.executescript("""
        CREATE TABLE IF NOT EXISTS records(
          seq INTEGER PRIMARY KEY, origin TEXT, kind TEXT, uid TEXT, semantic TEXT UNIQUE,
          observed INTEGER, body TEXT, head TEXT UNIQUE,
          UNIQUE(origin,kind,uid)
        );
        CREATE INDEX IF NOT EXISTS by_time ON records(observed,kind);
        CREATE TABLE IF NOT EXISTS sources(
          origin TEXT PRIMARY KEY, generation INTEGER, head TEXT
        );
        CREATE TABLE IF NOT EXISTS receipts(
          origin TEXT, generation INTEGER, digest TEXT, count INTEGER,
          PRIMARY KEY(origin,generation)
        );
        CREATE TABLE IF NOT EXISTS failures(
          service TEXT PRIMARY KEY, opened INTEGER NOT NULL, attempts INTEGER,
          streak INTEGER, next_due INTEGER, last_attempt INTEGER
        );
        CREATE TABLE IF NOT EXISTS forecasts(
          order_ref TEXT PRIMARY KEY, recorded INTEGER, payload TEXT NOT NULL, digest TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS reports(
          observed INTEGER, head TEXT, body TEXT, PRIMARY KEY(observed,head)
        );
    """)
    return db


def tip(db):
    row = db.execute('SELECT seq,head FROM records ORDER BY seq DESC LIMIT 1').fetchone()
    return row or (0,'0'*64)


def insert(db, row):
    validate(row)
    if not db.in_transaction:
        raise RuntimeError('write transaction required')
    ref = (row['system'],row['kind'],row['id'])
    encoded = canonical(row).decode()
    prior = db.execute('SELECT body FROM records WHERE origin=? AND kind=? AND uid=?',ref).fetchone()
    if prior:
        if prior[0]!=encoded:
            raise ValueError('changed event identity')
        return False
    n,previous = tip(db)
    head = fingerprint([n+1,previous,row])
    db.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?,?)',
               (n+1,*ref,identity(row),row['at'],encoded,head))
    return True


def batch(db, rows):
    count = 0
    with db:
        db.execute('BEGIN IMMEDIATE')
        for row in rows:
            count += insert(db,row)
    return count


def verify(db, expected):
    chain = '0'*64
    for index,item in enumerate(db.execute('SELECT * FROM records ORDER BY seq'),1):
        seq,system,kind,uid,semantic,observed,body,head = item
        row = validate(json.loads(body))
        if (seq,system,kind,uid,semantic,observed)!=(
                index,row['system'],row['kind'],row['id'],identity(row),row['at']):
            raise ValueError('changed index')
        chain = fingerprint([seq,chain,row])
        if chain!=head:
            raise ValueError('changed record')
    if digest(expected)!=chain:
        raise ValueError('wrong checkpoint')
    return chain


def envelope(rows, system, generation, parent, now, private):
    if not 1<=len(rows)<=10000:
        raise ValueError('page size')
    if not seconds(generation):
        raise ValueError('generation')
    for item in rows:
        if validate(item)['system']!=system or item['at']>now:
            raise ValueError('out of scope')
    body = dict(system=system,rows=rows,generation=generation,
                parent=digest(parent),created=seconds(now))
    return seal('scorpion-shadow-evidence-v1',body,private)


def receive(db, packet, expected, public, now):
    body = authenticate('scorpion-shadow-evidence-v1',packet,public)
    if body['system']!=expected or not 0<=seconds(now)-seconds(body['created'])<=86400:
        raise ValueError('untrusted source or stale packet')
    generation = seconds(body['generation'])
    proof = fingerprint(packet)
    if not 1<=len(body['rows'])<=10000:
        raise ValueError('invalid page')
    with db:
        db.execute('BEGIN IMMEDIATE')
        old = db.execute('SELECT digest FROM receipts WHERE origin=? AND generation=?',
                         (expected,generation)).fetchone()
        if old:
            if old[0]!=proof:
                raise ValueError('divergent history')
            return 0
        n,last = db.execute('SELECT generation,head FROM sources WHERE origin=?',
                            (expected,)).fetchone() or (0,'0'*64)
        if n+1!=generation or last!=body['parent']:
            raise ValueError('page gap')
        added = 0
        for row in body['rows']:
            if row['system']!=expected or row['at']>body['created']:
                raise ValueError('source mismatch')
            added += insert(db,row)
        db.execute('INSERT INTO receipts VALUES(?,?,?,?)',(expected,generation,proof,added))
        db.execute('INSERT OR REPLACE INTO sources VALUES(?,?,?)',(expected,generation,proof))
    return added


def incident(system,service,opened,end,at):
    return dict(system=system,id=fingerprint([system,service,opened]),
                kind='incident',service=service,severity='degraded',
                opened=opened,recovered=end,at=at)


def observe(db, system, service, success, now):
    name(service)
    seconds(now)
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT opened,attempts,streak,next_due,last_attempt '
                         'FROM failures WHERE service=?',(service,)).fetchone()
        if row and now<row[4]:
            raise ValueError('clock reversal')
        if row and now<row[3]:
            return row[3]
        if success and not row:
            return now+15
        opened,attempts,streak,_,_ = row or (now,0,0,0,0)
        if success:
            streak += 1
            if streak>=3:
                insert(db,incident(system,service,opened,now,now))
                db.execute('DELETE FROM failures WHERE service=?',(service,))
                return now+15
            due = now+15
        else:
            attempts += 1
            streak = 0
            due = now+min(300,5*2**min(attempts,6))
        db.execute('INSERT OR REPLACE INTO failures VALUES(?,?,?,?,?,?)',
                   (service,opened,attempts,streak,due,now))
        return due


def summarize(db, system, start, stop):
    with db:
        db.execute('BEGIN IMMEDIATE')
        rows = [json.loads(raw) for raw, in db.execute(
            "SELECT body FROM records WHERE observed<? AND (observed>=? OR kind='incident') "
            "ORDER BY seq",(stop,start))]
        for service,opened in db.execute('SELECT service,opened FROM failures WHERE opened<?',(stop,)):
            rows.append(incident(system,service,opened,None,opened))
        report = compute(rows,start,stop)
        seq,head = tip(db)
        report.update(seq=seq,head=head,source=system)
        proof = fingerprint(report)
        db.execute('INSERT OR IGNORE INTO reports VALUES(?,?,?)',
                   (stop,proof,canonical(report).decode()))
    return report


def backup(db,destination):
    path = Path(destination)
    if path.exists():
        raise FileExistsError(path)
    tmp = path.with_suffix('.partial')
    tmp.unlink(missing_ok=True)
    try:
        with closing(sqlite3.connect(tmp)) as copy:
            db.backup(copy)
            if copy.execute('PRAGMA quick_check').fetchone()!=('ok',):
                raise ValueError('backup corruption')
            proof = tip(copy)[1]
            verify(copy,proof)
        tmp.replace(path)
        publish(path.with_suffix('.checkpoint'),dict(head=proof))
    finally:
        tmp.unlink(missing_ok=True)
    return proof


def reserve(db, plans, now):
    """Pin economic assumptions before execution; never touch broker state."""
    from shadow05.metrics import amount
    if not isinstance(plans,dict) or not 1<=len(plans)<=500:
        raise ValueError('forecast count')
    proofs = {}
    with db:
        db.execute('BEGIN IMMEDIATE')
        for order,plan in plans.items():
            name(order)
            if set(plan)!={'symbol','strategy','side','quantity','benchmark',
                           'forecast_usd','multiplier'}:
                raise ValueError('forecast schema')
            for key in ('symbol','strategy'):
                name(plan[key])
            if plan['side'] not in ('buy','sell'):
                raise ValueError('forecast direction')
            if type(plan['multiplier']) is not int or plan['multiplier'] not in (1,100):
                raise ValueError('forecast unit')
            amount(plan['quantity'],True)
            amount(plan['benchmark'],True)
            amount(plan['forecast_usd'])
            raw = canonical(plan).decode()
            proof = fingerprint([order,seconds(now),plan])
            db.execute('INSERT OR IGNORE INTO forecasts VALUES(?,?,?,?)',(order,now,raw,proof))
            stored,prior = db.execute('SELECT payload,digest FROM forecasts WHERE order_ref=?',
                                      (order,)).fetchone()
            if stored!=raw:
                raise ValueError('forecast is immutable')
            proofs[order] = prior
    return proofs


def forecasts(db,source):
    from paper_shadow import stamp
    result = {}
    for order,recorded,raw,proof in db.execute('SELECT * FROM forecasts'):
        plan = json.loads(raw)
        if fingerprint([order,recorded,plan])!=proof:
            raise ValueError('forecast tamper')
        result[order] = dict(plan,predicted_at=recorded)
    for raw, in source.execute("SELECT payload FROM events WHERE kind='fill'"):
        fill = json.loads(raw)
        plan = result.get(fill['order_id'])
        if plan and stamp(fill['transaction_time']).timestamp()<=plan['predicted_at']+1:
            raise ValueError('forecast not established before first fill')
    return result
