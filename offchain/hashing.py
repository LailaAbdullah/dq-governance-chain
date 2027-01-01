"""Hashing helpers shared by the assessment, integration and verification scripts.

The same report content must always give the same hash, so reports are
serialized in a canonical form (sorted keys, no extra spaces) before hashing.
Hashes are returned as 0x-prefixed hex strings (32 bytes), which is the
bytes32 format the smart contract expects.
"""
import hashlib
import json
from pathlib import Path


def canonical_json(obj: dict) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def report_hash(report: dict) -> str:
    return "0x" + hashlib.sha256(canonical_json(report).encode("utf-8")).hexdigest()


def file_hash(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return "0x" + digest.hexdigest()


def text_hash(text: str) -> str:
    return "0x" + hashlib.sha256(text.encode("utf-8")).hexdigest()
