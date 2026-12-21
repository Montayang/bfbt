"""Task-local writes and borrowed runtime admission. No member or slot management."""
from __future__ import annotations
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import tempfile
from typing import Callable
from bfbt.data.hashing import sha256_file
from bfbt.strategy_research.contracts import FileRef

FORBIDDEN = {".env", ".aws", ".ssh", "credentials", "RESEARCHER_ACCESS.md"}

MAX_METADATA_BYTES=64*1024*1024

def read_metadata(path:Path):
    if path.stat().st_size>MAX_METADATA_BYTES:raise ValueError("metadata byte budget exceeded")
    return json.loads(path.read_text())

def reference(path: Path) -> FileRef:
    path = path.resolve(strict=True)
    if any(p in FORBIDDEN or p.startswith(".env.") for p in path.parts):
        raise ValueError("sensitive sources are not research inputs")
    return FileRef(path=str(path), sha256=sha256_file(path), bytes=path.stat().st_size)

@dataclass(frozen=True)
class RuntimeContext:
    task_root: Path
    read_roots: tuple[Path, ...] = ()
    managed: bool = False
    admission: Callable[[], None] | None = None
    borrowed_writer: bool = False
    writer_lock: Path | None = None
    max_signal_rows: int = 2_000_000
    max_signal_bytes: int = 256 * 1024 * 1024
    def __post_init__(self):
        root = self.task_root.resolve()
        if not any(root.parts[i:i+2]==("data","backtest") for i in range(len(root.parts)-1)):
            raise ValueError("task artifacts must live under data/backtest")
        object.__setattr__(self, "task_root", root)
        if self.writer_lock is not None:
            lock=self.writer_lock.resolve()
            if not lock.is_relative_to(root):raise ValueError("task writer must be inside the task root")
            object.__setattr__(self,"writer_lock",lock)
        object.__setattr__(self, "read_roots", tuple(p.resolve() for p in self.read_roots))
    def output(self, relative: str) -> Path:
        path = (self.task_root / relative).resolve()
        if not path.is_relative_to(self.task_root): raise ValueError("output escapes the task root")
        return path
    def verify(self, ref: FileRef) -> Path:
        path = Path(ref.path).resolve(strict=True)
        if not any(path.is_relative_to(root) for root in (self.task_root, *self.read_roots)):
            raise ValueError("source is outside explicitly approved read roots")
        actual = reference(path)
        if actual.sha256 != ref.sha256 or actual.bytes != ref.bytes:
            raise ValueError(f"source identity changed: {path.name}")
        return path
    def admit(self):
        if self.managed and self.admission is None:
            raise PermissionError("managed execution requires the management Agent's existing admission adapter")
        if self.admission is not None: self.admission()
    @contextmanager
    def writer(self):
        # A controller may already own the canonical task writer. Never reacquire it.
        if self.borrowed_writer:
            if not self.managed: raise ValueError("borrowed writer requires a managed runtime")
            self.admit()
            lock=(self.writer_lock or self.output("state/writer.lock")).resolve()
            descriptors=getattr(self.admission,"descriptors",())
            if not any(Path(path).resolve()==lock for _,path in descriptors):raise PermissionError("borrowed task writer requires its actual canonical descriptor")
            yield
            return
        self.task_root.mkdir(parents=True, exist_ok=True)
        path = self.writer_lock or self.output("state/writer.lock")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try: yield
            finally: fcntl.flock(lock, fcntl.LOCK_UN)

def write_json(path: Path, payload, *, immutable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False, default=str) + "\n"
    if immutable and path.exists():
        if path.read_text() != encoded: raise FileExistsError(f"immutable artifact differs: {path}")
        return
    fd, tmp = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(encoded); stream.flush(); os.fsync(stream.fileno())
        if immutable:
            try: os.link(tmp, path)
            except FileExistsError:
                if path.read_text() != encoded: raise
        else: os.replace(tmp, path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def publish_manifest(root: Path, payload):
    files = {str(p.relative_to(root)): reference(p).model_dump(mode="json")
             for p in sorted(root.rglob("*")) if p.is_file() and p.name != "manifest.json"}
    value = {**payload, "files": files}
    write_json(root / "manifest.json", value, immutable=True)
    return value

def verify_manifest(ctx: RuntimeContext, ref: FileRef):
    path = ctx.verify(ref)
    manifest = read_metadata(path)
    for name, raw in manifest["files"].items():
        file = FileRef.model_validate(raw)
        actual = (path.parent / name).resolve()
        if not actual.is_relative_to(path.parent) or Path(file.path).resolve() != actual:
            raise ValueError("artifact inventory escapes its root")
        ctx.verify(file)
    return manifest


def verify_native(ctx, ref):
    from bfbt.data.manifests import load_manifest_auto
    path = ctx.verify(ref)
    manifest = load_manifest_auto(path)
    for item in manifest.artifact_hashes:
        actual = (path.parent/item.path).resolve()
        if not actual.is_relative_to(path.parent): raise ValueError("native artifact path escapes run")
        ctx.verify(FileRef(path=str(actual),sha256=item.sha256,bytes=item.byte_size))
    return manifest

@dataclass(frozen=True)
class InheritedAdmission:
    """Validate actual inherited exclusive flock descriptors; never acquire/release slots."""
    descriptors: tuple[tuple[int, str], ...]
    def __call__(self):
        if not self.descriptors: raise PermissionError("an actual inherited admission lease is required")
        for fd, canonical in self.descriptors:
            expected = Path(canonical).resolve(strict=True)
            info = os.fstat(fd); actual = expected.stat()
            if (info.st_dev, info.st_ino) != (actual.st_dev, actual.st_ino): raise PermissionError("admission descriptor is not the canonical lock inode")
            fdinfo = Path(f"/proc/self/fdinfo/{fd}").read_text()
            if not any("FLOCK" in line and "WRITE" in line for line in fdinfo.splitlines() if line.startswith("lock:")):
                raise PermissionError("admission descriptor does not hold an exclusive flock")
    @property
    def fds(self): return tuple(fd for fd,_ in self.descriptors)
