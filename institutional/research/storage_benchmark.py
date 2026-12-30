"""Matched synthetic storage benchmark; no production ArcticDB use."""
from __future__ import annotations
import time
import tempfile
from pathlib import Path
from institutional.evidence import digest
from .contracts import integer


def benchmark(*,rows=10000,repeats=3,arctic_nonproduction=False):
    import numpy as np
    import pandas as pd
    import duckdb
    import pyarrow
    integer(rows,100,250000);integer(repeats,2,20)
    frame=pd.DataFrame({"ts":np.arange(rows,dtype=np.int64),"price":np.arange(rows,dtype=np.int64)*3+100,
                        "size":np.arange(rows,dtype=np.int64)%100+1})
    begin,end=rows//4,rows*3//4
    expected=frame[(frame.ts>=begin)&(frame.ts<end)].reset_index(drop=True)
    expected_hash=digest(expected.values.tolist())
    results={}
    with tempfile.TemporaryDirectory(prefix="scorpion-storage-fixture-") as tmp:
        path=Path(tmp)/"data.parquet"
        start=time.perf_counter_ns();frame.to_parquet(path,index=False);write=time.perf_counter_ns()-start
        def parquet_query():
            return pd.read_parquet(path,filters=[("ts",">=",begin),("ts","<",end)])
        conn=duckdb.connect(":memory:")
        conn.register("input_frame",frame)
        start=time.perf_counter_ns();conn.execute("CREATE TABLE ticks AS SELECT * FROM input_frame");duck_write=time.perf_counter_ns()-start
        def duck_query():
            return conn.execute("SELECT * FROM ticks WHERE ts>=? AND ts<? ORDER BY ts",[begin,end]).df()
        backends=[("parquet",write,parquet_query),("duckdb",duck_write,duck_query)]
        if arctic_nonproduction is True:
            from arcticdb import Arctic, QueryBuilder
            ac=Arctic("lmdb://"+str(Path(tmp)/"arctic"))
            lib=ac.create_library("synthetic")
            start=time.perf_counter_ns();lib.write("ticks",frame);arctic_write=time.perf_counter_ns()-start
            def arctic_query():
                q=QueryBuilder();q=q[(q["ts"]>=begin)&(q["ts"]<end)]
                return lib.read("ticks",query_builder=q).data
            backends.append(("arcticdb",arctic_write,arctic_query))
        for name,write,query in backends:
            samples=[]
            for _ in range(repeats):
                start=time.perf_counter_ns();out=query();duration=time.perf_counter_ns()-start
                if digest(out[["ts","price","size"]].values.tolist())!=expected_hash:
                    raise RuntimeError(f"{name} result mismatch")
                samples.append(duration)
            results[name]={"write_ns":write,"query_ns":samples,"rows_verified":len(expected)}
        conn.close()
    return {"scope":"synthetic-only","rows":rows,"repeats":repeats,"result_root":expected_hash,
            "backends":results,"versions":{"duckdb":duckdb.__version__,"pyarrow":pyarrow.__version__},
            "cold_cache_controlled":False,"production_throughput_verified":False,"execution_authority":False}


if __name__=="__main__":
    import argparse,json
    p=argparse.ArgumentParser()
    p.add_argument("--rows",type=int,default=50000)
    p.add_argument("--repeats",type=int,default=5)
    p.add_argument("--arctic-nonproduction",action="store_true")
    a=p.parse_args()
    print(json.dumps(benchmark(rows=a.rows,repeats=a.repeats,arctic_nonproduction=a.arctic_nonproduction),indent=2))
