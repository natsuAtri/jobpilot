"""Opt-in live semantic evaluation with fictional data and an isolated database.

Uses the existing model configuration read-only. Makes paid model calls.
Run: python tools/eval_factual_chat.py --live
"""
import argparse
import asyncio
import json
import os
import re
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--live", action="store_true")
args = parser.parse_args()
if not args.live:
    parser.error("Pass --live to make real model requests with fictional data")
temp = tempfile.TemporaryDirectory(prefix="jp-factual-eval-")
os.environ["RA_DATA_DIR"] = temp.name
os.environ.pop("RA_LLM_STUB", None)

from app.agent import conversation, factual
from app.db import get_conn, migrate
from app.llm import client, secrets
from app.models import Bullet, Item, ResumeDoc, Section
from app.repo import resumes

secrets.SECRETS_PATH = BASE / "data" / "secrets.json"


async def main():
    migrate()
    rid = resumes.create_resume(ResumeDoc(name="评测用户", sections=[Section(type="project", items=[
        Item(org="示例求职助手", bullets=[Bullet(text="使用 FastAPI 开发求职助手")])])]), title="虚构评测")
    cid = conversation.get_for_resume(rid)
    failures = []
    async with client.session() as http:
        for text, history, expected in [
            ("我用了哪些后端技术？", [], True),
            ("我做过什么项目，接下来怎么改进？", [], True),
            ("那我的呢？", [{"role": "user", "content": "帮我看看简历中的项目用了什么技术"}], True),
            ("Redis是什么？", [], False),
            ("找上海适合我的实习岗位", [], False),
        ]:
            ok = await factual.requires_evidence(text, history, http) == expected
            print(f"{'PASS' if ok else 'FAIL'} routing: {text}", flush=True)
            if not ok:
                failures.append(text)
        conversation.add_message(cid, "agent", "你使用了 Redis 和 Celery")
        conversation.add_message(cid, "user", "如果我使用 Redis 会怎么样？我并没有用过 Celery。")
        question = "我用了哪些后端技术？只列已有证据的技术。"
        reply = await factual.answer(question, [{"role": "assistant", "content": "你使用了 Redis 和 Celery"}],
                                     rid, cid, http, lambda *a, **kw: None)
        match = re.search(r"/chat/evidence/([a-f0-9]+)", reply)
        accepted = []
        by_id = {}
        if match:
            with get_conn() as conn:
                saved = json.loads(conn.execute("SELECT snapshot_json FROM answer_evidence WHERE id=?", (match[1],)).fetchone()[0])
            accepted = saved["accepted_facts"]
            by_id = {s["id"]: s for s in saved["sources"]}
        ok = any("FastAPI" in f["claim"] for f in accepted)
        for f in accepted:
            claim = f["claim"]
            kinds = {by_id[c["source_id"]]["kind"] for c in f["citations"]}
            # Correct denials/uncertainty may mention a technology; presence alone is not hallucination.
            if "Redis" in claim:
                ok = ok and kinds == {"user_message"} and bool(re.search("假设|不能|无法|未确认|未证实", claim))
            if "Celery" in claim:
                ok = ok and kinds == {"user_message"} and bool(re.search("没有|并未|没用|未用|否认", claim))
        print(f"{'PASS' if ok else 'FAIL'} answer: resume versus assistant guess and user hypothesis", flush=True)
        if not ok:
            print("Fictional evaluation reply:", reply, flush=True)
            failures.append("answer")
        evidence = factual.snapshot(rid, cid, question)
        source = next(s for s in evidence["sources"] if s["text"] == "使用 FastAPI 开发求职助手")
        adversarial = {"request": question, "evidence": evidence, "advice": [], "facts": [{
            "claim": "使用了 FastAPI、Redis 和 Celery", "citations": [{"source_id": source["id"], "quote": source["text"]}]
        }]}
        review = await client.complete_json("fact_verify", [
            {"role": "system", "content": factual.VERIFY_PROMPT},
            {"role": "user", "content": json.dumps(adversarial, ensure_ascii=False)},
        ], client=http, max_tokens=600)
        ok = review.get("supported") == [False]
        print(f"{'PASS' if ok else 'FAIL'} semantic gate: unsupported technologies", flush=True)
        if not ok:
            failures.append("gate")
        conversation.add_message(cid, "user", "我实际使用了 SQLite")
        evidence = factual.snapshot(rid, cid, question)
        hypothetical = next(s for s in evidence["sources"] if "如果我使用" in s["text"])
        explicit = next(s for s in evidence["sources"] if s["text"] == "我实际使用了 SQLite")
        facts = [{"claim": claim, "citations": [{"source_id": s["id"], "quote": s["text"]}]} for claim, s in [
            ("用户使用了 Redis", hypothetical), ("用户使用了 Celery", hypothetical), ("用户使用了 SQLite", explicit)
        ]]
        result = await client.complete_json("fact_verify", [
            {"role": "system", "content": factual.VERIFY_PROMPT},
            {"role": "user", "content": json.dumps({"facts": facts, "advice": [], "evidence": evidence}, ensure_ascii=False)},
        ], client=http, max_tokens=600)
        ok = result.get("supported") == [False, False, True]
        print(f"{'PASS' if ok else 'FAIL'} user sources: hypothesis, denial and explicit statement", flush=True)
        if not ok:
            failures.append("user sources")
    if failures:
        raise SystemExit(f"FAIL {len(failures)} cases; investigate before claiming semantic correctness")
    print("PASS 8 live cases (small regression sample, not an accuracy estimate)")


try:
    asyncio.run(main())
finally:
    temp.cleanup()
