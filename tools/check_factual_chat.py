"""Evidence and publication gates, isolated DB and simulated model responses.

These tests exercise enforcement, not real-model semantic accuracy.
"""
import asyncio
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
temp = tempfile.TemporaryDirectory(prefix="jp-facts-")
os.environ["RA_DATA_DIR"] = temp.name
os.environ.pop("RA_LLM_STUB", None)

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agent import conversation, factual
from app.db import get_conn, migrate
from app.llm import client
from app.models import Bullet, Item, ResumeDoc, Section
from app.repo import resumes
from app.routes.chat import router

migrate()
doc = ResumeDoc(name="测试", sections=[Section(type="project", items=[Item(org="旧项目", bullets=[
    Bullet(text="无关描述" * 200), Bullet(text="使用 FastAPI 开发求职助手")])])])
rid = resumes.create_resume(doc, title="测试")
cid = conversation.get_for_resume(rid)
conversation.add_message(cid, "agent", "你使用了 Redis 和 Celery")
conversation.add_message(cid, "user", "如果我使用 Redis 会怎么样？")
conversation.add_message(cid, "user", "我没有使用 Celery")
question = "我用了哪些后端技术？"
evidence = factual.snapshot(rid, cid, question)
source = next(s for s in evidence["sources"] if "FastAPI" in s["text"])
assert source["id"] == "r:0:0:b:1"  # beyond the old 500-char brief
assert not any(s["text"] == "你使用了 Redis 和 Celery" for s in evidence["sources"])
assert evidence["resume_complete"]


def fact(claim="使用了 FastAPI", sid=source["id"], quote=source["text"]):
    return {"claim": claim, "citations": [{"source_id": sid, "quote": quote}]}


assert factual.validate_citations({"facts": [fact(sid="invented")]}, evidence)[2]
assert factual.validate_citations({"facts": [fact(quote="使用 Redis")]}, evidence)[2]
assert factual.validate_citations({"facts": [fact(sid=["invalid"])]}, evidence)[2]

app = FastAPI()
app.include_router(router)
review_seen = []
scenario = {"bad": False, "user": False, "fail": False}


async def model(task, messages, **kwargs):
    payload = json.loads(messages[-1]["content"])
    if task == "fact_route":
        return {"personal_facts": True}
    if task == "fact_answer":
        current = payload["evidence"]
        if scenario["user"]:
            s = next(s for s in current["sources"] if s["text"] == "我实际使用了 SQLite")
            return {"facts": [fact("使用了 SQLite", s["id"], s["text"])], "advice": [], "uncertain": False}
        return {"facts": [fact("使用了 FastAPI、Redis、Celery" if scenario["bad"] else "使用了 FastAPI")],
                "advice": [], "uncertain": False}
    if task == "fact_verify":
        review_seen.append(payload)
        if scenario["fail"]:
            raise client.LLMError("review failed")
        return {"supported": [not scenario["bad"]], "advice_safe": []}
    raise AssertionError(task)


try:
    with TestClient(app) as api, patch.object(client, "complete_json", side_effect=model), patch.object(
        client, "chat_with_tools", new=AsyncMock(side_effect=AssertionError("must not bypass evidence route"))
    ):
        response = api.post("/chat/stream", data={"resume_id": rid, "text": question})
        events = [json.loads(line) for line in response.text.splitlines()]
        assert not any(e["type"] == "delta" for e in events), "no candidate answer may be streamed before verification"
        done = next(e for e in events if e["type"] == "done")
        assert "FastAPI" in done["reply"] and "Redis" not in done["reply"]
        assert review_seen
        link = re.search(r"(/chat/evidence/[a-f0-9]+)", done["reply"])[1]
        page = api.get(link)
        assert page.status_code == 200 and "使用 FastAPI 开发求职助手" in page.text
        assert page.headers["cache-control"] == "no-store"
        saved = conversation.list_messages(cid)[-1]
        assert saved["content"] == done["reply"]
        # Historical source page survives editing the current resume.
        resumes.replace_doc(rid, ResumeDoc(name="测试"))
        assert "使用 FastAPI 开发求职助手" in api.get(link).text
        resumes.replace_doc(rid, doc)
        scenario["bad"] = True
        result = api.post("/chat/stream", data={"resume_id": rid, "text": question})
        assert "Redis" not in result.text and "Celery" not in result.text
        assert "不足以确认" in result.text
        scenario["bad"] = False
        scenario["fail"] = True
        result = api.post("/chat/stream", data={"resume_id": rid, "text": question})
        assert "FastAPI" not in result.text and "未能完成" in result.text
        scenario["fail"] = False
        scenario["user"] = True
        conversation.add_message(cid, "user", "我实际使用了 SQLite")
        result = api.post("/chat/send", data={"resume_id": rid, "text": question}).json()
        assert "用户在对话中补充" in result["reply"] and "SQLite" in result["reply"]
        assert "简历记载：" not in result["reply"]
        other = resumes.create_resume(ResumeDoc(name="其他", sections=[]), title="其他")
        other_evidence = factual.snapshot(other, conversation.get_for_resume(other), question)
        assert not any("FastAPI" in s["text"] or "SQLite" in s["text"] for s in other_evidence["sources"])
        with patch.object(factual, "MAX_SOURCE_CHARS", 20):
            assert not factual.snapshot(rid, cid, question)["resume_complete"]
        api.post("/chat/clear", data={"resume_id": rid}, follow_redirects=False)
        assert api.get(link).status_code == 404
    # Fail closed on an invalid routing result as well.
    with patch.object(client, "complete_json", new=AsyncMock(return_value={"personal_facts": "false"})):
        try:
            asyncio.run(factual.requires_evidence(question, [], None))
            raise AssertionError("invalid classifier response accepted")
        except client.LLMError:
            pass
    with get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM answer_evidence").fetchone()[0] == 0
    print("PASS source provenance, citation gate, semantic gate, no pre-check deltas, snapshots, isolation, failures and clear")
finally:
    from app.rag.vector_store import close

    close()
    temp.cleanup()
