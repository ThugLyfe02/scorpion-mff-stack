"""Validate the first full day without treating planned market closure as data loss."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

from observer import proof, store
from observer.runtime import now_us, SECOND, DAY


def timeline(db, start, stop):
    points = db.execute(
        "SELECT received,body FROM runs WHERE channel='clock' AND received>=? AND received<? "
        "ORDER BY received,seq",(start-120*SECOND,stop))
    spans = []
    previous = None
    for received,body in points:
        if previous:
            at,is_open = previous
            end = min(received,at+120*SECOND)
            if end>start:
                spans.append((max(at,start),end,is_open))
        previous = received,json.loads(body)['open']
    if previous:
        at,is_open = previous
        end = min(stop,at+120*SECOND)
        if end>start:
            spans.append((max(at,start),end,is_open))
    return spans


def session_buckets(spans,start,stop):
    # Only score minutes covered by at least 45 seconds of open clock observations.
    opened = defaultdict(int)
    covered = 0
    size = 60*SECOND
    for left,right,active in spans:
        covered += right-left
        if not active:
            continue
        while left<right:
            slot = (left-start)//size
            edge = min(right,start+(slot+1)*size)
            opened[slot] += edge-left
            left = edge
    return {i for i,t in opened.items() if t>=45*SECOND},covered/(stop-start)


def qualify(db, cfg, stop):
    start = stop-DAY
    identity = db.execute('SELECT config,created FROM identity').fetchone()
    if not identity or identity[0]!=store.digest(store.settings(cfg)):
        raise ValueError('unexpected account scope')
    problems = []
    if identity[1]>start:
        problems.append('less_than_one_day')
    report = proof.window(db,start,stop,cfg['interval'])
    if report['fill_poll_coverage']<.99:
        problems.append('poll_coverage')
    if report['maximum_gap_seconds']['fills']>180:
        problems.append('fills_gap')
    if report['maximum_gap_seconds']['account']>180:
        problems.append('account_gap')
    expected,clock_coverage = session_buckets(timeline(db,start,stop),start,stop)
    if clock_coverage<.99:
        problems.append('clock_coverage')
    tickers = {}
    for symbol in cfg['symbols']:
        times = db.execute(
            "SELECT received,source FROM tape WHERE symbol=? AND feed='iex' "
            "AND received>=? AND received<? ORDER BY received",(symbol,start,stop))
        observed = set()
        for received,source in times:
            if 0<=received-store.micros(source)<=60*SECOND:
                observed.add((received-start)//(60*SECOND))
        count = len(observed&expected)
        fraction = count/len(expected) if expected else None
        tickers[symbol] = dict(open_minutes=len(expected),covered=count,coverage=fraction)
        if expected and fraction<.95:
            problems.append('open_gap_'+symbol)
    if db.execute('SELECT count(*) FROM retry WHERE error IS NOT NULL').fetchone()[0]:
        problems.append('unresolved_incident')
    if db.execute('SELECT token FROM progress').fetchone()[0]:
        problems.append('activity_backlog')
    inventory = db.execute(
        'SELECT received,mismatches FROM positions_audit WHERE received<? '
        'ORDER BY received DESC LIMIT 1',(stop,)).fetchone()
    if not inventory or stop-inventory[0]>200*SECOND or inventory[1]:
        problems.append('inventory_unverified')
    if not expected:
        problems.append('no_open_market_sample')
    return dict(start=start,stop=stop,issues=problems,
                meets_sampling_target=not problems,shadow=True,
                clock_coverage=clock_coverage,symbols=tickers,
                paper_fills=report['counts'].get('inserted_fills',0),
                fill_poll_coverage=report['fill_poll_coverage'])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('journal',type=Path)
    parser.add_argument('config',type=Path)
    args = parser.parse_args()
    db = proof.read_only(args.journal)
    try:
        report = qualify(db,json.loads(args.config.read_bytes()),now_us())
    finally:
        db.close()
    print(json.dumps(report,sort_keys=True))
    if not report['meets_sampling_target']:
        raise SystemExit(2)


if __name__=='__main__':
    main()
