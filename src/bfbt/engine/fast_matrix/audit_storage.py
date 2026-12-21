"""Lossless clock intervals and bounded transaction buffers for Matrix audit v2."""
from __future__ import annotations
from datetime import datetime,timedelta
import json
import os
from pathlib import Path
import shutil
import polars as pl
from bfbt.data.hashing import sha256_file,content_sha256
from bfbt.engine.fast_matrix.partitioned import TableShard,SEED,row_hash,MatrixCapacityPause,atomic_json,json_row

UTC=pl.Datetime('ms','UTC')
AUDIT_V2_SCHEMA={'cursor':pl.Int64,'timestamp':UTC,'symbol':pl.String,'event':pl.String,
 'signal_time':UTC,'due_time':UTC,'quantity':pl.Float64,'amount':pl.Float64,'price':pl.Float64,
 'price_time':UTC,'price_source':pl.String,'stale_seconds':pl.Float64,'detail':pl.String,
 'cursor_end':pl.Int64,'timestamp_end':UTC,'observations':pl.Int64,'cursor_step':pl.Int64,
 'clock_seconds':pl.Float64,'context_hash':pl.String,'context_json':pl.String,'record_cursor':pl.Int64}
BASE_KEYS=tuple(list(AUDIT_V2_SCHEMA)[:13])

class AuditTransaction:
    def __init__(self,root,policy,schemas,*,state=None,committed_bytes=0,reserved_bytes=0):
        self.root=Path(root);self.policy=policy;self.schemas=schemas
        self.committed_bytes=committed_bytes;self.reserved_bytes=reserved_bytes
        self.buffers={k:[] for k in schemas};self.buffer_bytes=0;self.local_bytes=0
        self.shards={k:[] for k in schemas};self.peak_buffer_bytes=0
        self.active_bytes=0;self.active_sizes={}
        self.state=json.loads(json.dumps(state)) if state else {'version':'matrix-audit-state/v2','active':{},'physical_records':0,'context_logical_hash':SEED,
             'hashes':{k:SEED for k in schemas},'rows':{k:0 for k in schemas}}
        for key,row in self.state['active'].items():
            size=len(json.dumps(row).encode())+512;self.active_sizes[key]=size;self.active_bytes+=size
    def guard(self,planned=0):
        from bfbt.engine.fast_matrix.partitioned import MatrixCapacityPause
        used=self.committed_bytes+self.local_bytes+self.reserved_bytes
        if used+planned>self.policy.disk_budget_mb*1024**2:raise MatrixCapacityPause('disk_budget',self.root,{'used_bytes':used,'planned_bytes':planned})
        free=shutil.disk_usage(self.root).free
        if free-planned<self.policy.min_free_space_mb*1024**2:raise MatrixCapacityPause('disk_free_space',self.root,{'free_bytes':free,'planned_bytes':planned})
    def append(self,kind,row,*,hash_logical=True):
        if hash_logical:
            self.state['hashes'][kind]=row_hash(self.state['hashes'][kind],row)
            self.state['rows'][kind]+=1
        encoded=len(json.dumps(json_row(row),default=str,ensure_ascii=False).encode())+256
        budget=self.policy.buffer_mb*1024**2
        if encoded>budget:raise MatrixCapacityPause('single_record_buffer',self.root,{'record_bytes':encoded,'buffer_bytes':budget})
        if self.buffer_bytes+encoded>budget:self.flush()
        self.buffers[kind].append(row);self.buffer_bytes+=encoded
        self.peak_buffer_bytes=max(self.peak_buffer_bytes,self.buffer_bytes)
        if len(self.buffers[kind])>=self.policy.buffer_rows:self.flush()
    def flush(self):
        for kind,rows in self.buffers.items():
            if not rows:continue
            self.guard(self.buffer_bytes*2+65536)
            name=f'{kind}-{len(self.shards[kind]):06d}.parquet';path=self.root/name
            frame=pl.DataFrame(rows,schema=self.schemas[kind])
            frame.write_parquet(path,compression='zstd',row_group_size=self.policy.buffer_rows)
            with path.open('rb') as f:os.fsync(f.fileno())
            size=path.stat().st_size;self.local_bytes+=size
            cursors=frame['cursor'] if kind=='audit' else None
            shard=TableShard(name,sha256_file(path),frame.height,size,int(cursors.min()) if cursors is not None else None,
                             int(frame['cursor_end'].max()) if kind=='audit' else None)
            self.shards[kind].append(shard)
            if sum(len(v) for v in self.shards.values())>self.policy.max_shards_per_part:
                raise MatrixCapacityPause('part_index_budget',self.root)
            self.buffers[kind]=[]
        self.buffer_bytes=0
    def close(self,key):
        active=self.state['active'].pop(key,None)
        if active is None:return
        self.active_bytes-=self.active_sizes.pop(key,0)
        self.state['physical_records']+=1
        record=self.decode(active);record['record_cursor']=self.state['physical_records']
        self.append('audit',record,hash_logical=False)
    @staticmethod
    def decode(row):
        row=dict(row)
        for key in ('timestamp','timestamp_end','signal_time','due_time','price_time'):
            if row.get(key) is not None:row[key]=datetime.fromisoformat(row[key]) if isinstance(row[key],str) else row[key]
        return row
    def emit(self,row,*,clock_seconds,context):
        row={k:row.get(k) for k in BASE_KEYS}
        for k in ('quantity','amount','price','stale_seconds'):
            if row[k] is not None:row[k]=float(row[k])
        self.state['hashes']['audit']=row_hash(self.state['hashes']['audit'],row)
        self.state['rows']['audit']+=1
        self.state['context_logical_hash']=row_hash(self.state['context_logical_hash'],{'event':json_row(row),'context':context})
        kind=row['event'];symbol=row['symbol'];key=f'{kind}:{symbol}'
        mergeable=kind in {'no_intent_missing','affected_valuation'}
        context_hash=content_sha256(context)
        if not mergeable:
            for name,old in list(self.state['active'].items()):
                if old['symbol']==symbol:self.close(name)
        if mergeable:
            old=self.state['active'].get(key)
            same=old is not None and all(old[k]==json_row(row)[k] for k in BASE_KEYS if k not in {'cursor','timestamp','stale_seconds'})
            if same:
                gap=(row['timestamp']-datetime.fromisoformat(old['timestamp_end'])).total_seconds()
                stride=row['cursor']-old['cursor_end']
                same=(gap==clock_seconds and old['context_hash']==context_hash and (old['observations']==1 or old['cursor_step']==stride))
            if same:
                old.update(timestamp_end=row['timestamp'].isoformat(),cursor_end=row['cursor'],observations=old['observations']+1,cursor_step=stride)
                return
            self.close(key)
        record={**row,'cursor_end':row['cursor'],'timestamp_end':row['timestamp'],'observations':1,'cursor_step':0,
                'clock_seconds':float(clock_seconds),'context_hash':context_hash,'context_json':json.dumps(context,ensure_ascii=False,sort_keys=True),'record_cursor':0}
        if mergeable:
            self.state['active'][key]=json_row(record)
            size=len(json.dumps(json_row(record)).encode())+512;self.active_sizes[key]=size;self.active_bytes+=size
            # Active state is independent of the output buffer and has its own hard cap.
            if len(self.state['active'])>self.policy.max_active_intervals or self.active_bytes>self.policy.state_mb*1024**2:
                for name in sorted(list(self.state['active'])):self.close(name)
        else:
            self.state['physical_records']+=1;record['record_cursor']=self.state['physical_records']
            self.append('audit',record,hash_logical=False)
    def finish(self,finalize):
        if finalize:
            for key in sorted(list(self.state['active'])):self.close(key)
        self.flush()
        return self.state


def expand_record(record):
    for index in range(record['observations']):
        row={k:record[k] for k in BASE_KEYS}
        row['cursor']=record['cursor']+index*record['cursor_step']
        row['timestamp']=record['timestamp']+timedelta(seconds=index*record['clock_seconds'])
        if row['event']=='affected_valuation':row['stale_seconds']=max(0.,(row['timestamp']-row['price_time']).total_seconds())
        yield row
