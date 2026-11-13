"""Field semantics / form / database / browser / PDF regressions, isolated from user data."""

import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
from playwright.sync_api import sync_playwright

from app import db
from app.dialogue.patch import Patch, apply_patches
from app.fields import field_issues, normalize_doc
from app.forms import apply_form
from app.match.education import candidate_level
from app.models import Bullet, Item, ResumeDoc, Section
from app.parse.refine import SYSTEM, _to_doc
from app.render.context import expected_fragments
from app.render.html import render_html
from app.render.verify import verify_pdf
from app.repo import personal, resumes
from app.templating import templates

legacy_role = ResumeDoc(
    sections=[Section(type="project", items=[Item(org="示例项目", meta={"角色": "主要负责人", "技术栈": "Python"})])]
)
role_html = render_html(legacy_role)
assert "<em>主要负责人</em>" in role_html and '<div class="k">角色</div>' not in role_html
assert legacy_role.sections[0].items[0].role is None  # rendering must not mutate the source
normalize_doc(legacy_role)
assert legacy_role.sections[0].items[0].role == "主要负责人"
assert legacy_role.sections[0].items[0].meta == {"技术栈": "Python"}
conflict = Item(org="示例项目", role="开发成员", meta={"角色": "项目负责人"})
normalize_doc(ResumeDoc(sections=[Section(type="project", items=[conflict])]))
assert conflict.role == "开发成员" and conflict.meta["角色"] == "项目负责人"
assert field_issues("project", conflict)

original = ResumeDoc(
    name="测试",
    location="上海",
    sections=[
        Section(
            type="education",
            items=[Item(org="西北工业大学", role="本科", start="2020", end="2024.06", meta={"专业": "软件工程"})],
        ),
        Section(
            type="award",
            order_index=1,
            items=[
                Item(
                    org="西北工业大学",
                    role="一等奖",
                    start="2023",
                    meta={"竞赛": "程序设计实验技能竞赛", "项目": "独立项目原文"},
                    bullets=[Bullet(text="完成算法设计")],
                )
            ],
        ),
        Section(type="cert", order_index=2, items=[Item(org="大学英语六级", meta={"成绩": "600"})]),
    ],
)
doc = normalize_doc(original.model_copy(deep=True))
assert doc.sections[0].items[0].meta == {"专业": "软件工程"}  # no invented degree/status
assert doc.sections[1].items[0].meta == {"奖项名称": "程序设计实验技能竞赛", "项目": "独立项目原文"}
assert normalize_doc(doc.model_copy(deep=True)) == doc
assert field_issues("award", Item(org="西北工业大学", role="一等奖"))
parsed = _to_doc(
    {
        "sections": [
            {
                "type": s.type,
                "items": [
                    i.model_dump(exclude={"bullets"}) | {"bullets": [b.text for b in i.bullets]} for i in s.items
                ],
            }
            for s in original.sections
        ]
    },
    original,
)
assert parsed.sections[0].items[0].org == "西北工业大学"
assert parsed.sections[1].items[0].meta["奖项名称"] == "程序设计实验技能竞赛"
assert "学历与学位分别记录" in SYSTEM
patchdoc = ResumeDoc()
applied, rejected = apply_patches(
    patchdoc,
    [
        Patch(op="add_item", section="education", org="测试大学", role="学士", meta={"专业": "计算机"}, start="2020"),
        Patch(op="add_item", section="award", org="学校", role="校级", meta={"竞赛": "竞赛名称"}),
    ],
)
assert not rejected and len(applied) == 2
assert patchdoc.sections[0].items[0].role is None and patchdoc.sections[0].items[0].meta["学位"] == "学士"
assert patchdoc.sections[1].items[0].meta["荣誉级别"] == "校级"
assert patchdoc.sections[0].items[0].start == "2020"
assert candidate_level(patchdoc)[0] == 3
assert candidate_level(ResumeDoc(sections=[Section(type="education", items=[Item(org="某大学博士学院")])]))[0] is None
with tempfile.TemporaryDirectory() as temp, patch.object(db, "DB_PATH", Path(temp) / "test.db"):
    db.migrate()
    rid = resumes.create_resume(doc)
    loaded = resumes.load_doc(rid)
    assert loaded.sections[1].items[0].meta == doc.sections[1].items[0].meta
    personal.save_fields({"name": "已有姓名", "edu_status": "在读", "edu_academic_degree": "", "city": "境外原文"})
    personal.build_from_resume(doc)
    assert personal.get("name") == "已有姓名" and personal.get("city") == "境外原文"
    assert personal.get("edu_academic_degree") is None
    filled = ResumeDoc(name="当前简历", location="杭州")
    personal.apply_to_doc(filled)
    assert (
        filled.name == "当前简历"
        and filled.location == "杭州"
        and filled.sections[0].items[0].meta["就读状态"] == "在读"
    )
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def setup(template, **context):
            html = templates.get_template(template).render(**context)
            page.unroute_all()
            page.route("http://fields.test/", lambda r: r.fulfill(body=html, content_type="text/html"))
            page.route(
                "**/static/**",
                lambda r: r.fulfill(path=str(BASE / "static" / r.request.url.split("/static/")[1].split("?")[0])),
            )
            page.route(
                "**/resumes/*/preview*",
                lambda r: r.fulfill(
                    body=render_html(doc, theme="graphite" if "theme=graphite" in r.request.url else "ink"),
                    content_type="text/html",
                ),
            )
            page.goto("http://fields.test/")
            assert "<script" not in page.title()
            page.wait_for_selector("[data-fields-ready]", state="attached")

        setup(
            "resume_edit.html",
            doc=doc,
            resume={"id": rid, "title": "测试", "kind": "imported"},
            section_types=["education", "award", "cert"],
            page_count=0,
        )
        page.get_by_role("button", name="查看已保存版本 / 原稿", exact=True).click()
        page.locator('.ptab[data-theme="graphite"]').click()
        page.wait_for_function(
            'document.getElementById("livePane").contentDocument?.documentElement?.textContent.includes("--accent:#24282E")'
        )
        assert page.locator("#livePane").get_attribute("src").endswith("theme=graphite")
        page.locator('.ptab[data-pane="orig"]').click()
        assert page.locator("#livePane").is_hidden()
        page.locator('.ptab[data-theme="ink"]').click()
        page.wait_for_function(
            'document.getElementById("livePane").contentDocument?.documentElement?.textContent.includes("--accent:#1F3A5F")'
        )
        for width in (1280, 390):
            page.set_viewport_size({"width": width, "height": 900})
            panel = page.locator("#previewPanel").bounding_box()
            close = page.locator(".preview-close").bounding_box()
            assert abs(close["x"] + close["width"] - (panel["x"] + panel["width"]) + 15) < 2
            assert abs(close["y"] - panel["y"] - 15) < 2
        page.get_by_role("button", name="关闭预览", exact=True).click()
        assert page.locator("#previewPanel").is_hidden()
        page.set_viewport_size({"width": 1280, "height": 900})
        data = page.locator("#docForm").evaluate("(f)=>Object.fromEntries(new FormData(f))")
        restored = apply_form(doc.model_copy(deep=True), data)
        assert restored.sections == doc.sections, (restored, doc)
        # Region selection preserves initial shorthand on untouched submit; province change resets city.
        region = page.locator('[name="p:location"] + .field-control')
        assert page.locator('[name="p:location"]').input_value() == "上海"
        region.locator("select").nth(0).select_option("浙江省")
        region.locator("select").nth(1).select_option("杭州市")
        assert page.locator('[name="p:location"]').input_value() == "浙江省 杭州市"
        region.locator("select").nth(0).select_option("江苏省")
        assert page.locator('[name="p:location"]').input_value() == "江苏省"
        region.locator("select").nth(0).select_option("__other")
        region.locator("input").fill("新加坡")
        assert page.locator('[name="p:location"]').input_value() == "新加坡"
        # Open education, retain year-only date, choose degree separately.
        page.locator(".item summary").first.click()
        assert page.locator('[name="i:0:0:start"] + .field-control select').input_value() == "year"
        page.locator('[name="i:0:0:end"] + .field-control select').select_option("present")
        assert page.locator('[name="i:0:0:end"]').input_value() == "至今"
        degree = page.locator(".meta-row").filter(has=page.locator(".meta-label", has_text="学位"))
        degree.locator("select").select_option("学士")
        assert page.locator('[name="i:0:0:role"]').input_value() == "本科"
        (BASE / "data/tmp").mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(BASE / "data/tmp/field-editor-check.png"), full_page=True)
        page.evaluate("addItem(0)")
        page.wait_for_function('document.querySelectorAll("[name=\\"i:0:1:role\\"] + .field-control").length===1')
        # Persist browser-posted edits and retain metadata/bullet provenance.
        data = page.locator("#docForm").evaluate("(f)=>Object.fromEntries(new FormData(f))")
        edited = apply_form(doc.model_copy(deep=True), data)
        resumes.replace_doc(rid, edited)
        loaded = resumes.load_doc(rid)
        assert loaded.sections[0].items[0].meta["学位"] == "学士"
        assert loaded.sections[1].items[0].meta["项目"] == "独立项目原文"
        setup("personal.html", rows=personal.catalog_rows(), photo_uri=None)
        assert page.locator('[name="edu_status"] + .field-control select').input_value() == "在读"
        page.locator('[name="edu_status"] + .field-control select').select_option("毕业")
        page.locator('[name="edu_academic_degree"] + .field-control select').select_option("学士")
        page.locator('[name="birthday"] + .field-control select').select_option("date")
        page.locator('[name="birthday"] + .field-control input').fill("2002-06-15")
        page.locator('[name="skills"]').fill("Python、SQL")
        page.locator(".field-tags button").filter(has_text="SQL").click()
        values = page.locator("#profileForm").evaluate("(f)=>Object.fromEntries(new FormData(f))")
        personal.save_fields(values)
        assert personal.get("birthday") == "2002-06-15" and personal.get("skills") == "Python"
        assert personal.get("edu_academic_degree") == "学士" and personal.get("edu_status") == "毕业"
        assert not errors, errors
        # Export and read back the actual PDF, including structured awards with existing bullets.
        page.unroute_all()
        page.set_content(render_html(edited))
        page.pdf(path=str(Path(temp) / "out.pdf"), format="A4", print_background=True)
        result = verify_pdf(Path(temp) / "out.pdf", expected_fragments(edited))
        assert result.ok, result.as_dict()
        browser.close()
print(
    "PASS: legacy preservation, parsing schema, Agent patches, isolated database, browser form roundtrip, dynamic items, regions, dates, education, personal data and PDF readback"
)
