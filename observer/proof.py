"""Read committed evidence from a separate SQLite connection. No provider credentials."""
import argparse
import json
import os
import sqlite3
from collections import Counter,defaultdict
from pathlib import Path

from observer import store
from observer.runtime import SECOND, DAY, freeze, now_us


def read_only(path):
    db = sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=10)
    db.execute('PRAGMA query_only=ON')
    db.execute('BEGIN')
    return db


def assert_quote(db, timestamp, body):
    found = db.execute(
        "SELECT symbol,source,bid,ask,bs,offers FROM tape WHERE received=? AND feed='iex' "
        "ORDER BY symbol",(timestamp,)).fetchall()
    if len(found)!=body['inserted'] or store.digest(found)!=body['digest']:
        raise ValueError('quote mismatch')
    if body['repeated']+len(found)!=len(body['symbols']):
        raise ValueError('batch total')
    for ticker,source,bid,ask,bids,offers in found:
        if ticker not in body['symbols']:
            raise ValueError('unknown ticker')
        store.read_book(dict(t=source,bp=bid,ap=ask,bs=bids,**{'as':offers}),timestamp)
    return len(found)


def assert_fill(db, timestamp, body):
    rows = db.execute(
        "SELECT a.id,e.payload,a.broker FROM activity_time a JOIN events e "
        "ON e.kind='fill' AND e.id=a.id WHERE a.received=? ORDER BY a.id",(timestamp,))
    found = []
    for ref,payload,broker in rows:
        item = json.loads(payload)
        if store.micros(item['transaction_time'])!=broker:
            raise ValueError('broker timestamp')
        found.append([ref,item])
    if len(found)!=body['inserted'] or store.digest(found)!=body['digest']:
        raise ValueError('fill mismatch')
    return len(found)


def audit(db, expected=None):
    previous = store.GENESIS
    quotes = fills = seq = 0
    for index,row in enumerate(db.execute('SELECT * FROM runs ORDER BY seq'),1):
        seq,received,channel,raw,parent,head = row
        body = json.loads(raw)
        if seq!=index or parent!=previous:
            raise ValueError('ledger gap')
        computed = store.digest([index,received,channel,body,parent])
        if computed!=head:
            raise ValueError('ledger modification')
        if channel=='iex':
            quotes += assert_quote(db,received,body)
        elif channel=='fills':
            fills += assert_fill(db,received,body)
        elif channel=='positions':
            result = db.execute('SELECT mismatches,broker_count FROM positions_audit WHERE received=?',
                                (received,)).fetchone()
            if not result or result!=(body['mismatches'],body['positions']):
                raise ValueError('inventory mismatch')
        elif channel not in ('account','clock','failure','restored'):
            raise ValueError('unexpected channel')
        previous = head
    if quotes!=db.execute('SELECT count(*) FROM tape').fetchone()[0]:
        raise ValueError('untracked quotes')
    if fills!=db.execute("SELECT count(*) FROM events WHERE kind='fill'").fetchone()[0]:
        raise ValueError('untracked fills')
    if fills!=db.execute('SELECT count(*) FROM activity_time').fetchone()[0]:
        raise ValueError('untracked fill times')
    if expected is not None and previous!=expected:
        raise ValueError('checkpoint mismatch')
    return dict(sequence=seq,head=previous,quotes=quotes,fills=fills)


def count(db, table):
    if table not in ('tape','activity_time','positions_audit'):
        raise ValueError('table')
    return db.execute('SELECT count(*) FROM '+table).fetchone()[0]


def capture(db, cfg, now):
    scope,created = db.execute('SELECT config,created FROM identity').fetchone()
    if store.digest(store.settings(cfg))!=scope or created>now:
        raise ValueError('unexpected deployment')
    seq,head = store.head(db)
    feeds = {}
    for channel in ('account','clock','iex','fills','positions'):
        item = db.execute('SELECT received,seq,body FROM runs WHERE channel=? '
                          'ORDER BY received DESC,seq DESC LIMIT 1',(channel,)).fetchone()
        if item:
            if item[0]>now:
                raise ValueError('future log')
            feeds[channel]=dict(received=item[0],sequence=item[1])
            if channel=='clock':
                feeds[channel]['open']=json.loads(item[2])['open']
            if channel=='positions':
                feeds[channel]['mismatches']=json.loads(item[2])['mismatches']
    books = {}
    for ticker in cfg['symbols']:
        result = db.execute(
            "SELECT count(*),max(received) FROM tape WHERE symbol=? AND feed='iex'",
            (ticker,)).fetchone()
        if result[0]:
            source = db.execute(
                "SELECT source FROM tape WHERE symbol=? AND received=? AND feed='iex'",
                (ticker,result[1])).fetchone()[0]
            books[ticker]=dict(rows=result[0],latest=result[1],source=store.micros(source))
        else:
            books[ticker]=dict(rows=0,latest=None,source=None)
    watermark,backlog = db.execute(
        'SELECT watermark,token IS NOT NULL FROM progress').fetchone()
    errors = [name for name, in db.execute('SELECT feed FROM retry WHERE error IS NOT NULL')]
    return dict(at=now,created=created,scope=scope,seq=seq,head=head,
                books=books,feeds=feeds,errors=sorted(errors),watermark=watermark,
                backlog=bool(backlog),fills=count(db,'activity_time'))


def compare(before, after):
    if before['scope']!=after['scope'] or before['created']!=after['created']:
        raise ValueError('different worker state')
    if after['at']<=before['at'] or after['seq']<before['seq']:
        raise ValueError('checkpoint reversal')
    if after['seq']==before['seq'] and after['head']!=before['head']:
        raise ValueError('checkpoint fork')
    if after['fills']<before['fills'] or after['watermark']<before['watermark']:
        raise ValueError('fill regression')
    issues = set(after['errors'])
    feeds = after['feeds']
    now = after['at']
    for key,period in [('account',145),('fills',100),('clock',145),('positions',200)]:
        if key not in feeds or not 0<=now-feeds[key]['received']<=period*SECOND:
            issues.add(key+'_stale')
    if after['backlog']:
        issues.add('backfill')
    if feeds.get('positions',{}).get('mismatches'):
        issues.add('inventory')
    if after['watermark']==before['watermark']:
        issues.add('fill_poll_stalled')
    if after['seq']==before['seq']:
        issues.add('no_commit')
    changes = {}
    opened = feeds.get('clock',{}).get('open')
    for ticker,book in after['books'].items():
        prior = before['books'][ticker]
        changes[ticker] = book['rows']-prior['rows']
        if changes[ticker]<0:
            raise ValueError('quote regression')
        if opened:
            if not changes[ticker]:
                issues.add('no_new_'+ticker)
            if book['source'] is None or not 0<=now-book['source']<=120*SECOND:
                issues.add('stale_'+ticker)
            if prior['source'] and book['source'] and prior['source']>=book['source']:
                issues.add('source_stalled_'+ticker)
    state = 'degraded'
    if not issues:
        state = 'open_verified' if opened else 'closed_polling'
    return dict(state=state,issues=sorted(issues),observed_seconds=(now-before['at'])//SECOND,
                new_iex=changes,new_paper_fills=after['fills']-before['fills'],
                fill_poll_advanced=after['watermark']>before['watermark'],
                head=after['head'],shadow=True)


def anchored(db, checkpoint):
    if not checkpoint['seq']:
        if checkpoint['head']!=store.GENESIS:
            raise ValueError('genesis')
        return
    row = db.execute('SELECT head FROM runs WHERE seq=?',(checkpoint['seq'],)).fetchone()
    if not row or row[0]!=checkpoint['head']:
        raise ValueError('missing ancestor')


def latency(values):
    if not values:
        return dict(samples=0,p50_ms=None,p95_ms=None,maximum_ms=None)
    data = sorted(values)
    return dict(samples=len(data),p50_ms=data[(len(data)-1)//2]/1000,
                p95_ms=data[(95*len(data)-1)//100]/1000,maximum_ms=data[-1]/1000)


def window(db, start, stop, interval):
    """Count observed polling buckets; do not infer uptime for an unobserved bucket."""
    if not 0<start<stop or stop-start>31*DAY:
        raise ValueError('window bounds')
    totals = Counter()
    times = defaultdict(list)
    buckets = set()
    for channel,received,raw in db.execute(
            'SELECT channel,received,body FROM runs WHERE received>=? AND received<? ORDER BY seq',
            (start,stop)):
        item = json.loads(raw)
        totals[channel]+=1
        times[channel].append(received)
        if channel=='fills':
            totals['inserted_fills']+=item['inserted']
            totals['replayed_fills']+=item['received']-item['inserted']
            if not item['more']:
                buckets.add((received-start)//(120*SECOND))
        elif channel=='iex':
            totals['quote_rows']+=item['inserted']
            totals['quote_repeats']+=item['repeated']
    delays = defaultdict(list)
    for symbol,received,source in db.execute(
            "SELECT symbol,received,source FROM tape WHERE feed='iex' AND received>=? AND received<?",
            (start,stop)):
        delays[symbol].append(received-store.micros(source))
    complete = (stop-start)//(120*SECOND)
    covered = sum(i<complete for i in buckets)
    poll_gaps = {}
    for channel in ('account','fills','clock','positions'):
        moments = sorted([start,*times[channel],stop])
        poll_gaps[channel] = max(b-a for a,b in zip(moments,moments[1:]))/SECOND
    return dict(start=start,stop=stop,observed_buckets=covered,full_buckets=complete,
                fill_poll_coverage=covered/complete if complete else None,
                maximum_gap_seconds=poll_gaps,counts=dict(totals),
                quote_delay={symbol:latency(sample) for symbol,sample in delays.items()},
                configured_interval=interval)


def inspect(root,cfg,now):
    db = read_only(root/'paper.db')
    try:
        current = capture(db,cfg,now)
        baseline = root/'checkpoint.json'
        if baseline.exists():
            prior = json.loads(baseline.read_bytes())
            anchored(db,prior)
            summary = compare(prior,current)
        else:
            summary = dict(state='baseline',shadow=True)
        summary['last_day'] = window(db,now-DAY,now,cfg['interval'])
        summary['checked_at'] = now
        freeze(root,'proof.json',summary)
        freeze(root,'checkpoint.json',current)
        return summary
    finally:
        db.close()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('mode',choices=('inspect','audit','window'))
    parser.add_argument('state',type=Path)
    parser.add_argument('--config',type=Path)
    parser.add_argument('--expected')
    args = parser.parse_args()
    if args.mode=='audit':
        db = read_only(args.state/'paper.db')
        try:
            result = audit(db,args.expected)
        finally:
            db.close()
    elif args.mode=='window':
        db = read_only(args.state/'paper.db')
        try:
            now = now_us()
            cfg = json.loads(args.config.read_bytes())
            result = window(db,now-DAY,now,cfg['interval'])
        finally:
            db.close()
    else:
        cfg = json.loads(args.config.read_bytes())
        result = inspect(args.state,cfg,now_us())
    print(json.dumps(result,sort_keys=True))
    if result.get('state')=='degraded':
        raise SystemExit(2)


if __name__=='__main__':
    main()
