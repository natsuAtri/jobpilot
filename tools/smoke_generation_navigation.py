import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
from app.routes import generate as g


async def check():
    with (
        patch.object(g, "_job_or_404", return_value={"id": 1, "title": "AI Engineer"}),
        patch.object(g.resume_repo, "list_resumes", return_value=[{"id": 2}]),
        patch.object(g.templates, "TemplateResponse", side_effect=lambda req, name, ctx: (name, ctx)),
        patch.object(g.gen_progress, "get", return_value={"status": "running", "steps": []}),
    ):
        g._inflight[(2, 1)] = "active-task"
        name, ctx = await g.review_page(None, 1, resume_id=2)
        assert name == "generate_progress.html" and ctx["run_id"] == "active-task"
        name, ctx = await g.review_page(None, 1, resume_id=2, run="old-task")
        assert ctx["run_id"] == "active-task"
        g._inflight.clear()
    with patch.object(g.gen_progress, "create", return_value="one"), patch.object(g.threading, "Thread") as thread:
        assert g._start(1, 2) == g._start(1, 2) == "one"
        assert thread.call_count == 1
        g._inflight.clear()
    with (
        patch.object(g, "_job_or_404", return_value={"id": 1}),
        patch.object(g.resume_repo, "list_resumes", return_value=[{"id": 2}]),
        patch.object(g.gen_progress, "get", return_value={"status": "done"}),
        patch.object(g.gen_repo, "find_run", return_value=None),
        patch.object(g.templates, "TemplateResponse", side_effect=lambda req, name, ctx: (name, ctx)),
    ):
        name, ctx = await g.review_page(None, 1, resume_id=2, run="done-task")
        assert name == "generate_review.html"


asyncio.run(check())
from jinja2 import Environment, FileSystemLoader

e = Environment(loader=FileSystemLoader(str(BASE / "templates")))
e.globals["asset_version"] = lambda: "test"
h = e.get_template("generate_review.html").render(
    job={"id": 1, "title": "AI"}, resumes=[{"id": 2, "title": "R"}], resume_id=2, items=[], suggestions=[], accepted=0
)
assert "开始生成" not in h and "重新生成" not in h and "开始匹配" not in h
assert 'href="/jobs/1"' not in h
assert h.count("document.querySelectorAll('form.gen-ajax')") == 1
print(
    "PASS: early review resolves active task, stale links prefer active run, repeat start deduped, completed run opens review, no manual generation controls"
)
