"""Bounded read-only DataBento metadata preflight; does not purchase/download data."""
from __future__ import annotations
import time
from institutional.evidence import digest
from .contracts import DATASETS,integer,identifier,finite_number,NS_MAX


def estimate(metadata, *, dataset, schema, symbols, start_ns, end_ns, max_rows, max_cost_usd):
    if dataset not in DATASETS-{"SYNTHETIC"} or schema not in {"mbp-1","mbp-10"}:
        raise PermissionError("unsupported capture scope")
    symbols=tuple(symbols)
    if not 1<=len(symbols)<=50 or len(set(symbols))!=len(symbols):
        raise ValueError("bounded unique symbol scope required")
    for symbol in symbols:identifier(symbol)
    integer(start_ns,1,NS_MAX-1);integer(end_ns,start_ns+1,NS_MAX)
    if end_ns-start_ns>31*86400*10**9:raise ValueError("maximum 31 day estimate window")
    integer(max_rows,1,250000)
    finite_number(max_cost_usd,0,10000)
    if schema not in metadata.list_schemas(dataset):
        raise PermissionError("schema not listed by provider")
    args=dict(dataset=dataset,schema=schema,symbols=list(symbols),start=start_ns,end=end_ns,stype_in="raw_symbol")
    count=integer(metadata.get_record_count(**args),0,2**63-1)
    cost=finite_number(metadata.get_cost(**args),0,1e12)
    report={"dataset":dataset,"schema":schema,"symbols":symbols,"start_ns":start_ns,"end_ns":end_ns,
            "estimated_records":count,"estimated_cost_usd":cost,"max_records":max_rows,"max_cost_usd":max_cost_usd,
            "within_budget":0<count<=max_rows and cost<=max_cost_usd,
            "observed_ns":time.time_ns(),"authenticated_metadata_call_completed":True,
            "download_authorized":False,"entitlement_verified":False,"execution_authority":False}
    report["receipt"]=digest(report)
    return report


def main():
    import argparse,json,databento
    from .campaign import private_directory,scope_file
    from .admission import load_json
    from .contracts import exact_keys
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--directory",required=True);p.add_argument("--config",required=True)
    p.add_argument("--credential",required=True)
    a=p.parse_args();root=private_directory(a.directory)
    cfg=load_json(scope_file(root,a.config))
    exact_keys(cfg,{"dataset","schema","symbols","start_ns","end_ns","max_rows","max_cost_usd"})
    key_path=scope_file(root,a.credential)
    # The credential is only read from the private scoped directory, never logged.
    if key_path.stat().st_mode&0o077 or not key_path.is_file():raise PermissionError("private API credential required")
    key=key_path.read_text().strip()
    if not key or len(key)>256 or not key.isascii() or not key.isprintable():raise ValueError("credential format")
    try:
        receipt=estimate(databento.Historical(key=key).metadata,**cfg)
    except Exception:
        # Provider errors can contain request details; fail without leaking them.
        raise SystemExit("metadata estimate failed; inspect provider access privately") from None
    print(json.dumps(receipt,sort_keys=True))


if __name__=="__main__":main()
