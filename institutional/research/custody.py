"""Independent asymmetric evidence custody and centralized one-use enrollment.

A single durable authority database arbitrates concurrently arriving workers.
Plaintext endpoint is loopback-only; mutually authenticated TLS is required for
remote deployment. No shared signing secret enters research workers.
"""
from __future__ import annotations
import hashlib
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from institutional.evidence import canonical,digest
from .contracts import exact_keys,identifier,integer,sha,NS_MAX

MAX_REQUEST=64*1024


def envelope(payload,private_key,purpose):
    body={"schema":1,"purpose":identifier(purpose),"payload":payload}
    return {**body,"signature":private_key.sign(canonical(body).encode()).hex()}


def verify_envelope(signed,public_key,purpose):
    from cryptography.exceptions import InvalidSignature
    exact_keys(signed,{"schema","purpose","payload","signature"})
    if type(signed["schema"]) is not int or signed["schema"]!=1 or signed["purpose"]!=purpose:
        raise PermissionError("evidence purpose mismatch")
    sig=signed["signature"]
    if not isinstance(sig,str) or len(sig)!=128:
        raise PermissionError("invalid evidence signature")
    try:
        public_key.verify(bytes.fromhex(sig),canonical({k:v for k,v in signed.items() if k!="signature"}).encode())
    except (ValueError,InvalidSignature) as exc:
        raise PermissionError("evidence signature rejected") from exc
    return signed["payload"]


class EnrollmentAuthority:
    def __init__(self,path,private_key,workers,aliases):
        self.path=Path(path)
        if self.path.is_symlink(): raise PermissionError("authority path symlink")
        self.private_key=private_key
        self.workers=dict(workers)
        self.aliases=dict(aliases) # operator-owned mapping, not worker-submitted aliases
        self.mapping_digest=digest(sorted((list(k),v) for k,v in self.aliases.items()))
        with closing(self.connect()) as db,db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS authority_config (slot INTEGER PRIMARY KEY CHECK(slot=1), mapping TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS enrollment (
              nonce TEXT PRIMARY KEY, worker TEXT NOT NULL, asset TEXT NOT NULL,
              start_ns INTEGER NOT NULL, split_ns INTEGER NOT NULL,end_ns INTEGER NOT NULL,
              plan TEXT NOT NULL, receipt TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS by_asset ON enrollment(asset,start_ns,end_ns);
            CREATE TRIGGER IF NOT EXISTS en_no_update BEFORE UPDATE ON enrollment BEGIN SELECT RAISE(ABORT,'immutable enrollment'); END;
            CREATE TRIGGER IF NOT EXISTS en_no_delete BEFORE DELETE ON enrollment BEGIN SELECT RAISE(ABORT,'immutable enrollment'); END;
            CREATE TABLE IF NOT EXISTS completions (
              nonce TEXT PRIMARY KEY REFERENCES enrollment(nonce), bundle TEXT NOT NULL, receipt TEXT NOT NULL);
            CREATE TRIGGER IF NOT EXISTS co_no_update BEFORE UPDATE ON completions BEGIN SELECT RAISE(ABORT,'immutable completion'); END;
            CREATE TRIGGER IF NOT EXISTS co_no_delete BEFORE DELETE ON completions BEGIN SELECT RAISE(ABORT,'immutable completion'); END;
            """)
            db.execute("INSERT OR IGNORE INTO authority_config VALUES(1,?)",(self.mapping_digest,))
            if db.execute("SELECT mapping FROM authority_config WHERE slot=1").fetchone()[0]!=self.mapping_digest:
                raise PermissionError("authority alias mapping changed; explicit custody migration required")

    def connect(self):
        db=sqlite3.connect(self.path,timeout=10)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        return db

    def authenticate(self,request,purpose):
        payload=request.get("payload",{})
        worker=payload.get("worker")
        if not isinstance(worker,str) or worker not in self.workers:
            raise PermissionError("worker not enrolled")
        return verify_envelope(request,self.workers[worker],purpose)

    def reserve(self,request,now_ns):
        p=self.authenticate(request,"reserve-research")
        exact_keys(p,{"worker","nonce","dataset","publisher","instrument","start_ns","split_ns","end_ns","plan","issued_ns"})
        sha(p["nonce"]);sha(p["plan"])
        integer(p["issued_ns"],max(1,now_ns-60_000_000_000),now_ns)
        integer(p["publisher"],1,65535);integer(p["instrument"],1,2**32-1)
        asset=self.aliases.get((p["dataset"],p["publisher"],p["instrument"]))
        if asset is None: raise PermissionError("unmapped canonical instrument identity")
        identifier(asset)
        start=integer(p["start_ns"],1,NS_MAX-2)
        split=integer(p["split_ns"],start+1,NS_MAX-1)
        end=integer(p["end_ns"],split+1,NS_MAX)
        with closing(self.connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM enrollment WHERE nonce=?",(p["nonce"],)).fetchone():
                raise PermissionError("replayed enrollment request")
            if db.execute("SELECT 1 FROM enrollment WHERE asset=? AND start_ns<? AND end_ns>?",(asset,end,split)).fetchone():
                raise PermissionError("holdout overlaps previously studied canonical asset interval")
            ticket=envelope({"nonce":p["nonce"],"worker":p["worker"],"asset":asset,"plan":p["plan"],
                             "start_ns":start,"split_ns":split,"end_ns":end,"issued_ns":now_ns,
                             "mapping":self.mapping_digest,"execution_authority":False},
                            self.private_key,"research-enrollment")
            db.execute("INSERT INTO enrollment VALUES(?,?,?,?,?,?,?,?)",
                       (p["nonce"],p["worker"],asset,start,split,end,p["plan"],canonical(ticket)))
        return ticket

    def complete(self,request,now_ns):
        p=self.authenticate(request,"complete-research")
        exact_keys(p,{"worker","nonce","bundle","issued_ns"})
        sha(p["nonce"]);sha(p["bundle"])
        integer(p["issued_ns"],max(1,now_ns-60_000_000_000),now_ns)
        with closing(self.connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            match=db.execute("SELECT worker FROM enrollment WHERE nonce=?",(p["nonce"],)).fetchone()
            if not match or match[0]!=p["worker"]:
                raise PermissionError("enrollment ownership mismatch")
            if db.execute("SELECT 1 FROM completions WHERE nonce=?",(p["nonce"],)).fetchone():
                raise PermissionError("completion already sealed")
            result=envelope({"nonce":p["nonce"],"bundle":p["bundle"],"worker":p["worker"],"issued_ns":now_ns,
                             "execution_authority":False},self.private_key,"research-completion")
            db.execute("INSERT INTO completions VALUES(?,?,?)",(p["nonce"],p["bundle"],canonical(result)))
        return result


def serve(authority,port=0,*,tls_context=None,host="127.0.0.1"):
    """Create bounded local HTTP or mutual-TLS service; no raw data endpoint."""
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_POST(self):
            try:
                self.connection.settimeout(5)
                size=int(self.headers.get("Content-Length","0"))
                if not 0<size<=MAX_REQUEST: raise ValueError("request bound")
                request=json.loads(self.rfile.read(size))
                action={"/reserve":authority.reserve,"/complete":authority.complete}.get(self.path)
                if action is None: raise ValueError("unknown endpoint")
                result=action(request,time.time_ns())
                body=canonical(result).encode();status=200
            except Exception:
                body=b'{"error":"request rejected"}';status=409
            self.send_response(status)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    import threading,ssl
    if tls_context is None and host!="127.0.0.1":
        raise PermissionError("plaintext authority must remain loopback")
    if tls_context is not None and (tls_context.verify_mode!=ssl.CERT_REQUIRED or tls_context.minimum_version<ssl.TLSVersion.TLSv1_2):
        raise PermissionError("mutual TLS required")
    class BoundedServer(ThreadingHTTPServer):
        daemon_threads=True
        def __init__(self,*args):
            self.slots=threading.BoundedSemaphore(16)
            super().__init__(*args)
        def process_request(self,request,address):
            if not self.slots.acquire(blocking=False):
                self.shutdown_request(request)
                return
            try: super().process_request(request,address)
            except BaseException:
                self.slots.release();raise
        def process_request_thread(self,request,address):
            try:
                request.settimeout(5)
                if tls_context is not None:
                    request=tls_context.wrap_socket(request,server_side=True)
                super().process_request_thread(request,address)
            except (OSError,ssl.SSLError):
                self.shutdown_request(request)
            finally: self.slots.release()
    return BoundedServer((host,port),Handler)


def request_remote(base,path,request,public_key,purpose,*,tls_context=None):
    import urllib.request
    from urllib.parse import urlsplit
    u=urlsplit(base)
    if u.scheme!="https" and not (u.scheme=="http" and u.hostname=="127.0.0.1"):
        raise PermissionError("remote authority requires HTTPS")
    if u.username or u.password or u.query or u.fragment or u.path not in ("","/"):
        raise ValueError("authority URL scope")
    if path not in {"/reserve","/complete"}: raise ValueError("unknown authority endpoint")
    data=canonical(request).encode()
    if len(data)>MAX_REQUEST: raise ValueError("request budget")
    class RejectRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*a,**kw): raise PermissionError("authority redirects forbidden")
    import ssl
    if tls_context is not None and (u.scheme!="https" or not tls_context.check_hostname or tls_context.verify_mode!=ssl.CERT_REQUIRED):
        raise PermissionError("verified HTTPS required")
    opener=urllib.request.build_opener(RejectRedirect(),urllib.request.ProxyHandler({}),
                                      urllib.request.HTTPSHandler(context=tls_context))
    with opener.open(urllib.request.Request(base.rstrip("/")+path,data=data,
                     headers={"Content-Type":"application/json"},method="POST"),timeout=10) as response:
        raw=response.read(MAX_REQUEST+1)
    if len(raw)>MAX_REQUEST: raise ValueError("response budget")
    signed=json.loads(raw)
    verify_envelope(signed,public_key,purpose)
    return signed


class AuthorityClient:
    def __init__(self,base,worker,private_key,authority_key,*,tls_context=None):
        self.base=base;self.worker=identifier(worker)
        self.private_key=private_key;self.authority_key=authority_key;self.tls_context=tls_context

    def reserve(self,admission,stream,protocol,candidates):
        import secrets
        from dataclasses import asdict
        nonce=secrets.token_hex(32)
        plan=digest({"capture":admission["receipt"],"stream":list(stream),"protocol":asdict(protocol),
                     "candidates":[asdict(c) for c in candidates]})
        p={"worker":self.worker,"nonce":nonce,"dataset":admission["dataset"],
           "publisher":stream[0],"instrument":stream[1],"start_ns":protocol.start_ns,
           "split_ns":protocol.split_ns,"end_ns":protocol.end_ns,"plan":plan,"issued_ns":time.time_ns()}
        ticket=request_remote(self.base,"/reserve",envelope(p,self.private_key,"reserve-research"),
                              self.authority_key,"research-enrollment",tls_context=self.tls_context)
        t=verify_envelope(ticket,self.authority_key,"research-enrollment")
        for key in ("worker","nonce","plan","start_ns","split_ns","end_ns"):
            if t.get(key)!=p[key]: raise PermissionError("authority ticket binding mismatch")
        if t.get("execution_authority") is not False: raise PermissionError("authority scope")
        return ticket

    def complete(self,ticket,bundle):
        t=verify_envelope(ticket,self.authority_key,"research-enrollment")
        p={"worker":self.worker,"nonce":t["nonce"],"bundle":bundle["receipt"],"issued_ns":time.time_ns()}
        signed=request_remote(self.base,"/complete",envelope(p,self.private_key,"complete-research"),
                              self.authority_key,"research-completion",tls_context=self.tls_context)
        result=verify_envelope(signed,self.authority_key,"research-completion")
        if any(result[k]!=p[k] for k in ("worker","nonce","bundle")) or result["execution_authority"] is not False:
            raise PermissionError("authority completion binding mismatch")
        return signed


def keypair_from_files(root, private, public):
    from .campaign import scope_file
    from .health_contract import private_file
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey,Ed25519PublicKey
    return (Ed25519PrivateKey.from_private_bytes(private_file(scope_file(root,private),32)),
            Ed25519PublicKey.from_public_bytes(scope_file(root,public).read_bytes()))


def client_from_config(root, config):
    fields={"base","worker","private_key","authority_public_key"}
    if "tls" in config: fields.add("tls")
    exact_keys(config,fields)
    private,public=keypair_from_files(root,config["private_key"],config["authority_public_key"])
    from .authority_tls import context_from_config
    ctx=context_from_config(root,config["tls"],server=False) if "tls" in config else None
    return AuthorityClient(config["base"],config["worker"],private,public,tls_context=ctx)


def main():
    import argparse,os
    from .campaign import private_directory,scope_file
    from .admission import load_json
    from .health_contract import private_file
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey,Ed25519PublicKey
    p=argparse.ArgumentParser(description="Single-writer research authority, private mutual TLS optional on loopback")
    p.add_argument("--directory",required=True)
    p.add_argument("--config",required=True)
    p.add_argument("--port",type=int,required=True)
    p.add_argument("--host",default="127.0.0.1")
    args=p.parse_args()
    root=private_directory(args.directory)
    cfg=load_json(scope_file(root,args.config))
    fields={"authority_private_key","workers","aliases"}
    if "tls" in cfg: fields.add("tls")
    exact_keys(cfg,fields)
    key=Ed25519PrivateKey.from_private_bytes(private_file(scope_file(root,cfg["authority_private_key"]),32))
    workers={identifier(k):Ed25519PublicKey.from_public_bytes(scope_file(root,v).read_bytes()) for k,v in cfg["workers"].items()}
    aliases={}
    for item in cfg["aliases"]:
        exact_keys(item,{"dataset","publisher","instrument","asset"})
        key_t=(identifier(item["dataset"]),integer(item["publisher"],1,65535),integer(item["instrument"],1,2**32-1))
        if key_t in aliases: raise ValueError("duplicate alias")
        aliases[key_t]=identifier(item["asset"])
    os.umask(0o077)
    authority=EnrollmentAuthority(root/"authority.sqlite",key,workers,aliases)
    from .authority_tls import context_from_config
    ctx=context_from_config(root,cfg["tls"],server=True) if "tls" in cfg else None
    server=serve(authority,integer(args.port,1024,65535),tls_context=ctx,host=args.host)
    try: server.serve_forever()
    finally: server.server_close()


if __name__=="__main__": main()
