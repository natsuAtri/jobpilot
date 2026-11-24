"""Project-level grounded editing: strategy, draft, factual/value review, atomic application.

Only evidence-backed useful edits are published. Checkpoints are bound to inputs and rules.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from ..llm import client
from ..models import Bullet, ResumeDoc
from . import prompt
from . import strategy as strategy_mod
from .facts import Fact, project_facts
from .guard import CheckResult, check

# 去掉标点、空白、大小写后的「实质内容」，用于判断改写是否真有变化。
_SUBSTANCE_STRIP = re.compile(r"[\s。；;，,、！!？?：:·•\-—…\.\"'\"'（）()【】\[\]「」『』<>《》/\\|]+")


def _substance(text: str) -> str:
    return _SUBSTANCE_STRIP.sub("", text or "").lower()


@dataclass
class Proposal:
    source_id: str
    label: str
    original: str
    rewritten: str
    checks: list[CheckResult] = field(default_factory=list)
    critique: str = ""
    blocked: bool = False
    priority: str = "normal"     # high | normal | low
    value: str = ""              # 评审给的收益判断 high | low

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.checks)

    @property
    def changed(self) -> bool:
        return _substance(self.rewritten) != _substance(self.original)

    def as_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "label": self.label,
            "original": self.original,
            "rewritten": self.rewritten,
            "checks": [{"name": c.name, "ok": c.ok, "detail": c.detail} for c in self.checks],
            "critique": self.critique,
            "blocked": self.blocked,
            "priority": self.priority,
        }


@dataclass
class GenerationResult:
    proposals: list[Proposal] = field(default_factory=list)
    rounds: int = 0
    strategy: dict = field(default_factory=dict)
    missed: list[dict] = field(default_factory=list)
    suggestions: list[dict] = field(default_factory=list)

    @property
    def accepted_count(self) -> int:
        return sum(1 for p in self.proposals if p.ok and p.changed)


def _facts_to_proposals(facts: list[Fact]) -> list[Proposal]:
    return [
        Proposal(source_id=f.source_id, label=f.label, original=f.text, rewritten=f.text)
        for f in facts
    ]


def _apply_rewrites(proposals: list[Proposal], rewrites: list[dict],
                    *, only_if_valid: bool = False, jd_text: str = "") -> None:
    by_id = {p.source_id: p for p in proposals}
    for r in rewrites:
        if not isinstance(r, dict):
            continue
        source_id = r.get("source_id") or ""
        if not isinstance(source_id, str):
            continue
        proposal = by_id.get(source_id)
        project = source_id.endswith(":all")
        references: list[str] = []
        if project:
            if proposal is None:
                continue
            bullets = r.get("bullets")
            reason, requirement = r.get("reason"), r.get("requirement", "")
            if (not isinstance(bullets, list) or not 1 <= len(bullets) <= 8
                    or not isinstance(reason, str) or not reason.strip()
                    or not isinstance(requirement, str) or (requirement and requirement not in jd_text)):
                continue
            lines = []
            for bullet in bullets:
                if not isinstance(bullet, dict):
                    break
                line, quotes = bullet.get("text"), bullet.get("quotes")
                if (not isinstance(line, str) or not line.strip() or len(line) > 500 or "\n" in line
                        or not isinstance(quotes, list) or not 1 <= len(quotes) <= 8
                        or any(not isinstance(q, str) or not q.strip() or q not in proposal.original for q in quotes)):
                    break
                lines.append(line.strip())
                references.append(f"{line.strip()} ← " + " / ".join(quotes))
            if len(lines) != len(bullets):
                continue
            text = "\n".join(lines)
            proposal.critique = reason.strip() + (f"；对应岗位要求：{requirement}" if requirement else "")
        else:
            text = (r.get("text") or "").strip()
        if proposal is None or not text:
            continue
        # 只改标点/空白/大小写的「假改写」直接回退原文
        if _substance(text) == _substance(proposal.original):
            proposal.rewritten = proposal.original
            proposal.checks = []
            proposal.blocked = False
            continue
        new_checks = check(proposal.original, text, project=project)
        if project:
            new_checks.append(CheckResult("原文引用", True, "\n".join(references)))
        new_blocked = not all(c.ok for c in new_checks)
        # 修订轮：不能把已经合格的改写覆盖成违规的
        if only_if_valid and new_blocked and proposal.changed and not proposal.blocked:
            continue
        proposal.rewritten = text
        proposal.checks = new_checks
        proposal.blocked = new_blocked


def _apply_critiques(proposals: list[Proposal], reviews: list[dict]) -> None:
    by_id = {p.source_id: p for p in proposals}
    for p in proposals:
        if p.changed:
            p.checks.append(CheckResult("事实与收益审核", False, "尚未获得有效评审"))
    for r in reviews:
        if not isinstance(r, dict) or not isinstance(r.get("source_id"), str):
            continue
        proposal = by_id.get(r.get("source_id") or "")
        if proposal is None:
            continue
        verdict = (r.get("verdict") or "").strip()
        proposal.value = (r.get("value") or "").strip()
        reason = (r.get("reason") or "").strip()
        if verdict != "ok" or r.get("supported") is not True or proposal.value != "high":
            proposal.priority = "low"
            proposal.rewritten = proposal.original
            proposal.blocked = True
            continue
        proposal.checks = [c for c in proposal.checks if c.name != "事实与收益审核"]
        proposal.checks.append(CheckResult("事实与收益审核", True, reason))
        proposal.blocked = not proposal.ok
        if not proposal.critique:
            proposal.critique = reason
        if proposal.value == "high":
            proposal.priority = "high"


async def generate(
    doc: ResumeDoc,
    jd_text: str,
    *,
    max_rounds: int = 1,
    task_draft: str = "resume_draft",
    task_critique: str = "resume_critique",
    opinion: str = "",
    trace=None,
    evidence: list[dict] | None = None,
    gaps: list[dict] | None = None,
    cache: dict | None = None,
    on_step=None,
) -> GenerationResult:
    fingerprint = hashlib.sha256(json.dumps({"rules": "project-grounded-v1", "doc": doc.model_dump(mode="json"),
        "jd": jd_text, "opinion": opinion, "evidence": evidence, "gaps": gaps,
        "draft": task_draft, "critique": task_critique}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    cache = {k: v["data"] for k, v in (cache or {}).items()
             if isinstance(v, dict) and v.get("fingerprint") == fingerprint and "data" in v}

    def t(stage: str, message: str, detail: list | None = None) -> None:
        if trace is not None:
            trace(stage, message, detail)

    def save(step: str, payload) -> None:
        """落一份检查点，失败重跑时可以直接复用。"""
        cache[step] = payload
        if on_step is not None:
            try:
                on_step(step, {"fingerprint": fingerprint, "data": payload})
            except Exception:  # noqa: BLE001 - 存检查点失败不影响生成
                pass

    facts = project_facts(doc)
    t("facts", f"抽取事实白名单 {len(facts)} 条", [f.text for f in facts[:8]])
    if not facts:
        t("finish", "简历里没有可改写的事实，跳过")
        return GenerationResult(proposals=[], rounds=0)

    proposals = _facts_to_proposals(facts)

    # ---- 策略层：先决定改哪些
    from ..rag.chunk import requirement_text

    req_text = requirement_text(jd_text)
    plan = cache.get("strategy")
    if plan is None:
        t("strategy", "策略层正在分析 JD 与简历，决定改哪些…")
        plan = await strategy_mod.plan(req_text, facts, gaps=gaps, evidence=evidence)
        save("strategy", plan)
    else:
        t("strategy", "沿用上次已完成的策略（检查点）")
    focus_ids = [item["source_id"] for item in plan.get("focus") or []]
    if focus_ids:
        t(
            "strategy",
            f"策略：聚焦 {len(focus_ids)} 条"
            + (f"（JD 最看重：{'、'.join(plan.get('key_requirements') or [])[:40]}）"
               if plan.get("key_requirements") else ""),
            [{"title": item["source_id"], "company": item.get("why", "")}
             for item in plan["focus"]],
        )
        draft_facts = [f for f in facts if f.source_id in focus_ids]
        for p in proposals:
            if p.source_id in focus_ids:
                p.priority = "high"
    else:
        t("strategy", "策略没有给出聚焦条目，回退到逐条判断")
        draft_facts = facts

    # ---- 起草
    draft_data = cache.get("draft")
    if draft_data is None:
        t("draft", f"起草 agent 正在改写 {len(draft_facts)} 条…（调用强模型）")
        draft_data = await client.complete_json(
            task_draft,
            prompt.draft_messages(draft_facts, jd_text, opinion=opinion,
                                  strategy=plan, evidence=evidence),
        )
        save("draft", draft_data)
    else:
        t("draft", "沿用上次已完成的起草结果（检查点）")
    _apply_rewrites(proposals, draft_data.get("rewrites") or [], jd_text=jd_text)
    t("draft", f"起草完成：{sum(1 for p in proposals if p.changed)} 组候选修改，待审核",
      [{"original": p.original, "rewritten": p.rewritten, "blocked": p.blocked}
       for p in proposals if p.changed][:10])

    # ---- 评审（总是执行）
    missed: list[dict] = []
    changed = [p for p in proposals if p.changed]
    if changed:
        review_data = cache.get("critique")
        if review_data is None:
            t("critique", "评审 agent 正在判断每条改动的收益…")
            review_data = await client.complete_json(
                task_critique,
                prompt.critique_messages(facts, jd_text, _rewrite_payload(changed), strategy=plan),
            )
            save("critique", review_data)
        else:
            t("critique", "沿用上次已完成的评审结果（检查点）")
        reviews = review_data.get("reviews") or []
        missed = review_data.get("missed") or []
        _apply_critiques(proposals, reviews)
        t("critique", f"评审完成：{len(reviews)} 条意见" + (f"、{len(missed)} 条漏改" if missed else ""),
          [{"source_id": r.get("source_id"), "verdict": r.get("verdict"),
            "reason": r.get("reason", "")} for r in reviews if r.get("verdict") in ("edit", "noop")][:10])

    else:
        t("critique", "没有改动，跳过评审")

    # ---- 补写建议：说明「该补什么」，这是改写之外更有价值的产出
    suggestions: list[dict] = []
    try:
        from . import suggest as suggest_mod

        cached = cache.get("suggest")
        if cached is None:
            t("suggest", "正在生成「该补什么」的建议…")
            suggestions = await suggest_mod.suggest(
                doc, req_text, missing=plan.get("missing") or [], missed=missed
            )
            save("suggest", suggestions)
        else:
            suggestions = cached
            t("suggest", "沿用上次已完成的补写建议（检查点）")
        if suggestions:
            t("suggest", f"补写建议 {len(suggestions)} 条",
              [c["title"] for c in suggestions])
    except Exception:  # noqa: BLE001 - 建议是增强项
        suggestions = []

    blocked = [p for p in proposals if p.blocked]
    passed = [p for p in proposals if p.ok and p.changed]
    t("guard", f"三守恒校验：{len(passed)} 条通过，{len(blocked)} 条被拦截",
      [{"text": p.original, "reason": "、".join(c.name for c in p.checks if not c.ok)}
       for p in blocked][:10])
    t("finish", f"生成完成：{len(passed)} 组修改通过事实与收益审核" if passed else "未发现通过事实与收益审核的有效修改，保留原文")
    return GenerationResult(proposals=passed, rounds=1,
                            strategy=plan, missed=missed, suggestions=suggestions)


def _rewrite_payload(proposals: list[Proposal]) -> list[dict]:
    return [{"source_id": p.source_id, "text": p.rewritten} for p in proposals]


def locate_bullet(doc: ResumeDoc, source_id: str):
    """按 source_id（section_type:item:bullet）定位一条 bullet。"""
    parts = source_id.split(":")
    if len(parts) != 3:
        return None
    section_type, raw_item, raw_bullet = parts
    try:
        item_index, bullet_index = int(raw_item), int(raw_bullet)
    except ValueError:
        return None
    section = doc.section(section_type)  # type: ignore[arg-type]
    if section is None or not 0 <= item_index < len(section.items):
        return None
    item = section.items[item_index]
    if not 0 <= bullet_index < len(item.bullets):
        return None
    return item.bullets[bullet_index]


def _apply_edit(doc: ResumeDoc, source_id: str, original: str, final: str) -> bool:
    if source_id.endswith(":all"):
        section_type, raw_index, _ = source_id.split(":")
        section = doc.section(section_type)  # type: ignore[arg-type]
        index = int(raw_index)
        if section is None or not 0 <= index < len(section.items):
            raise ValueError("原项目已变化，请重新生成定制建议")
        item = section.items[index]
        current = "\n".join(b.text.strip() for b in item.bullets if b.text.strip())
        if current != original:
            raise ValueError("简历在生成后已修改，请重新生成定制建议")
        if current == final:
            return False
        item.bullets = [Bullet(text=line.strip(), order_index=i, source="generate")
                        for i, line in enumerate(final.splitlines()) if line.strip()]
        return True
    bullet = locate_bullet(doc, source_id)
    if bullet is None:
        raise ValueError("原条目已变化，请重新生成定制建议")
    if bullet.text.strip() != original.strip():
        raise ValueError("简历在生成后已修改，请重新生成定制建议")
    if bullet.text.strip() == final.strip():
        return False
    bullet.text = final
    return True


def apply_to_doc(doc: ResumeDoc, proposals: list[Proposal]) -> int:
    return sum(_apply_edit(doc, p.source_id, p.original, p.rewritten)
               for p in proposals if p.ok and p.changed and not p.blocked)


def apply_items_to_doc(doc: ResumeDoc, items: list[dict]) -> int:
    """Apply accepted project edits atomically; rejected projects remain untouched."""
    changed = 0
    for item in items:
        if item.get("manual"):
            final = item["manual"]
        elif item.get("accepted") == 1 and not item.get("blocked"):
            final = item["rewritten"]
        else:
            continue
        changed += _apply_edit(doc, item.get("source_id") or "", item["original"], final)
    return changed
