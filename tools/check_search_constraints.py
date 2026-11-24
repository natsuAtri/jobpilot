"""Capability checks and loop termination; --live also evaluates real semantic routing."""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
temp = tempfile.TemporaryDirectory(prefix="jp-search-check-")
os.environ["RA_DATA_DIR"] = temp.name
os.environ.pop("RA_LLM_STUB", None)

from app.agent import chat, search_constraints
from app.agent.tools import ToolResult

question = "找深圳的agent岗位 不要线下面试的"
with patch.object(search_constraints, "unsupported", AsyncMock(return_value=["不要线下面试"])), \
        patch.object(chat, "_do_search") as search:
    result = chat._tool_search({"keyword": "agent", "city": "深圳"}, {}, 1, question)
    assert result.error_kind == "unsupported_constraint" and not search.called
with patch.object(search_constraints, "unsupported", AsyncMock(return_value=[])):
    state = {"candidates": [{"title": "Agent开发"}, {"title": "AI销售"}, {"title": "生态 bd"}]}
    result = chat._tool_exclude({"words": "销售,BD"}, state, 1, question)
    assert result.error_kind == "unrequested_filter" and len(state["candidates"]) == 3
    result = chat._tool_exclude({"words": "销售,BD"}, state, 1, "排除销售、BD")
    assert result.data["removed"] == 2 and len(state["candidates"]) == 1
assert chat._exclusion_words("销售,BD，外包、销售;中介") == ["销售", "BD", "外包", "中介"]


async def main():
    call = {"id": "test", "type": "function", "function": {
        "name": "search_jobs", "arguments": json.dumps({"keyword": "agent", "city": "深圳"})}}
    reply = SimpleNamespace(tool_calls=[call], content="", finish_reason="tool_calls")
    with patch("app.llm.client.chat_with_tools", AsyncMock(return_value=reply)), \
            patch.object(chat, "_run_tool", return_value=ToolResult(True, "search", "最新候选", {})) as run, \
            patch.object(chat.trace, "record"):
        text, _ = await chat._agent_loop([], question, {}, 1, None)
        assert run.call_count == 1 and text.count("最新候选") == 1 and "停止" in text
    reply.tool_calls = [{**call, "id": str(i), "function": {
        "name": "ask_job_detail", "arguments": json.dumps({"index": i})}} for i in range(12)]
    with patch("app.llm.client.chat_with_tools", AsyncMock(return_value=reply)), \
            patch.object(chat, "_run_tool", return_value=ToolResult(True, "detail", "岗位详情", {})) as run, \
            patch.object(chat.trace, "record"):
        await chat._agent_loop([], "看这些岗位", {}, 1, None)
        assert run.call_count == 8, "Batch must respect the tool budget"
    if "--live" in sys.argv:
        from app.db import migrate
        from app.llm import secrets
        secrets.SECRETS_PATH = BASE / "data" / "secrets.json"
        migrate()
        for text, expected in [(question, True), ("只接受全程视频面试的深圳AI岗位", True),
                               ("找深圳agent实习岗位", False), ("排除销售、BD", False),
                               ("先不筛面试方式，找深圳agent岗位", False)]:
            assert bool(await search_constraints.unsupported(text)) == expected, text
            print("PASS semantic:", text, flush=True)
    print("PASS unsupported constraints, unrequested filters, separators, repeated calls, batch budget")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        asyncio.run(main())
    finally:
        temp.cleanup()
