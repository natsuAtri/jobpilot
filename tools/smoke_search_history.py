"""Search recall and constraint regression; isolated database and fake search service."""

import sys
import tempfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock, patch

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
from app import db
from app.agent import chat, conversation, search_history, tools
from app.models import Item, ResumeDoc, Section
from app.search.model import SearchJob

doc = ResumeDoc(name="测试", sections=[Section(type="education", items=[Item(org="测试大学", role="本科")])])


def job(id, title, city="上海", education="本科", experience="无需经验"):
    return SearchJob(
        source_id=id,
        title=title,
        company="测试公司",
        location=city,
        education=education,
        experience=experience,
        description="Python 开发",
        url="https://example.test/" + id,
    )


sh = [
    job("sh1", "AI开发实习生"),
    job("sh2", "Python实习生"),
    job("bad", "服务认证审查员", experience="2年及以上"),
    job("phd", "AI算法实习生", education="博士"),
    job("other", "AI开发实习生", "北京"),
]
hz = [job("hz1", "AI开发实习生", "杭州")]
state = {"candidates": [], "filters": {}, "goal": {}, "cid_seq": 0, "resume_id": 1}
with (
    patch.object(chat.resume_repo, "load_doc", return_value=doc),
    patch.object(chat, "_score_job", return_value=80) as score,
    patch.object(chat, "search_51job", return_value=sh) as search,
):
    result = chat._tool_search(
        {"keyword": "AI开发 实习", "city": "上海", "job_type": "intern", "match_resume": True, "min_score": 70},
        state,
        1,
        "找上海适合我的AI实习岗位",
    )
    assert [c["source_id"] for c in state["candidates"]] == ["sh1", "sh2"]
    first = deepcopy(state["candidates"])
    first_id = state["active_search_id"]
    search.return_value = hz
    chat._tool_search({"keyword": "AI开发 实习", "city": "杭州"}, state, 1, "换杭州看看")
    assert state["goal"]["job_type"] == "intern" and state["goal"]["min_score"] == 70 and state["goal"]["match_resume"]
    second_id = state["active_search_id"]
    second = deepcopy(state["candidates"])
    state["pending"] = {"kind": "tailor", "indices": [1]}
    search.reset_mock()
    score.reset_mock()
    restored = chat._tool_recall({"city": "上海"}, state, 1, "上次上海的岗位呢")
    assert restored.ok and state["candidates"] == first and state["active_search_id"] == first_id
    search.assert_not_called()
    score.assert_not_called()
    assert "pending" not in state
    assert chat._resolve_candidate(state, 2, "")["source_id"] == "sh2"
    assert first_id in chat._context_block(state, 1) and second_id in chat._context_block(state, 1)
    # A failed new search after recalling an older batch must preserve that exact active batch.
    search.side_effect = RuntimeError("offline")
    try:
        chat._tool_search({"keyword": "AI开发 实习", "city": "深圳"}, state, 1, "换深圳")
    except RuntimeError:
        pass
    else:
        raise AssertionError("expected error")
    assert state["active_search_id"] == first_id and state["goal"]["city"] == "上海" and state["candidates"] == first
    search.side_effect = None
    search.return_value = []
    before = deepcopy(state["candidates"])
    missing = chat._tool_recall({"city": "成都"}, state, 1, "成都那批呢")
    assert not missing.ok and state["candidates"] == before
    # Empty results do not trigger nationwide / keyword relaxation.
    search.reset_mock()
    chat._tool_search({"keyword": "AI开发 实习", "city": "深圳"}, state, 1, "深圳重新找")
    assert search.call_count == 1 and not state["candidates"]
    assert "未自动放宽" in state["last_search_note"]
    # A fresh search may return the same identity; only pagination deduplicates against current list.
    search.return_value = sh
    chat._tool_search({"keyword": "AI开发 实习", "city": "上海"}, state, 1, "上海重新搜一批")
    assert [c["source_id"] for c in state["candidates"]] == ["sh1", "sh2"]
    third_id = state["active_search_id"]
    assert third_id != first_id
    chat._tool_search({"keyword": "AI开发 实习", "city": "上海"}, state, 1, "重新搜")
    assert len(state["candidates"]) == 2
    with tempfile.TemporaryDirectory() as temp, patch.object(db, "DB_PATH", Path(temp) / "test.db"):
        db.migrate()
        cid = conversation.get_active()
        conversation.set_state(cid, state)
        reloaded = conversation.get_state(cid)
        assert search_history.restore(reloaded, first_id)["id"] == first_id
        assert reloaded["candidates"] == first
        assert search_history.restore(reloaded, second_id)["id"] == second_id
        assert reloaded["candidates"] == second
    assert not tools.validate(), tools.validate()
    # Generic 'internship' cannot replace the user's resume-specific job direction.
    with patch.object(chat.plan_mod, "search_keywords", new=AsyncMock(return_value=["AI开发"])):
        chat._tool_search(
            {"keyword": "实习", "city": "上海", "job_type": "intern", "match_resume": True}, state, 1, "找适合我的实习"
        )
        assert search.call_args.args[0] == "AI开发"
        assert state["goal"]["job_type"] == "intern"
print(
    "PASS: exact cross-city recall, IDs/order/scores, persistent snapshots, inherited internship and score constraints, education gate, empty/failing searches, no network on recall, fresh-search dedup scope"
)
