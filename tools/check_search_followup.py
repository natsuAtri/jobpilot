"""Confirmation routing and diagnostic boundaries; --live uses fictional history only."""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
temp = tempfile.TemporaryDirectory(prefix="jp-followup-")
os.environ["RA_DATA_DIR"] = temp.name
os.environ.pop("RA_LLM_STUB", None)

from app.agent import chat, factual, tools
from app.llm import client

HISTORY = [{"role": "user", "content": "找深圳的agent岗位 不要线下面试的"},
           {"role": "assistant", "content": "无法可靠筛选面试方式。要我按深圳+agent方向+按你的简历匹配先搜一批吗？面试形式待确认。数量要几个（比如5个）？"}]


async def main():
    with patch.object(chat, "_history", return_value=HISTORY), \
            patch.object(chat, "_context_block", return_value=""), \
            patch.object(factual, "requires_evidence", AsyncMock(return_value=False)), \
            patch.object(factual, "answer", AsyncMock()) as answer, \
            patch.object(chat, "_agent_loop", AsyncMock(return_value=("搜索结果", "search"))) as loop:
        reply, intent = await chat._agent_turn_async(1, "可以 先搜吧", {}, 1)
        assert intent == "search" and loop.await_count == 1 and not answer.called
        assert HISTORY[1] in loop.call_args.args[0]
    with patch.object(chat, "_history", return_value=HISTORY), \
            patch.object(chat, "_context_block", return_value=""), \
            patch.object(factual, "requires_evidence", AsyncMock(side_effect=client.LLMError("empty"))), \
            patch.object(chat, "_agent_loop", AsyncMock()) as loop:
        reply, intent = await chat._agent_turn_async(1, "可以 先搜吧", {}, 1)
        assert intent == "chat" and "请求识别" in reply and "经历" not in reply and not loop.called
    with patch.object(client, "complete_json", AsyncMock(return_value={"personal_facts": False})) as complete:
        assert not await factual.requires_evidence("可以", HISTORY, None)
        assert complete.call_args.kwargs["max_tokens"] >= 1024
    if "--live" in sys.argv:
        from app.db import migrate
        from app.llm import secrets
        secrets.SECRETS_PATH = BASE / "data" / "secrets.json"
        migrate()
        for text, history, expected in [("可以 先搜吧", HISTORY, False), ("可以", HISTORY, False),
                ("可以", [{"role": "assistant", "content": "要核对你用过哪些后端技术吗？"}], True)]:
            assert await factual.requires_evidence(text, history, None) is expected
        reply = await client.chat_with_tools("agent_tools", [
            {"role": "system", "content": tools.SYSTEM_PROMPT}, *HISTORY,
            {"role": "user", "content": "可以 先搜吧"}], tools.TOOLS)
        calls = [c["function"] for c in reply.tool_calls]
        assert calls and all(c["name"] == "search_jobs" for c in calls), calls
        args = json.loads(calls[0]["arguments"])
        assert args["city"] == "深圳" and "agent" in args["keyword"].lower(), args
        print("PASS live contextual confirmation and search tool selection (no job search executed)")
    print("PASS history continuity, route failure diagnostics, output budget")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        temp.cleanup()
