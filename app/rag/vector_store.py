"""Rebuildable local Qdrant index. Callers supply the current authoritative corpus.

No text is returned from disk: matches are resolved against the supplied records.
Local mode is single-process; a locked/unavailable store falls back at the caller.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import threading
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from ..config import DATA_DIR
from .embed import embed

INDEX_PATH = DATA_DIR / "vectors"
COLLECTION = "bge_small_zh_v15_v1"
_lock = threading.RLock()
_client: Any = None


def close() -> None:
    global _client
    with _lock:
        if _client is not None:
            _client.close()
            _client = None


atexit.register(close)


def _get_client():
    global _client
    if _client is None:
        from qdrant_client import QdrantClient

        _client = QdrantClient(path=str(INDEX_PATH), force_disable_check_same_thread=True)
    return _client


def scores(texts: list[str], query: str, *, scope: str, version: str = "") -> list[float]:
    """Score *only* current records; a version/content change cannot reuse old evidence."""
    if not texts:
        return []
    from qdrant_client import models

    digest = hashlib.sha256(json.dumps([version, texts], ensure_ascii=False).encode()).hexdigest()
    conditions: list[models.Condition] = [models.FieldCondition(key="scope", match=models.MatchValue(value=scope)),
                  models.FieldCondition(key="corpus", match=models.MatchValue(value=digest))]
    filt = models.Filter(must=conditions)
    with _lock:
        db = _get_client()
        if not db.collection_exists(COLLECTION):
            db.create_collection(COLLECTION, vectors_config=models.VectorParams(size=512, distance=models.Distance.COSINE))
        count = db.count(COLLECTION, count_filter=filt, exact=True).count
        if count != len(texts):
            vectors = embed(texts)
            if len(vectors) != len(texts):
                raise ValueError("Incomplete embedding batch")
            db.upsert(COLLECTION, points=[models.PointStruct(
                id=str(uuid5(NAMESPACE_URL, f"{scope}:{digest}:{i}")), vector=vector,
                payload={"scope": scope, "corpus": digest, "position": i},
            ) for i, vector in enumerate(vectors)], wait=True)
        # Old versions are never searched, even if cleanup fails or a process was interrupted.
        db.delete(COLLECTION, points_selector=models.FilterSelector(filter=models.Filter(
            must=[conditions[0]], must_not=[conditions[1]],
        )), wait=True)
        hits = db.query_points(COLLECTION, query=embed([query])[0], query_filter=filt,
                               limit=len(texts), with_payload=True).points
        result = [0.0] * len(texts)
        seen = set()
        for hit in hits:
            payload = hit.payload or {}
            i = payload.get("position")
            if (payload.get("scope") != scope or payload.get("corpus") != digest
                    or type(i) is not int or not 0 <= i < len(texts) or i in seen):
                raise ValueError("Invalid vector provenance")
            result[i] = float(hit.score)
            seen.add(i)
        if len(seen) != len(texts):
            raise ValueError("Incomplete vector index")
        return result


def delete_scope(scope: str) -> None:
    from qdrant_client import models

    with _lock:
        db = _get_client()
        if db.collection_exists(COLLECTION):
            db.delete(COLLECTION, points_selector=models.FilterSelector(filter=models.Filter(must=[
                models.FieldCondition(key="scope", match=models.MatchValue(value=scope)),
            ])), wait=True)
