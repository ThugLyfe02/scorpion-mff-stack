"""Bind an existing Droplet to one paper account. Interactive local bootstrap only."""
import argparse
import getpass
import grp
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import urllib.request

from observer import store
from observer.runtime import ACCOUNT, CLOCK, FILLS, IEX, CREDENTIALS, provider, now_us
from paper_shadow import NoRedirect


def check_host(expected='634829326'):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    with opener.open('http://169.254.169.254/metadata/v1/id',timeout=4) as response:
        actual = response.read(64).decode().strip()
    if actual!=expected:
        raise RuntimeError('wrong Droplet')
    if not Path('/run/systemd/system').exists():
        raise RuntimeError('systemd required')


def private_file(path, value, group=None):
    if path.is_symlink() or path.exists():
        raise FileExistsError(path.name)
    handle,stage = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(handle,'wb') as stream:
            stream.write(value)
            if group is not None:
                os.fchown(stream.fileno(),0,group)
                os.fchmod(stream.fileno(),0o640)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(stage,path)
    finally:
        Path(stage).unlink(missing_ok=True)


def read_secret(directory, key):
    file = directory/key
    if file.exists():
        if file.is_symlink() or not file.is_file() or file.stat().st_mode&0o077:
            raise ValueError('use private credential files')
        if file.stat().st_uid!=os.getuid():
            raise ValueError('credential ownership')
        value = file.read_text().strip()
    elif sys.stdin.isatty():
        value = getpass.getpass('Local paper credential '+key+' (hidden): ').strip()
    else:
        raise RuntimeError('stage paper credentials on this host first')
    if not re.fullmatch('[!-~]{8,256}',value):
        raise ValueError('credential format')
    return value


def preflight(fetch, symbols, since, now):
    account = fetch(ACCOUNT,{})
    if account['status']!='ACTIVE':
        raise RuntimeError('inactive account')
    clock = fetch(CLOCK,{})
    if type(clock['is_open']) is not bool or abs(now-store.micros(clock['timestamp']))>30*1000000:
        raise RuntimeError('bad market clock')
    rows = fetch(FILLS,dict(direction='asc',page_size=1,after=since))
    if type(rows) is not list or len(rows)>1:
        raise RuntimeError('unavailable paper fill endpoint')
    data = fetch(IEX,dict(feed='iex',symbols=','.join(symbols)))
    if sorted(data['quotes'])!=symbols:
        raise RuntimeError('missing IEX instruments')
    for ticker in symbols:
        quote = data['quotes'][ticker]
        if clock['is_open']:
            store.read_book(quote,max(now,now_us()))
        else:
            store.micros(quote['t'])
    return store.identifier(account['id'])


def setup(folder):
    config = folder/'config.json'
    prior = store.settings(json.loads(config.read_bytes())) if config.exists() else None
    keys = {key:read_secret(folder,key) for key in CREDENTIALS}
    os.environ.update(keys)
    now = now_us()
    tickers = prior['symbols'] if prior else ['QQQ','SPY']
    since = prior['since'] if prior else store.utc((now//1000000-7*86400)*1000000)
    actual = preflight(provider,tickers,since,now)
    if prior and actual!=prior['account']:
        raise RuntimeError('refusing account change')
    cfg = prior or store.settings(dict(symbols=tickers,account=actual,since=since,
                                       target='634829326',shadow=True,interval=15))
    for key,raw in keys.items():
        if not (folder/key).exists():
            private_file(folder/key,raw.encode())
    if not prior:
        private_file(config,store.wire(cfg),grp.getgrnam('scorpion-iex').gr_gid)
    print('Pinned paper account, checked IEX symbols and paper activity endpoint.')


def wait_for_proof(folder,started,seconds=330):
    stop = time.monotonic()+seconds
    while time.monotonic()<stop:
        path = folder/'proof.json'
        if path.exists():
            report = json.loads(path.read_bytes())
            if report['checked_at']>=started:
                state = report['state']
                if state in ('open_verified','closed_polling') and report.get('fill_poll_advanced'):
                    if report['observed_seconds']>=100:
                        print(json.dumps(report,sort_keys=True))
                        return
        time.sleep(4)
    raise RuntimeError('collection not independently verified')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode',choices=['host','configure','wait'])
    parser.add_argument('--since',type=int)
    args = parser.parse_args()
    if os.geteuid()!=0:
        raise RuntimeError('host administrator required')
    os.umask(0o077)
    check_host()
    if args.mode=='configure':
        setup(Path('/etc/scorpion-iex'))
    if args.mode=='wait':
        wait_for_proof(Path('/var/lib/scorpion-iex'),store.us(args.since))


if __name__=='__main__':
    main()
