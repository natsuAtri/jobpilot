"""对话式 agent 的路由。"""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse

from ..agent import chat as chat_agent
from ..agent import conversation as conv
from ..agent import search_history
from ..db import get_conn
from ..repo import resumes as resume_repo
from ..templating import templates

router = APIRouter()
_stream_tasks: dict[int, asyncio.Task] = {}


@router.get("/chat/evidence/{evidence_id}")
async def evidence_page(request: Request, evidence_id: str):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM answer_evidence WHERE id=?", (evidence_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "来源记录不存在")
    snapshot = json.loads(row["snapshot_json"])
    return templates.TemplateResponse(request, "chat_evidence.html", {
        "active": "chat", "snapshot": snapshot,
        "sources": {s["id"]: s for s in snapshot["sources"]},
    }, headers={"Cache-Control": "no-store"})


def _searches(conversation_id: int) -> list[dict]:
    return search_history.summaries(conv.get_state(conversation_id))


@router.post("/chat/search/select")
async def select_search(resume_id: int = Form(...), search_id: str = Form(...)):
    if resume_repo.load_doc(resume_id) is None:
        raise HTTPException(404, "简历不存在")
    cid = conv.get_for_resume(resume_id)
    if cid in _stream_tasks:
        raise HTTPException(409, "请等本轮回复完成后切换查询")

    def restore():
        with chat_agent._lock_for(cid):
            state = conv.get_state(cid)
            if search_history.restore(state, search_id=search_id) is None:
                raise HTTPException(404, "查询记录不存在")
            conv.set_state(cid, state)
            return {"candidates": _public_candidates(cid), "searches": _searches(cid)}

    return await asyncio.to_thread(restore)


def _public_candidates(conversation_id: int) -> list[dict]:
    """给前端渲染候选卡片用的精简数据（含 JD，供「查看详情」展开）。"""
    state = conv.get_state(conversation_id)
    out = []
    for index, item in enumerate(state.get("candidates") or [], start=1):
        out.append({
            "index": index,
            "cid": item.get("cid"),
            "title": item.get("title") or "",
            "company": item.get("company") or "",
            "location": item.get("location") or "",
            "score": item.get("score"),
            "salary": item.get("salary") or "",
            "experience": item.get("experience") or "",
            "url": item.get("url") or "",
            "jd": item.get("description") or "",
        })
    return out


@router.get("/chat")
async def chat_page(request: Request):
    resumes = resume_repo.list_resumes()
    selected = request.cookies.get("jp-resume")
    current = next((r for r in resumes if str(r["id"]) == selected), resumes[0] if resumes else None)
    conversation_id = conv.get_for_resume(int(current["id"])) if current else None
    return templates.TemplateResponse(
        request, "chat.html",
        {
            "active": "chat",
            "messages": conv.list_messages(conversation_id) if conversation_id else [],
            "candidates": _public_candidates(conversation_id) if conversation_id else [],
            "searches": _searches(conversation_id) if conversation_id else [],
            "resume_id": current["id"] if current else None,
            "has_resume": bool(resumes),
            "current_resume": current,
            "resumes": resumes,
        },
    )


async def _run_turn(conversation_id: int, text: str, resume_id: int) -> dict:
    conv.add_message(conversation_id, "user", text)
    # agent 的处理里有同步 Playwright 调用，必须放到线程池里跑，
    # 不能在 asyncio 事件循环里直接执行。
    result = await asyncio.to_thread(chat_agent.handle, conversation_id, text, resume_id)
    conv.add_message(
        conversation_id, "agent", result["reply"],
        {"intent": result["intent"], "suggestions": result.get("suggestions", [])},
    )
    return {
        "reply": result["reply"],
        "intent": result["intent"],
        "suggestions": result.get("suggestions", []),
        "candidates": _public_candidates(conversation_id),
        "searches": _searches(conversation_id),
    }


@router.post("/chat/send")
async def chat_send_json(text: str = Form(...), resume_id: int = Form(...)):
    """前端 fetch 用：立即返回 JSON，由前端追加消息（不整页刷新）。"""
    text = text.strip()
    if not text:
        return JSONResponse({"reply": "", "suggestions": [], "candidates": []})
    if resume_repo.load_doc(resume_id) is None:
        raise HTTPException(404, "简历不存在，请刷新后重新选择")
    conversation_id = conv.get_for_resume(resume_id)
    if conversation_id in _stream_tasks:
        raise HTTPException(409, "上一轮仍在处理，请稍后刷新查看结果")
    return JSONResponse(await _run_turn(conversation_id, text, resume_id))


@router.post("/chat/stream")
async def chat_stream(text: str = Form(...), resume_id: int = Form(...)):
    text = text.strip()
    if not text:
        raise HTTPException(400, "请输入消息")
    if resume_repo.load_doc(resume_id) is None:
        raise HTTPException(404, "简历不存在，请刷新后重新选择")
    conversation_id = conv.get_for_resume(resume_id)
    if conversation_id in _stream_tasks:
        raise HTTPException(409, "上一轮仍在处理，请稍后刷新查看结果")
    queue: asyncio.Queue = asyncio.Queue()
    loop = asyncio.get_running_loop()
    connected = True
    partial = ""

    def receive(event: dict) -> None:
        nonlocal partial
        if event["type"] == "reset":
            partial = ""
        elif event["type"] == "delta":
            partial += event["text"]
        if connected:
            queue.put_nowait(event)

    def publish(event: dict) -> None:
        loop.call_soon_threadsafe(receive, event)

    async def run() -> None:
        try:
            conv.add_message(conversation_id, "user", text)
            result = await asyncio.to_thread(chat_agent.handle, conversation_id, text, resume_id, publish)
            payload = {"intent": result["intent"], "suggestions": result.get("suggestions", []), "status": "complete"}
            conv.add_message(conversation_id, "agent", result["reply"], payload)
            receive({"type": "done", **result, "candidates": _public_candidates(conversation_id),
                     "searches": _searches(conversation_id)})
        except Exception:
            # Do not expose upstream errors, credentials or automatically replay tools.
            note = "本轮回复未完成。已执行的操作不会自动重跑，请刷新查看已有结果后再继续。"
            reply = (partial.rstrip() + "\n\n" if partial else "") + note
            conv.add_message(conversation_id, "agent", reply, {"status": "failed"})
            receive({"type": "error", "reply": reply, "candidates": _public_candidates(conversation_id),
                     "searches": _searches(conversation_id)})
        finally:
            _stream_tasks.pop(conversation_id, None)
            if connected:
                queue.put_nowait(None)

    # Keep a strong reference: disconnecting the browser must not repeat/abandon side effects.
    _stream_tasks[conversation_id] = asyncio.create_task(run())

    async def events():
        nonlocal connected
        try:
            yield json.dumps({"type": "status", "text": "已收到，正在处理…"}, ensure_ascii=False) + "\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    event = {"type": "heartbeat"}
                if event is None:
                    break
                yield json.dumps(event, ensure_ascii=False) + "\n"
        finally:
            connected = False

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"})


@router.post("/chat")
async def chat_send(text: str = Form(...), resume_id: int = Form(...)):
    """无 JS 时的回退：整页提交。"""
    text = text.strip()
    if resume_repo.load_doc(resume_id) is None:
        raise HTTPException(404, "简历不存在")
    conversation_id = conv.get_for_resume(resume_id)
    if conversation_id in _stream_tasks:
        raise HTTPException(409, "上一轮仍在处理，请稍后刷新查看结果")
    if text:
        await _run_turn(conversation_id, text, resume_id)
    return RedirectResponse("/chat", status_code=303)


@router.post("/chat/resume")
async def select_resume(resume_id: int = Form(...)):
    if resume_repo.load_doc(resume_id) is None:
        raise HTTPException(404, "简历不存在，请刷新后重新选择")
    response = RedirectResponse("/chat", status_code=303)
    response.set_cookie("jp-resume", str(resume_id), max_age=31536000, httponly=True, samesite="lax")
    return response


@router.post("/chat/clear")
async def chat_clear(resume_id: int = Form(...)):
    if resume_repo.load_doc(resume_id) is None:
        raise HTTPException(404, "简历不存在")
    conversation_id = conv.get_for_resume(resume_id)
    if conversation_id in _stream_tasks:
        raise HTTPException(409, "本轮仍在处理，请完成后再开启新对话")
    conv.clear_messages(conversation_id)
    with get_conn() as conn:
        conn.execute("DELETE FROM answer_evidence WHERE conversation_id=?", (conversation_id,))
    conv.set_state(conversation_id, {})
    return RedirectResponse("/chat", status_code=303)


@router.get("/agent")
async def legacy_agent():
    """旧的一键 Agent 页已并入对话，保留重定向避免老链接 404。"""
    return RedirectResponse("/chat", status_code=303)
