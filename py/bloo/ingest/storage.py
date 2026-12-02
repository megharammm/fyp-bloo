"""Content-addressed local storage. One file per sha256, no object store."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class StoredFile:
    hash: str
    relative: str


class Storage:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)

    @staticmethod
    def sha256(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    def put(self, data: bytes, ext: str) -> StoredFile:
        self.root.mkdir(parents=True, exist_ok=True)
        digest = self.sha256(data)
        ext = ext.strip().lstrip(".").lower()
        name = f"{digest}.{ext}" if ext else digest
        path = self.root / name
        if not path.exists():
            path.write_bytes(data)
        return StoredFile(hash=digest, relative=f"raw/{name}")

    def delete(self, digest: str) -> int:
        if not self.root.exists():
            return 0
        removed = 0
        for entry in self.root.iterdir():
            if entry.is_file() and entry.name.startswith(digest):
                entry.unlink()
                removed += 1
        return removed

    def read(self, relative: str) -> bytes:
        path = self.root / Path(relative).name
        return path.read_bytes()
