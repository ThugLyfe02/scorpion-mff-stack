"""Offline process-level qualification using a falsifiable, deterministic provider."""
import argparse
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile

from observer import proof, runtime, store
from observer.test_store import CFG, NOW, S, fill
from observer.test_runtime import Source


def network_denied(*args,**kwargs):
    raise RuntimeError('network disabled in qualification')


def writer(folder, restart):
    socket.create_connection = network_denied
    socket.getaddrinfo = network_denied
    source = Source()
    db = store.open_db(folder/'paper.db')
    try:
        worker = runtime.Session(db,CFG,source.fetch,source.clock)
        if not restart:
            source.page=[fill(i) for i in range(100)]
            status = worker.tick()
            if status['reconciled']:
                raise RuntimeError('incomplete activity reconciled')
            db.execute('BEGIN IMMEDIATE')
            db.execute("DELETE FROM events WHERE kind='fill'")
            print('pending-transaction',flush=True)
            signal.pause()
            raise RuntimeError('expected forced stop')
        request = store.request_page(db,store.micros(CFG['since']),NOW+2*S)
        if request['params']['page_token']!=fill(99)['id']:
            raise RuntimeError('missing durable cursor')
        source.broker = [dict(symbol='QQQ',qty='202',side='long')]
        source.page = [fill(100)]
        for t in [2,15,30,45,60,75,90,105,120,135]:
            source.now = NOW+t*S
            status = worker.tick()
            if status['state']!='polling' or not status['reconciled']:
                raise RuntimeError('unhealthy resumed session')
        runtime.freeze(folder,'status.json',status)
        runtime.rotate(db,folder,source.now)
    finally:
        db.close()


def child(folder, mode):
    return [sys.executable,'-B','-s','-m','observer.qualification',mode,str(folder)]


def qualify(folder):
    process = subprocess.Popen(child(folder,'crash'),stdout=subprocess.PIPE,text=True)
    try:
        import selectors
        with selectors.DefaultSelector() as reader:
            reader.register(process.stdout,selectors.EVENT_READ)
            if not reader.select(timeout=15):
                raise RuntimeError('qualification writer timeout')
            if process.stdout.readline().strip()!='pending-transaction':
                raise RuntimeError('writer readiness')
        report = proof.inspect(folder,CFG,NOW+S)
        if report['state']!='baseline':
            raise RuntimeError('unexpected previous generation')
        first = json.loads((folder/'checkpoint.json').read_bytes())
        if first['fills']!=100:
            raise RuntimeError('uncommitted deletion was visible')
    finally:
        process.kill()
        process.wait(timeout=10)
        process.stdout.close()
    if process.returncode!=-signal.SIGKILL:
        raise RuntimeError('incomplete crash injection')
    subprocess.run(child(folder,'restart'),check=True,timeout=25)
    result = proof.inspect(folder,CFG,NOW+136*S)
    if result['state']!='open_verified':
        raise RuntimeError('failed independent verifier')
    if result['new_paper_fills']!=1 or result['new_iex']!={'QQQ':9,'SPY':9}:
        raise RuntimeError('duplicate ingestion')
    report = result['last_day']
    if report['counts']['replayed_fills']<1:
        raise RuntimeError('no replay observed')
    files = list(folder.glob('paper-*.sqlite'))
    if len(files)!=1:
        raise RuntimeError('missing backup')
    for path in (folder/'paper.db',files[0]):
        reader = proof.read_only(path)
        try:
            audited = proof.audit(reader,result['head'])
            if audited['quotes']!=20 or audited['fills']!=101:
                raise RuntimeError('corrupt restored data')
        finally:
            reader.close()
    return dict(offline=True,crash='SIGKILL',unique_fills=101,
                unique_quotes=20,snapshot_recovered=True,shadow=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('mode',choices=['verify','crash','restart'])
    p.add_argument('path',type=Path,nargs='?')
    args = p.parse_args()
    os.umask(0o077)
    if args.mode=='verify':
        with tempfile.TemporaryDirectory() as tmp:
            result = qualify(Path(tmp))
            print(json.dumps(result,sort_keys=True))
    else:
        if not args.path:
            raise ValueError('temporary directory required')
        writer(args.path,args.mode=='restart')


if __name__=='__main__':
    main()
