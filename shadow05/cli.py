"""Entrypoints for a standalone Scorpion node with a pinned RSI checkout."""
import argparse
import json
import os
from pathlib import Path
import time

from research import publish
from campaign import readonly
from trust import fingerprint
from shadow05 import adapters, journal
from shadow05.collect import serve


def read(path):
    return json.loads(Path(path).read_bytes())


def sync(db, cfg):
    rows = []
    source = readonly(cfg['journal'])
    try:
        if cfg.get('fold'):
            policy = dict(cfg['fold'],system=cfg['system'])
            rows.extend(adapters.pair_rows(source,policy))
        mapping = cfg.get('execution')
        details = None
        if mapping:
            forecasts = journal.forecasts(db,source)
            fills,details = adapters.execution_rows(source,forecasts,
                read(mapping['completions']),read(mapping['fees']),cfg['system'])
            rows.extend(fills)
        if cfg.get('tournament'):
            tournament = cfg['tournament']
            rows.extend(adapters.transfer_rows(read(tournament['report']),tournament['donors'],
                cfg['system'],tournament['start'],tournament['stop']))
        if cfg.get('receipts'):
            for expense in read(cfg['receipts']):
                if expense['kind']!='experiment' or expense['system']!=cfg['system']:
                    raise ValueError('expense scope')
                rows.append(expense)
        return dict(added=journal.batch(db,rows),execution=details)
    finally:
        source.close()


def command(mode,cfg):
    if mode=='run':
        return serve(cfg,Path(cfg['state']))
    db = journal.open_store(cfg['ledger'])
    try:
        if mode=='forecast':
            output = journal.reserve(db,read(cfg['forecasts']),int(time.time()))
        if mode=='sync':
            output = sync(db,cfg)
        if mode=='report':
            output = journal.summarize(db,cfg['system'],cfg['start'],cfg['stop'])
        if mode=='verify':
            output = dict(trusted=journal.verify(db,cfg['expected']))
        if mode=='receive':
            output = dict(added=journal.receive(db,read(cfg['packet']),cfg['origin'],
                                               cfg['public'],int(time.time())))
        if mode=='send':
            rows = [json.loads(row[0]) for row in db.execute(
                'SELECT body FROM records WHERE origin=? AND seq>? AND seq<=? ORDER BY seq',
                (cfg['system'],cfg['after'],cfg['through']))]
            output = journal.envelope(rows,cfg['system'],cfg['generation'],cfg['parent'],
                                      int(time.time()),cfg['private'])
        if mode=='export':
            output = dict(checkpoint=journal.backup(db,Path(cfg['destination'])))
        publish(cfg['output'],output)
    finally:
        db.close()


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument('mode',choices=['run','forecast','sync','report','verify','send','receive','export','ci'])
    p.add_argument('path',type=Path)
    args = p.parse_args()
    manifest = read(Path(__file__).with_name('profile.json'))
    if args.mode=='ci':
        result = adapters.evidence(args.path,manifest['system'],manifest['rsi'])
        result['proof'] = fingerprint(result)
        publish(args.path/'bridge.json',result)
        print(json.dumps(result,sort_keys=True))
        return
    cfg = read(args.path)
    if cfg['system']!=manifest['system']:
        raise ValueError('integration profile mismatch')
    command(args.mode,cfg)


if __name__=='__main__':
    main()
