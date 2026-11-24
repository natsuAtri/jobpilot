import json
import os
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
os.chdir(BASE)
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
from jinja2 import Environment, FileSystemLoader
from playwright.sync_api import sync_playwright

from app.models import Bullet, Item, ResumeDoc, Section
from app.repo.personal import FIELD_CATALOG

e = Environment(loader=FileSystemLoader("templates"))
e.globals["asset_version"] = lambda: "test"
r = dict(
    id=1,
    title="Python engineer resume",
    kind="imported",
    parse_status="verified",
    section_count=2,
    created_at="2026-11-13",
)
doc = ResumeDoc(
    name="Test",
    sections=[
        Section(type="project", items=[Item(org="Project A", bullets=[Bullet(text="Built a service")])]),
        Section(type="award", items=[Item(org="西北工业大学", role="一等奖", meta={"竞赛": "程序设计实验技能竞赛"})]),
    ],
)
job = dict(id=1, title="Python Engineer", company="Example", description_raw="Requirements " * 150)
fixtures = {
    "chat.html": dict(
        active="chat", has_resume=True, resume_id=1, current_resume=r, resumes=[r], messages=[], candidates=[]
    ),
    "resumes_list.html": dict(active="resume", items=[r], current_resume_id=1),
    "resume_edit.html": dict(active="resume", resume=r, doc=doc, section_types=["project", "award"], page_count=0),
    "settings.html": dict(
        active="settings", base_url="https://example.test/v1", model="test-model", has_key=True, source="页面配置"
    ),
    "personal.html": dict(
        active="personal",
        rows=[dict(key=key, label=label, value="Test", filled=True) for key, label, _ in FIELD_CATALOG],
        photo_uri=None,
    ),
    "dialogue.html": dict(active="resume", resume=r, has_model=True, turns=[], doubts={"doubts": []}),
    "generate_review.html": dict(job=job, resumes=[r], resume_id=1, items=[], suggestions=[], run=None),
    "job_detail.html": dict(job=job, resumes=[r], resume_id=1, match=None),
    "apply.html": dict(job=job, resumes=[r], resume=r, resume_id=1, missing=[], application=None),
}
fail = []
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", headless=True)
    for name, ctx in fixtures.items():
        try:
            h = e.get_template(name).render(**ctx)
        except Exception as ex:
            fail.append([name, "render", str(ex)])
            continue
        h = h.replace(
            '<script src="/static/chat-format.js?v=test"></script>',
            "<script>" + Path("static/chat-format.js").read_text(encoding="utf-8") + "</script>",
        )
        h = re.sub(r"<link[^>]+stylesheet[^>]+>", "", h)
        h = h.replace(
            "</head>",
            "<style>"
            + Path("static/app.css").read_text(encoding="utf-8-sig")
            + Path("static/workspace.css").read_text(encoding="utf-8-sig")
            + "</style></head>",
        )
        page = b.new_page()
        page.route(
            "**/static/*.json",
            lambda route: route.fulfill(path=str(BASE / "static" / route.request.url.split("/")[-1])),
        )
        errs = []
        page.on("pageerror", lambda err: errs.append(str(err)))
        page.route("http://fields.test/", lambda route: route.fulfill(body=h, content_type="text/html"))
        page.route("**/static/settings.js*", lambda route: route.fulfill(path=str(BASE / "static/settings.js")))
        page.route(
            "**/static/field-controls.js*", lambda route: route.fulfill(path=str(BASE / "static/field-controls.js"))
        )
        page.goto("http://fields.test/")
        if name in ("personal.html", "resume_edit.html"):
            page.wait_for_selector("[data-fields-ready]", state="attached")
        if name == "resume_edit.html":
            award = page.locator(".item summary").last.inner_text()
            if "程序设计实验技能竞赛" not in award or "一等奖" not in award:
                fail.append([name, "award summary", award])
        for theme in ["light", "dark"]:
            page.evaluate('(dark)=>document.documentElement.classList.toggle("dark",dark)', theme == "dark")
            if name == "personal.html":
                page.wait_for_timeout(200)
                colors = page.locator(
                    ".profile-fields input:not([hidden]), .profile-fields textarea, .profile-fields select"
                ).evaluate_all(
                    "(els)=>els.map(e=>({name:e.name,bg:getComputedStyle(e).backgroundColor,color:getComputedStyle(e).color}))"
                )
                if len({(c["bg"], c["color"]) for c in colors}) != 1:
                    fail.append([name, theme, "inconsistent field colors", colors])
            for w in [1440, 1024, 768, 390]:
                page.set_viewport_size({"width": w, "height": 900})
                overflow = page.evaluate(
                    '[...document.querySelectorAll("body *")].filter(e=>e.getBoundingClientRect().width>0&&e.getBoundingClientRect().right>innerWidth+2).map(e=>[e.tagName,e.className])'
                )
                if page.evaluate("document.documentElement.scrollWidth>innerWidth+2"):
                    fail.append([name, theme, w, overflow[:8]])
                if name in ("resume_edit.html", "personal.html"):
                    selector = (
                        ".resume-profile-fields > label"
                        if name == "resume_edit.html"
                        else "#contact .field-grid > label"
                    )
                    fields = [el.bounding_box() for el in page.locator(selector).all()]
                    if len(fields) != 4:
                        fail.append([name, "expected four profile fields"])
                    elif w > 600:
                        if (
                            abs(fields[0]["y"] - fields[1]["y"]) > 1
                            or abs(fields[2]["y"] - fields[3]["y"]) > 1
                            or fields[2]["y"] <= fields[0]["y"]
                            or abs(fields[0]["width"] - fields[1]["width"]) > 1
                        ):
                            fail.append([name, w, "not a balanced 2x2 grid", fields])
                    elif any(abs(f["x"] - fields[0]["x"]) > 1 for f in fields):
                        fail.append([name, w, "not single column"])
                    # Measure actual controls, including expanded cards, rather than just grid wrappers.
                    panels = page.locator(".item details").all() if name == "resume_edit.html" else [None]
                    for panel in panels:
                        if panel:
                            panel.evaluate("(el)=>el.open=true")
                            page.wait_for_timeout(30)
                        misaligned = page.evaluate("""()=>{
       const issues=[];
       for(const grid of document.querySelectorAll('.field-grid,.row-item,.item-meta-grid')){
        const fields=[...grid.children].filter(el=>el.matches('label,.meta-row')).map(el=>{
         const c=[...el.querySelectorAll('input,select,textarea')].find(c=>c.getBoundingClientRect().height>0);
         return c?{field:el.getBoundingClientRect(),control:c.getBoundingClientRect(),name:c.name,tag:c.tagName}:null;
        }).filter(Boolean);
        for(const f of fields)if(f.tag!=='TEXTAREA'&&Math.abs(f.control.height-40)>1)issues.push(['height',f.name,f.control.height]);
        for(let i=1;i<fields.length;i++){
         const a=fields[i-1],b=fields[i];
         if(Math.abs(a.field.top-b.field.top)<1&&Math.abs(a.control.top-b.control.top)>1)issues.push(['top',a.name,b.name,a.control.top,b.control.top]);
        }
       }
       return issues;
      }""")
                        if misaligned:
                            fail.append([name, theme, w, "field alignment", misaligned])
                for link in page.locator(".app-rail nav a").all():
                    i = link.locator("svg").bounding_box()
                    t = link.locator(".nav-text").bounding_box()
                    if abs(i["y"] + i["height"] / 2 - t["y"] - t["height"] / 2) > 1:
                        fail.append([name, "alignment", w])
                if name == "chat.html":
                    toggle = page.locator('#toggleWorkspace')
                    toggle.click()
                    if page.locator('#candidate-block').is_visible() or toggle.get_attribute('aria-label') != '展开岗位面板':
                        fail.append([name, theme, w, "collapse control"])
                    toggle.click()
                    if not page.locator('#candidate-block').is_visible() or not toggle.locator('svg').count():
                        fail.append([name, theme, w, "expand control"])
                    pairs = [(".brand-mark", ".brand-name", "y")]
                    if w > 850:
                        pairs += [(".brand-row", ".brand-caption", "x"),
                                  (".rail-bottom", "#themeToggle", "x")]
                    pairs += [("#resultCount", "#candidate-block .pilot-panel-head strong", "y")]
                    for left, right, axis in pairs:
                        a, c = page.locator(left).bounding_box(), page.locator(right).bounding_box()
                        size = "width" if axis == "x" else "height"
                        if abs(a[axis] + a[size] / 2 - c[axis] - c[size] / 2) > 1:
                            fail.append([name, theme, w, "shell alignment", left, right])
                    if page.locator('.workspace-top').count():
                        fail.append([name, "obsolete top bar"])
                    if w == 1440 and theme == "light":
                        (BASE / '.tmp').mkdir(exist_ok=True)
                        page.screenshot(path=str(BASE / '.tmp' / 'shell-alignment.png'))
        if errs:
            fail.append([name, "js", errs])
        page.close()
    b.close()
print(json.dumps(fail, ensure_ascii=False))
assert not fail
print("PASS: 9 pages x 4 widths x 2 themes; icon alignment, overflow, script execution")
