"""Bounded native DBN v3 MBP-1 and MBP-10 decoder and field-by-field reconciliation.

Only a conservative subset is admitted. Actual venue receive time is never
represented as observed local availability. No provider network calls.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import io
import json
import struct
from dataclasses import asdict
from pathlib import Path

from institutional.evidence import digest
from .contracts import HEADER, MAX_BYTES, MAX_ROWS, NS_MAX, integer, file_bytes

MAX_DECODED = 128*1024*1024


def decompress(raw):
    if raw[:4] == b"\x28\xb5\x2f\xfd":
        import zstandard as zstd
        decoder=zstd.ZstdDecompressor().decompressobj()
        out=bytearray()
        for offset in range(0,len(raw),4096):
            if decoder.eof:
                raise ValueError("trailing or concatenated DBN compression frames")
            out.extend(decoder.decompress(raw[offset:offset+4096]))
            if len(out)>MAX_DECODED:
                raise ValueError("expanded DBN exceeds budget")
        if not decoder.eof or decoder.unused_data:
            raise ValueError("truncated or trailing compressed DBN frame")
        return bytes(out)
    if len(raw)>MAX_DECODED:
        raise ValueError("DBN exceeds budget")
    return raw


def frame_count(data, schema="mbp-1"):
    # Independent framing audit: native v3 MBP-1 and MBP-10, no ts_out.
    size,rtype={"mbp-1":(80,1),"mbp-10":(368,10)}[schema]
    if len(data)<8 or data[:4]!=b"DBN\x03":
        raise ValueError("only DBN v3 is presently qualified")
    metadata_size=struct.unpack_from("<I",data,4)[0]
    offset=8+metadata_size
    if not 8<offset<len(data) or (len(data)-offset)%size:
        raise ValueError("truncated or unexpected DBN record framing")
    count=(len(data)-offset)//size
    integer(count,1,MAX_ROWS)
    for i in range(offset,len(data),size):
        if data[i]!=size//4 or data[i+1]!=rtype:
            raise ValueError("unexpected DBN record length/type")
    return count


def decode(raw, definitions, *, dataset, modeled_delay_ns, schema="mbp-1"):
    import databento as db
    import databento_dbn as dbn
    integer(modeled_delay_ns,1,60_000_000_000)
    data=decompress(raw)
    declared=frame_count(data,schema)
    store=db.DBNStore.from_bytes(data)
    if (str(store.schema)!=schema or store.dataset!=dataset or store.metadata.ts_out
            or store.metadata.partial or store.metadata.not_found or store.metadata.limit is not None):
        raise ValueError("unsupported or partial native DBN metadata")
    rows=[]
    last=0
    for message in store:
        if not isinstance(message,{"mbp-1":dbn.MBP1Msg,"mbp-10":dbn.MBP10Msg}[schema]):
            raise ValueError("unexpected native DBN message")
        event,received=int(message.ts_event),int(message.ts_recv)
        integer(event,1,NS_MAX)
        integer(received,event,NS_MAX-modeled_delay_ns)
        flags=int(message.flags)
        # Bad timestamps and unknown publisher-specific semantics are blocked.
        if flags & (8|2|32):
            raise ValueError("bad receive clock, snapshot or publisher-specific flag")
        publisher,instrument=int(message.publisher_id),int(message.instrument_id)
        if str(db.Publisher.from_int(publisher).dataset)!=dataset:
            raise ValueError("publisher does not belong to dataset")
        symbol=[d["symbol"] for d in definitions if d["publisher_id"]==publisher
                and d["instrument_id"]==instrument and d["start_ns"]<=event<d["end_ns"]]
        if len(symbol)!=1:
            raise ValueError("ambiguous or missing dated instrument definition")
        available=received+modeled_delay_ns
        if available<last:
            raise ValueError("native availability order regression")
        last=available
        bid,ask=int(message.bid_px_00),int(message.ask_px_00)
        bs,as_=int(message.bid_sz_00),int(message.ask_sz_00)
        # Intermediate event records do not expose a complete book.
        if flags & 4:
            kind="GAP"
        elif str(message.action)=="R" or not flags & 128 or bid==dbn.UNDEF_PRICE or ask==dbn.UNDEF_PRICE or not bs or not as_:
            kind="WITHDRAW"
        else:
            kind="QUOTE"
            integer(bid,1,10**16)
            integer(ask,bid,10**16)
        fields=(bid,ask,bs,as_) if kind=="QUOTE" else (None,)*4
        from .contracts import Quote
        rows.append(Quote(len(rows)+1,publisher,instrument,symbol[0],event,received,available,
                          int(message.sequence),flags,kind,*fields,None))
        if len(rows)>declared:
            raise ValueError("native decoder exceeds frame count")
    if len(rows)!=declared:
        raise ValueError("native decoder/frame count disagreement")
    return tuple(rows)


def csv_bytes(rows):
    out=io.StringIO(newline="")
    writer=csv.DictWriter(out,fieldnames=HEADER,lineterminator="\n")
    writer.writeheader()
    for record in rows:
        writer.writerow(asdict(record))
    return out.getvalue().encode()


def reconcile(raw, definitions, supplied, *, dataset, modeled_delay_ns, schema="mbp-1"):
    decoded=decode(raw,definitions,dataset=dataset,modeled_delay_ns=modeled_delay_ns,schema=schema)
    if decoded!=tuple(supplied):
        raise ValueError("native DBN/normalized rows disagree")
    # Second independent path: DataFrame projection from actual native SDK.
    # Compare exact numeric raw values and timestamps, not rounded prices.
    import databento as db
    df=db.DBNStore.from_bytes(decompress(raw)).to_df(price_type="fixed",pretty_ts=False,map_symbols=False)
    if len(df)!=len(decoded):
        raise ValueError("native dataframe count mismatch")
    required={"publisher_id","instrument_id","ts_event","flags","sequence","bid_px_00","ask_px_00","bid_sz_00","ask_sz_00"}
    if not required<=set(df.columns):
        raise ValueError("native dataframe schema mismatch")
    for row,record in zip(decoded,df.itertuples()):
        if (row.publisher_id,row.instrument_id,row.event_ns,row.venue_recv_ns,row.flags,row.sequence)!=(
                int(record.publisher_id),int(record.instrument_id),int(record.ts_event),int(record.Index),int(record.flags),int(record.sequence)):
            raise ValueError("native dataframe identity/clock mismatch")
        if row.kind=="QUOTE" and (row.bid_nano,row.ask_nano,row.bid_size,row.ask_size)!=(
                int(record.bid_px_00),int(record.ask_px_00),int(record.bid_sz_00),int(record.ask_sz_00)):
            raise ValueError("native dataframe quote price/size mismatch")
    depth_root=None
    if schema=="mbp-10":
        # Preserve an independently reconciled commitment to all ten levels,
        # but never expose deeper levels to fill simulation.
        columns=[f"{field}_{level:02d}" for level in range(10)
                 for field in ("bid_px","ask_px","bid_sz","ask_sz","bid_ct","ask_ct")]
        if not set(columns)<=set(df.columns):
            raise ValueError("missing depth fields")
        hasher=hashlib.sha256()
        native=db.DBNStore.from_bytes(decompress(raw))
        for msg,record in zip(native,df[columns].itertuples(index=False,name=None),strict=True):
            values=tuple(int(getattr(msg,c)) for c in columns)
            if values!=tuple(int(v) for v in record):
                raise ValueError("native depth disagreement")
            hasher.update(struct.pack("<"+"q"*len(values),*values))
        depth_root=hasher.hexdigest()
    report={"native_schema":schema,"depth_root":depth_root,"depth_fill_authority":False,"raw_sha256":hashlib.sha256(raw).hexdigest(),"rows":len(decoded),
            "row_root":digest([q.proof for q in decoded]),"modeled_delay_ns":modeled_delay_ns,
            "native_dbn_equivalence_verified":True,"external_completeness_verified":False,
            "provider_authentication_verified":False,"execution_authority":False}
    report["receipt"]=digest(report)
    return report


def main():
    from .campaign import private_directory,scope_file
    p=argparse.ArgumentParser(description="Offline DBN normalizer; private files only")
    p.add_argument("--directory",required=True)
    p.add_argument("--raw",required=True)
    p.add_argument("--definitions",required=True)
    p.add_argument("--dataset",required=True)
    p.add_argument("--delay-ns",type=int,required=True)
    p.add_argument("--output",required=True)
    p.add_argument("--schema",choices=["mbp-1","mbp-10"],default="mbp-1")
    args=p.parse_args()
    root=private_directory(args.directory)
    raw=file_bytes(scope_file(root,args.raw))
    definitions=json.loads(file_bytes(scope_file(root,args.definitions),16*1024*1024))
    rows=decode(raw,definitions,dataset=args.dataset,modeled_delay_ns=args.delay_ns,schema=args.schema)
    import os
    fd=os.open(scope_file(root,args.output),os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as f:
        f.write(csv_bytes(rows)); f.flush(); os.fsync(f.fileno())
    print(json.dumps({"rows":len(rows),"scope":"RESEARCH_ONLY","raw_sha256":hashlib.sha256(raw).hexdigest()}))


if __name__=="__main__":
    main()
