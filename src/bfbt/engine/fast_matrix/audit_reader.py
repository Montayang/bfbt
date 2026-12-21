"""Lossless ordered audit expansion using a disk index and bounded active merge."""
from __future__ import annotations
import csv
import heapq
import json
from pathlib import Path
import shutil
import sqlite3
from bfbt.data.hashing import sha256_file
from bfbt.engine.fast_matrix.audit_storage import BASE_KEYS,AuditTransaction,expand_record
from bfbt.engine.fast_matrix.partitioned import row_hash,SEED,MatrixCapacityPause,atomic_json


def iter_logical_audit(table, scratch, *, max_observations, max_disk_bytes, max_active=100000,include_context=False):
    if table.logical_rows>max_observations:raise ValueError('expanded observation budget exceeded before export')
    scratch=Path(scratch);scratch.mkdir(parents=True,exist_ok=False)
    database=scratch/'intervals.sqlite'
    connection=sqlite3.connect(database)
    connection.execute('PRAGMA cache_size=-2048');connection.execute('PRAGMA temp_store=FILE')
    connection.execute('CREATE TABLE intervals(cursor INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
    def guard(planned=0):
        used=sum(p.stat().st_size for p in scratch.iterdir() if p.is_file())
        if used+planned>max_disk_bytes:raise MatrixCapacityPause('audit_export_disk_budget',scratch,{'used_bytes':used})
        if shutil.disk_usage(scratch).free<planned+65536:raise MatrixCapacityPause('audit_export_disk_free',scratch)
    try:
        for batch in table.iter_batches():
            values=[]
            for row in batch.iter_rows(named=True):
                n=row['observations']
                if n<1 or row['cursor_end']!=row['cursor']+(n-1)*row['cursor_step'] or (n>1 and (row['cursor_step']<=0 or row['clock_seconds']<=0)):
                    raise ValueError('invalid interval endpoints/counts')
                from datetime import timedelta
                if row['timestamp']+timedelta(seconds=(n-1)*row['clock_seconds'])!=row['timestamp_end']:
                    raise ValueError('invalid interval time endpoint')
                from bfbt.engine.fast_matrix.partitioned import json_row
                values.append((row['cursor'],json.dumps(json_row(row),ensure_ascii=False,sort_keys=True)))
            guard(sum(len(v.encode()) for _,v in values)*2+65536)
            connection.executemany('INSERT INTO intervals VALUES (?,?)',values);connection.commit();guard()
        source=iter(connection.execute('SELECT payload FROM intervals ORDER BY cursor'))
        def read_next():
            item=next(source,None)
            return AuditTransaction.decode(json.loads(item[0])) if item else None
        def expand_with_context(record):
            for row in expand_record(record):
                yield {**row,'context_json':record['context_json'],'context_hash':record['context_hash'],'record_cursor':record['record_cursor']}
        upcoming=read_next();heap=[];sequence=0;expected=1;digest=SEED;context_digest=SEED
        while upcoming is not None or heap:
            while upcoming is not None and (not heap or upcoming['cursor']<=heap[0][0]):
                iterator=iter(expand_with_context(upcoming));first=next(iterator)
                heapq.heappush(heap,(first['cursor'],sequence,first,iterator));sequence+=1
                if len(heap)>max_active:raise MatrixCapacityPause('audit_export_active_interval_budget',scratch)
                upcoming=read_next()
            cursor,seq,row,iterator=heapq.heappop(heap)
            if cursor!=expected:raise ValueError('audit cursor duplicate/gap/regression')
            expected+=1
            legacy={k:row[k] for k in BASE_KEYS};digest=row_hash(digest,legacy)
            from bfbt.engine.fast_matrix.partitioned import json_row
            context_digest=row_hash(context_digest,{'event':json_row(legacy),'context':json.loads(row['context_json'])})
            yield row if include_context else legacy
            following=next(iterator,None)
            if following is not None:heapq.heappush(heap,(following['cursor'],seq,following,iterator))
        if table.context_logical_hash is not None and context_digest!=table.context_logical_hash:raise ValueError('logical context audit hash mismatch')
        if expected-1!=table.logical_rows or digest!=table.logical_hash:raise ValueError('logical audit count/hash mismatch')
    finally:connection.close()


def export_audit_csv(table,output,*,max_observations,max_disk_bytes,allow_write=False,min_free_space_mb=128):
    if not allow_write:raise PermissionError('audit export requires write authorization')
    output=Path(output)
    if output.exists():raise FileExistsError('audit export never overwrites an existing artifact')
    if not any(output.resolve().parts[i:i+2]==('data','backtest') for i in range(len(output.resolve().parts)-1)):
        raise ValueError('exports belong under data/backtest')
    output.mkdir(parents=True,exist_ok=False)
    path=output/'audit.csv';rows=0
    try:
        import io
        fields=(*BASE_KEYS,'context_json','context_hash','record_cursor')
        with path.open('w',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader()
            used=stream.tell();sort_bytes=None
            for row in iter_logical_audit(table,output/'sort-index',max_observations=max_observations,max_disk_bytes=max_disk_bytes,include_context=True):
                if sort_bytes is None:sort_bytes=sum(p.stat().st_size for p in (output/'sort-index').iterdir() if p.is_file())
                buffer=io.StringIO(newline='');csv.DictWriter(buffer,fieldnames=fields).writerow(row)
                text=buffer.getvalue();size=len(text.encode('utf-8'))
                if used+size+sort_bytes+65536>max_disk_bytes:raise MatrixCapacityPause('audit_export_disk_budget',output,{'written_bytes':used,'index_bytes':sort_bytes})
                if shutil.disk_usage(output).free<size+max(65536,min_free_space_mb*1024**2):raise MatrixCapacityPause('audit_export_disk_free',output)
                stream.write(text);used+=size;rows+=1
            stream.flush()
        atomic_json(output/'manifest.json',{'version':'matrix-audit-export/v1','status':'succeeded','observations':rows,
            'logical_hash':table.logical_hash,'context_logical_hash':table.context_logical_hash,'max_disk_bytes':max_disk_bytes,'csv_bytes':path.stat().st_size,'csv_sha256':sha256_file(path)})
    except Exception as exc:
        atomic_json(output/'status.json',{'status':'incomplete','reason':type(exc).__name__,'message':str(exc),'written_rows':rows})
        raise
    return path
