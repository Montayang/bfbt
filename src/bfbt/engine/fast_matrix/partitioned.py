"""Versioned disk tables, verified bounded reads and layout-independent row hashes."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
from typing import Mapping
import polars as pl
import pyarrow.parquet as pq
from bfbt.data.hashing import sha256_file

TABLE_VERSION = 'matrix-partitioned-table/v1'
SEED = hashlib.sha256(b'matrix-logical-rows/v1').hexdigest()

def json_row(row):
    return {k:v.isoformat() if isinstance(v,datetime) else v for k,v in row.items()}

def row_hash(previous, row):
    encoded=json.dumps(json_row(row),sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
    return hashlib.sha256(bytes.fromhex(previous)+encoded).hexdigest()

def atomic_json(path, value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.pending')
    with tmp.open('w') as stream:
        json.dump(value,stream,ensure_ascii=False,sort_keys=True,allow_nan=False,default=str)
        stream.flush();os.fsync(stream.fileno())
    os.replace(tmp,path)
    fd=os.open(path.parent,os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)

@dataclass(frozen=True)
class TableShard:
    path: str
    sha256: str
    rows: int
    bytes: int
    cursor_min: int | None=None
    cursor_max: int | None=None
    def as_dict(self):return dict(self.__dict__)

@dataclass(frozen=True)
class PartitionedTable:
    """Explicit alternative to DataFrame: callers must choose bounded iteration."""
    root: Path
    shards: tuple[TableShard,...]
    schema: Mapping[str,pl.DataType]
    logical_hash: str
    logical_rows: int
    kind: str
    context_logical_hash: str | None = None
    @property
    def height(self):return sum(p.rows for p in self.shards)
    @property
    def byte_size(self):return sum(p.bytes for p in self.shards)
    def iter_batches(self, batch_rows=4096, *, verify=True):
        if not 1<=batch_rows<=65536:raise ValueError('batch rows outside bounded reader contract')
        root=self.root.resolve()
        for shard in self.shards:
            path=(root/shard.path).resolve()
            if not path.is_relative_to(root):raise ValueError('table shard escapes root')
            if verify and (path.stat().st_size!=shard.bytes or sha256_file(path)!=shard.sha256):raise ValueError('table shard missing/truncated/tampered')
            source=pq.ParquetFile(path)
            if source.metadata.num_rows!=shard.rows:raise ValueError('table shard row count mismatch')
            for batch in source.iter_batches(batch_size=batch_rows):
                frame=pl.from_arrow(batch)
                if frame.columns!=list(self.schema):raise ValueError('table shard schema field order mismatch')
                yield frame.cast(dict(self.schema))
    def iter_rows(self, batch_rows=4096):
        for batch in self.iter_batches(batch_rows):yield from batch.iter_rows(named=True)
    def collect(self, *, max_rows, max_bytes):
        if self.height>max_rows or self.byte_size>max_bytes:raise ValueError('explicit materialization budget exceeded')
        frames=[];used=0
        for batch in self.iter_batches():
            used+=batch.estimated_size()
            if used>max_bytes:raise ValueError('decoded materialization byte budget exceeded')
            frames.append(batch)
        return pl.concat(frames) if frames else pl.DataFrame(schema=dict(self.schema))
    def scan(self):
        if not self.shards:return pl.DataFrame(schema=dict(self.schema)).lazy()
        return pl.scan_parquet([self.root/p.path for p in self.shards])
    def index(self):
        return {'version':TABLE_VERSION,'schema_version':'matrix-audit-interval/v2' if self.kind=='audit' else 'matrix-economic-ledger/v1','order':'physical record order; expanded audit uses logical cursor','kind':self.kind,'logical_hash':self.logical_hash,'context_logical_hash':self.context_logical_hash,'logical_rows':self.logical_rows,
                'physical_rows':self.height,'stored_bytes':self.byte_size,'schema':{k:str(v) for k,v in self.schema.items()},
                'shards':[s.as_dict() for s in self.shards]}

class MatrixCapacityPause(ValueError):
    """Recoverable storage pause, distinct from an accounting/data failure."""
    def __init__(self,reason,workspace,details=None):
        self.reason=reason;self.workspace=str(workspace);self.details=details or {}
        super().__init__(f'Matrix capacity paused: {reason}; workspace={workspace}')
    def as_dict(self):return {'status':'capacity_paused','reason':self.reason,'workspace':self.workspace,'details':self.details}
