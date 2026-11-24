"""Project edits, factual/value gates, checkpoint isolation and atomic application."""
import asyncio
import copy
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))

from app.generate import engine
from app.models import Bullet, Item, ResumeDoc, Section

DOC = ResumeDoc(sections=[Section(type="project", items=[
    Item(org="求职助手", bullets=[Bullet(text="使用 FastAPI 开发求职助手"),
        Bullet(text="使用 SQLite 保存简历和任务记录"), Bullet(text="支持任务状态查询")]),
    Item(org="其他项目", bullets=[Bullet(text="使用 Redis 缓存商品数据")]),
])])
SID = "project:0:all"
JD = "使用 FastAPI 开发后端接口，熟悉数据库持久化"
DRAFT = {"rewrites": [{"source_id": SID, "bullets": [{
    "text": "基于 FastAPI 开发求职助手，使用 SQLite 持久化简历与任务记录，并提供任务状态查询功能",
    "quotes": [b.text for b in DOC.sections[0].items[0].bullets],
}], "reason": "整合分散的后端技术与功能，减少重复描述", "requirement": "使用 FastAPI 开发后端接口"}]}
REVIEW = {"reviews": [{"source_id": SID, "verdict": "ok", "supported": True,
                       "value": "high", "reason": "事实有依据，整合了技术与对应功能"}]}


async def run(draft=None, review=None, **kwargs):
    async def model(task, messages):
        return copy.deepcopy(DRAFT if task == "resume_draft" and draft is None else
                             draft if task == "resume_draft" else REVIEW if review is None else review)
    with patch("app.generate.strategy.plan", AsyncMock(return_value={"focus": [{"source_id": SID}]})), \
            patch("app.generate.suggest.suggest", AsyncMock(return_value=[{"title": "补充真实成果"}])), \
            patch("app.generate.engine.client.complete_json", side_effect=model):
        return await engine.generate(DOC, JD, **kwargs)


async def main():
    saved = {}
    result = await run(on_step=lambda k, v: saved.update({k: v}))
    assert result.accepted_count == 1
    doc = DOC.model_copy(deep=True)
    assert engine.apply_to_doc(doc, result.proposals) == 1
    assert len(doc.sections[0].items[0].bullets) == 1, "Merged originals must not remain"
    assert doc.sections[0].items[1] == DOC.sections[0].items[1]
    assert doc.sections[0].items[0].bullets[0].source == "generate"
    item = {**result.proposals[0].as_dict(), "accepted": 0}
    doc = DOC.model_copy(deep=True)
    assert engine.apply_items_to_doc(doc, [item]) == 0 and doc == DOC
    item["accepted"] = 1
    assert engine.apply_items_to_doc(doc, [item]) == 1
    stale = DOC.model_copy(deep=True)
    stale.sections[0].items[0].bullets[0].text = "修改后的内容"
    try:
        engine.apply_items_to_doc(stale, [item])
        raise AssertionError("Must reject stale edits")
    except ValueError:
        pass
    for verdict in ["noop", "edit"]:
        review = copy.deepcopy(REVIEW)
        review["reviews"][0]["verdict"] = verdict
        assert not (await run(review=review)).proposals
    for field, value in [("supported", False), ("supported", "true"), ("value", "low")]:
        review = copy.deepcopy(REVIEW)
        review["reviews"][0][field] = value
        assert not (await run(review=review)).proposals
    assert not (await run(review={"reviews": []})).proposals
    for text in ["使用 Redis 开发求职助手", "主导 FastAPI 项目", "性能提高 30%"]:
        draft = copy.deepcopy(DRAFT)
        draft["rewrites"][0]["bullets"][0]["text"] = text
        assert not (await run(draft=draft)).proposals, text
    draft = copy.deepcopy(DRAFT)
    draft["rewrites"][0]["bullets"][0]["quotes"] = ["使用 Redis 缓存商品数据"]
    assert not (await run(draft=draft)).proposals, "Cross-project citation must fail"
    # Valid checkpoints must avoid new model calls, including cached suggestions.
    with patch("app.generate.engine.client.complete_json", side_effect=AssertionError("cache miss")):
        cached = await engine.generate(DOC, JD, cache=saved)
    assert cached.accepted_count == 1 and cached.suggestions
    assert (await run(cache=saved, opinion="重新组织表达")).accepted_count == 1
    assert (await run(cache={"draft": {"rewrites": []}})).accepted_count == 1
    print("PASS project merge, isolation, citations, unsupported/low-value rejection, stale save, checkpoints")


if __name__ == "__main__":
    asyncio.run(main())
