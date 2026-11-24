"""Real local Qdrant, deterministic embeddings; no personal data or model API calls."""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
temp = tempfile.TemporaryDirectory(prefix="jp-vectors-")
os.environ["RA_DATA_DIR"] = temp.name

from app.agent import conversation, factual
from app.db import migrate
from app.models import Bullet, Item, ResumeDoc, Section
from app.rag import vector_store as store
from app.repo import resumes

calls = []


def fake_embed(texts):
    calls.append(texts)
    return [[float("Python" in t), float("Java" in t)] + [0.0] * 510 for t in texts]


try:
    with patch.object(store, "embed", fake_embed):
        first = store.scores(["Python", "Java"], "Python", scope="resume:1", version="a")
        assert first[0] > first[1]
        store.close()
        calls.clear()
        assert store.scores(["Python", "Java"], "Python", scope="resume:1", version="a") == first
        assert calls == [["Python"]], "Restart should reuse document vectors"
        other = store.scores(["Java"], "Python", scope="resume:2", version="a")
        assert other == [0.0], "Other resume must never see Python evidence"
        assert store.scores(["Java"], "Python", scope="resume:1", version="b") == [0.0]
        assert store._get_client().count(store.COLLECTION).count == 2, "Old version must be pruned"
        store.delete_scope("resume:1")
        assert store._get_client().count(store.COLLECTION).count == 1
        with patch.object(store, "embed", side_effect=RuntimeError("interrupted indexing")):
            try:
                store.scores(["Python"], "Python", scope="resume:2", version="b")
                raise AssertionError("Must not serve the old version")
            except RuntimeError:
                pass
        assert store.scores(["Python"], "Python", scope="resume:2", version="b") == [1.0]
    migrate()
    doc = ResumeDoc(sections=[Section(type="project", items=[Item(org="Demo", bullets=[
        *[Bullet(text="ordinary experience " * 15) for _ in range(150)],
        Bullet(text="Used FastAPI to build a job assistant"),
    ])])])
    rid = resumes.create_resume(doc, title="Synthetic")
    cid = conversation.get_for_resume(rid)
    with patch.object(store, "scores", side_effect=RuntimeError("locked index")):
        evidence = factual.snapshot(rid, cid, "FastAPI")
    assert evidence["retrieval_mode"] == "keyword_fallback"
    assert not evidence["resume_complete"]
    assert any("FastAPI" in s["text"] for s in evidence["sources"]), "Relevant tail must survive truncation"
    with patch.object(store, "embed", fake_embed):
        evidence = factual.snapshot(rid, cid, "FastAPI")
    assert evidence["retrieval_mode"] == "hybrid"
    assert any("FastAPI" in s["text"] for s in evidence["sources"])
    resumes.delete_resume(rid)
    print("PASS: persistence, isolation, edits, deletion, failed rebuild, recovery")
finally:
    store.close()
    temp.cleanup()
