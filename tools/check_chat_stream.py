"""Isolated streaming checks: upstream chunks, tool arguments, live HTTP and browser."""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
temp = tempfile.TemporaryDirectory(prefix="jp-stream-")
os.environ["RA_DATA_DIR"] = temp.name
os.environ.pop("RA_LLM_STUB", None)

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import sync_playwright

from app.agent import chat, conversation, factual, search_history
from app.agent.tools import ToolResult
from app.db import migrate
from app.llm import client
from app.llm.registry import Provider
from app.models import ResumeDoc
from app.repo import resumes
from app.routes.chat import router


def chunk(delta, finish=None):
    return ("data: " + json.dumps({"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}) + "\n\n").encode()


async def upstream_checks():
    seen = []

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield chunk({"content": "第一段\n\n"})
            assert seen == ["第一段\n\n"], "delta must arrive before stream completion"
            yield chunk({"content": "第二段"})
            yield chunk({}, "stop")

    provider = Provider(1, "test", "https://test.invalid/v1", "", [])
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, stream=Stream())
    )) as http:
        with patch.object(client.registry, "resolve", return_value=(provider, "test")):
            reply = await client.chat_with_tools("agent_tools", [], [], client=http, on_delta=seen.append)
    assert reply.content == "第一段\n\n第二段"

    parts = [
        chunk({"tool_calls": [{"index": 1, "id": "b", "function": {"name": "second", "arguments": '{"x":'}}]}),
        chunk({"tool_calls": [{"index": 0, "id": "a", "function": {"name": "first", "arguments": '{}'}}]}),
        chunk({"tool_calls": [{"index": 1, "function": {"arguments": '1}'}}]}),
        chunk({}, "tool_calls"),
    ]
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, content=b"".join(parts))
    )) as http:
        reply = await client._stream_tools(http, provider, {}, {}, seen.append)
    assert [c["id"] for c in reply.tool_calls] == ["a", "b"]
    assert json.loads(reply.tool_calls[1]["function"]["arguments"]) == {"x": 1}

    invalid = chunk({"tool_calls": [{"index": 0, "id": "a", "function": {
        "name": "search_jobs", "arguments": '{"city":'
    }}]}) + chunk({}, "tool_calls")
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, content=invalid)
    )) as http:
        try:
            await client._stream_tools(http, provider, {}, {}, seen.append)
            raise AssertionError("incomplete arguments must not reach tool executor")
        except client.LLMError as exc:
            assert exc.kind == "format"

    attempts = 0

    def interrupted(request):
        nonlocal attempts
        attempts += 1
        return httpx.Response(200, content=chunk({"content": "未完成"}))

    async with httpx.AsyncClient(transport=httpx.MockTransport(interrupted)) as http:
        try:
            await client._stream_tools(http, provider, {}, {}, seen.append)
            raise AssertionError("missing finish must fail")
        except client.LLMError:
            pass
    assert attempts == 1, "never replay partial generation"
    print("PASS upstream incremental delivery, parallel argument assembly, invalid arguments and truncated stream")


def browser_checks():
    migrate()
    rid = resumes.create_resume(ResumeDoc(name="Stream Test"), title="Stream Test")
    cid = conversation.get_for_resume(rid)
    release = threading.Event()
    mode = {"fail": False}
    executions = []

    async def model(task, messages, tools, *, client=None, on_delta=None):
        assert on_delta is not None
        if not any(m["role"] == "tool" for m in messages):
            return globals()["client"].ToolReply("", [{
                "id": "search", "type": "function", "function": {"name": "search_jobs", "arguments": "{}"}
            }], "tool_calls")
        on_delta("第一段已经到达。\n")
        on_delta("\n第二段")
        await asyncio.to_thread(release.wait, 10)
        if mode["fail"]:
            raise globals()["client"].LLMError("SECRET must not leak")
        on_delta("现在完成。")
        return globals()["client"].ToolReply("第一段已经到达。\n\n第二段现在完成。", [], "stop")

    def tool(name, args, state, resume_id, text):
        executions.append(name)
        state["candidates"] = [{"cid": "test1", "title": "测试岗位", "company": "示例公司", "score": 70}]
        return ToolResult(True, "search", "找到一个岗位", {})

    app = FastAPI()
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    with (patch.object(client, "chat_with_tools", side_effect=model),
          patch.object(factual, "requires_evidence", new=AsyncMock(return_value=False)),
          patch.object(chat, "_run_tool", side_effect=tool)):
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            origin = f"http://127.0.0.1:{port}"
            with sync_playwright() as p:
                browser = p.chromium.launch(channel="chrome", headless=True)
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(origin + "/chat")
                page.locator('textarea[name="text"]').fill("请帮我寻找合适的机会")
                page.locator('#chatForm button[type="submit"]').click()
                page.wait_for_function("document.querySelector('#messages').textContent.includes('第一段已经到达。')")
                assert "第二段现在完成" not in page.locator("#messages").inner_text()
                assert page.locator('#chatForm button[type="submit"]').is_disabled()
                assert "测试岗位" in page.locator("#candList").inner_text()
                assert httpx.post(origin + "/chat/stream", data={"text": "重复", "resume_id": rid}).status_code == 409
                release.set()
                page.wait_for_function("document.querySelector('#pilotState').textContent.includes('已完成')")
                assert len(page.locator(".msg-assistant").all()) == 1
                assert conversation.list_messages(cid)[-1]["payload"]["status"] == "complete"
                assert not errors, errors
                page.reload()
                assert "第二段现在完成" in page.locator("#messages").inner_text()
                state = conversation.get_state(cid)
                state["goal"] = {"city": "上海", "keyword": "Python", "job_type": "intern"}
                search_history.save_current(state)
                state.pop("active_search_id")
                state["goal"] = {"city": "北京", "keyword": "Java"}
                state["candidates"] = [{"cid": "bj1", "title": "北京岗位", "score": 60}]
                search_history.save_current(state)
                conversation.set_state(cid, state)
                page.reload()
                page.locator('#searchHistory').click()
                assert page.locator('#queryMenu').is_visible()
                assert page.locator('#queryMenu').inner_text() == '北京 · Java\n上海 · Python'
                page.keyboard.press('Escape')
                assert not page.locator('#queryMenu').is_visible()
                page.locator('#searchHistory').click()
                page.get_by_role('menuitemradio', name='上海 · Python', exact=True).click()
                page.wait_for_function("document.querySelector('#candList').textContent.includes('测试岗位')")
                assert conversation.get_state(cid)["goal"]["city"] == "上海"
                assert page.locator('#searchHistory span').inner_text() == '上海 · Python'
                page.evaluate("renderCandidates(Array.from({length:20},(_,i)=>({cid:'scroll'+i,index:i+1,title:'岗位'+i,company:'示例公司'})))")
                before = page.locator('#searchHistory').bounding_box()
                page.evaluate("document.querySelector('#candList').scrollTop=1000")
                assert page.evaluate("document.querySelector('#candList').scrollTop") > 0
                after = page.locator('#searchHistory').bounding_box()
                assert abs(before['y'] - after['y']) < 1
                page.reload()
                mode["fail"] = True
                page.locator('textarea[name="text"]').fill("再帮我看一下新的方向")
                page.locator('#chatForm button[type="submit"]').click()
                page.wait_for_function("document.querySelector('#pilotState').textContent.includes('未完成')")
                assert "SECRET" not in page.content()
                assert conversation.list_messages(cid)[-1]["payload"]["status"] == "failed"
                browser.close()
            assert len(executions) == 2
            # Disconnect does not cancel the worker, duplicate its action, or lose the final message.
            mode["fail"] = False
            release.clear()
            with httpx.stream("POST", origin + "/chat/stream", data={"text": "请继续查找机会", "resume_id": rid}) as response:
                for line in response.iter_lines():
                    if json.loads(line)["type"] == "delta":
                        break
            assert httpx.post(origin + "/chat/stream", data={"text": "重复", "resume_id": rid}).status_code == 409
            release.set()
            for _ in range(100):
                if conversation.list_messages(cid)[-1]["payload"].get("status") == "complete":
                    break
                time.sleep(.05)
            assert conversation.list_messages(cid)[-1]["payload"]["status"] == "complete"
            assert len(executions) == 3
            print("PASS live browser early paragraph, tools, duplicate guard, persistence, error and disconnect")
        finally:
            release.set()
            server.should_exit = True
            thread.join(timeout=10)
            sock.close()


if __name__ == "__main__":
    try:
        asyncio.run(upstream_checks())
        browser_checks()
    finally:
        temp.cleanup()
