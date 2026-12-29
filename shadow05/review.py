"""Audit cross-node release identity and shadow evidence without copying broker inputs."""
import argparse
import hashlib
import json
from pathlib import Path

from trust import fingerprint
from research import publish
from shadow05.metrics import SYSTEMS, digest


def manifest(root):
    files = {}
    for path in sorted(Path(root).iterdir()):
        if path.suffix not in ('.py','.service','.sh'):
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError('unexpected bridge file')
        files[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    if not {'metrics.py','journal.py','adapters.py','collect.py','cli.py','checks.py',
            'review.py','stage.sh','scorpion-evidence.service'}<=set(files):
        raise ValueError('incomplete bridge')
    return files


def attest(root, expected, destination):
    path = Path(root)
    profile = json.loads((path/'profile.json').read_bytes())
    if profile['system'] not in SYSTEMS or profile['rsi']!=expected:
        raise ValueError('release mismatch')
    files = manifest(root)
    if files!=profile['files']:
        raise ValueError('file mismatch')
    result = dict(bridge=fingerprint(files),system=profile['system'],rsi=expected)
    publish(destination,result)
    return result


def compare(reports, pin):
    seen = {}
    code = set()
    for identity,summary in reports:
        source = identity['system']
        if source in seen or source not in SYSTEMS:
            raise ValueError('duplicate or unknown source')
        if identity['rsi']!=pin or summary['rsi']!=pin:
            raise ValueError('mixed RSI revisions')
        if source!=summary['system'] or summary['shadow'] is not True:
            raise ValueError('scope mismatch')
        body = dict(summary)
        proof = body.pop('proof')
        if proof!=fingerprint(body):
            raise ValueError('tampered report')
        if summary['parity_errors'] or summary['replayed']<=0:
            raise ValueError('missing parity')
        code.add(digest(identity['bridge']))
        seen[source] = dict(source=summary['source'],evidence=proof,
                            transitions=summary['replayed'])
    if set(seen)!=SYSTEMS or len(code)!=1:
        raise ValueError('incomplete release')
    return dict(systems=seen,rsi=pin,bridge=code.pop(),shadow=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('pin')
    parser.add_argument('output',type=Path)
    parser.add_argument('inputs',nargs='*',type=Path)
    args = parser.parse_args()
    if not args.inputs:
        attest(Path(__file__).parent,args.pin,args.output)
        return
    pairs = [(json.loads((root/'identity.json').read_bytes()),
              json.loads((root/'bridge.json').read_bytes())) for root in args.inputs]
    publish(args.output,compare(pairs,args.pin))


if __name__=='__main__':
    main()
