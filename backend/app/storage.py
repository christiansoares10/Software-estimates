"""Content-addressed blob storage on disk, partitioned by company so a storage
key can never resolve across tenants."""
import hashlib
from pathlib import Path

from . import config


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _path(key: str) -> Path:
    p = (config.STORAGE_DIR / key).resolve()
    if config.STORAGE_DIR.resolve() not in p.parents:
        raise ValueError("invalid storage key")
    return p


def put(company_id: str, area: str, data: bytes, suffix: str = "") -> str:
    digest = sha256(data)
    key = f"{company_id}/{area}/{digest[:2]}/{digest}{suffix}"
    p = _path(key)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(p)
    return key


def get(key: str) -> bytes:
    return _path(key).read_bytes()


def path(key: str) -> Path:
    return _path(key)
