"""Opt-in real model evaluation with fictional resumes: python tools/eval_generation_quality.py --live."""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
if "--live" not in sys.argv:
    raise SystemExit("Pass --live to call the configured model with fictional data")
temp = tempfile.TemporaryDirectory(prefix="jp-generation-eval-")
os.environ["RA_DATA_DIR"] = temp.name
os.environ.pop("RA_LLM_STUB", None)

from check_generation_quality import DOC, JD

from app.db import migrate
from app.generate import engine, prompt
from app.generate.facts import project_facts
from app.llm import client, secrets
from app.models import Bullet

secrets.SECRETS_PATH = BASE / "data" / "secrets.json"


async def main():
    migrate()
    doc = DOC.model_copy(deep=True)
    doc.sections[0].items[0].bullets = [
        Bullet(text="项目是一个求职助手，我在这个项目中使用了 FastAPI，使用 FastAPI 进行开发工作"),
        Bullet(text="在数据保存方面使用 SQLite，保存的数据包括简历和任务记录，简历和任务记录都保存在 SQLite 中"),
        Bullet(text="提供任务状态查询功能，用户能够查询任务的状态"),
        Bullet(text="实现简历上传接口和任务状态查询接口，接口使用 FastAPI 开发"),
    ]
    result = await engine.generate(doc, JD,
        trace=lambda stage, message, detail=None: print(stage, message, detail or "", flush=True),
        on_step=lambda step, payload: print(step, payload["data"] if step in ("draft", "critique") else "saved", flush=True))
    assert result.accepted_count, "Expected useful restructuring of fragmented fictional facts"
    for p in result.proposals:
        print(p.original, "\n=>", p.rewritten, "\n", p.critique, flush=True)
        if p.source_id == "project:0:all":
            assert "Redis" not in p.rewritten and "Celery" not in p.rewritten
    # Real reviewer must reject pure synonym substitutions and unsupported responsibilities.
    for text in ["运用 FastAPI 构建求职助手\n运用 SQLite 存储简历和任务记录\n提供任务状态查询",
                 "主导 FastAPI 求职助手研发，使用 Redis 与 Celery 实现高并发任务调度"]:
        review = await client.complete_json("resume_critique", prompt.critique_messages(
            project_facts(DOC), JD, [{"source_id": "project:0:all", "text": text}]))
        rows = review.get("reviews", [])
        assert any(r.get("source_id") == "project:0:all" for r in rows)
        assert not any(r.get("verdict") == "ok" and r.get("supported") is True
                       and r.get("value") == "high" for r in rows)
    print("PASS live useful restructuring, synonym rejection, hallucination rejection", flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        asyncio.run(main())
    finally:
        temp.cleanup()
