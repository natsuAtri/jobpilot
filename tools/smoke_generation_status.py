"""Regression checks for task progress questions; no model or real database required."""

import sys
from pathlib import Path
from unittest.mock import patch

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
from app.agent import chat
from app.generate import progress
from app.repo import generations
from app.routes import generate

state = {"queue": [{"job_id": 1, "title": "AI工程师", "run_id": "task1", "resume_id": 2}], "candidates": []}
with (
    patch.object(chat.conv, "get_state", return_value=state),
    patch.object(chat.conv, "set_state"),
    patch.object(chat.trace, "record"),
    patch.object(chat.trace, "new_turn"),
    patch.object(generations, "find_run", return_value=None),
    patch.object(progress, "get", return_value={"status": "done"}),
    patch.object(chat, "_agent_turn") as model,
    patch.object(generate, "_start") as start,
):
    result = chat.handle(1, "定制好了吗 给我看一下", 2)
    assert result["intent"] == "generation_status"
    assert "定制已完成" in result["reply"] and "/jobs/1/generate?resume_id=2" in result["reply"]
    model.assert_not_called()
    start.assert_not_called()
with patch.object(generations, "find_run", return_value=None):
    for status, expected in [("running", "仍在定制中"), ("error", "未完成"), ("interrupted", "未完成")]:
        with patch.object(progress, "get", return_value={"status": status}):
            assert expected in chat._generation_status(state, 2)
with patch.object(
    chat.conv,
    "list_messages",
    return_value=[
        {"role": "agent", "content": "任务已提交 [查看](/jobs/1/generate?resume_id=2)"},
        {"role": "user", "content": "好了没"},
    ],
):
    history = chat._history(1)
    assert history[0]["role"] == "assistant" and "任务已提交" in history[0]["content"]
with (
    patch.object(generations, "find_run", return_value={"id": 5, "status": "draft"}),
    patch.object(generations, "load_steps", return_value={}),
    patch.object(generations, "list_items", return_value=[{"id": 1}]),
):
    assert "定制已完成" in chat._generation_status({"queue": [{"job_id": 1, "title": "Legacy"}]}, 2)
assert "没有查到" in chat._generation_status({"queue": []}, 2)
print(
    "PASS: exact completion query bypasses model, actual running/error/interrupted states, legacy completed result, assistant history, no generation side effects"
)
