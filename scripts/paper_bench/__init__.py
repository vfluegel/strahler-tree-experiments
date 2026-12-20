"""CAV 2027 paper experiments. All paths in the protocol are local."""
import hashlib
import json
import os
import struct
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NS = 10**9
GIB = 1 << 30
RECORD = struct.Struct("<QB")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode()


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sync(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(path, data):
    """Immutable file. A torn temporary file is never a commit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(path.suffix + ".part")
    with part.open("wb") as stream:
        stream.writelines([data] if isinstance(data,bytes) else data)
    if path.exists():
        require(sha(path) == sha(part), f"changed frozen file {path}")
        part.unlink()
        return
    sync(part)
    part.rename(path)
    sync(path.parent)


def freeze(path, value):
    data = encode(value)
    key = hashlib.sha256(data).hexdigest()
    blob = path.parent / "manifests" / key
    publish(blob, data)
    if path.exists():
        require(sha(path) == key, f"changed {path}, use a new campaign")
    else:
        os.link(blob, path)
        sync(path.parent)
    return key
