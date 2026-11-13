"""Capture README demos from real templates with fictional data, without a database or API calls."""

import sys
from pathlib import Path
from urllib.parse import urlsplit

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.sync_api import sync_playwright

from app.models import Bullet, Item, ResumeDoc, Section

env = Environment(loader=FileSystemLoader(BASE / "templates"), autoescape=select_autoescape())
env.globals["asset_version"] = lambda: "readme-demo"
resume = dict(id=1, title="林晓 · AI 开发实习", kind="imported", parse_status="verified")
doc = ResumeDoc(
    name="林晓",
    phone="13800000000",
    email="demo@example.com",
    location="上海",
    sections=[
        Section(
            type="project",
            items=[
                Item(
                    org="校园知识库问答助手",
                    role="项目负责人",
                    start="2025.03",
                    end="2025.06",
                    meta={"技术栈": "Python、FastAPI、向量检索"},
                    bullets=[
                        Bullet(text="整理校园公开文档，构建支持来源引用的知识库问答流程。"),
                        Bullet(text="负责文档切分、检索接口与对话页面，实现多轮问答和结果反馈。"),
                    ],
                )
            ],
        ),
        Section(
            type="education",
            order_index=1,
            items=[
                Item(
                    org="示例大学",
                    role="本科",
                    start="2023.09",
                    end="2027.06",
                    meta={"专业": "软件工程", "就读状态": "在读"},
                )
            ],
        ),
    ],
)
candidates = [
    dict(
        index=i,
        cid=f"demo-{i}",
        title=title,
        company=company,
        location="上海",
        salary=salary,
        score=score,
        experience="无需经验",
        url="",
        jd="演示岗位，用于展示界面。",
    )
    for i, (title, company, salary, score) in enumerate(
        [
            ("AI 应用开发实习生", "示例科技 A", "200–250 元 / 天", 86),
            ("Python 后端开发实习生", "示例科技 B", "180–220 元 / 天", 81),
            ("智能产品研发实习生", "示例科技 C", "200–300 元 / 天", 78),
        ],
        1,
    )
]
messages = [
    dict(role="user", content="帮我找上海适合我的 AI 开发实习岗位。", payload={}),
    dict(
        role="agent",
        content="找到 3 个上海的实习岗位，按匹配分排列：\n\n1. **AI 应用开发实习生 · 示例科技 A**\n   200–250 元 / 天 · 匹配 86 分\n2. **Python 后端开发实习生 · 示例科技 B**\n   180–220 元 / 天 · 匹配 81 分\n3. **智能产品研发实习生 · 示例科技 C**\n   200–300 元 / 天 · 匹配 78 分\n\n点击右侧卡片可以查看岗位详情。",
        payload={},
    ),
    dict(role="user", content="第二个岗位主要做什么？", payload={}),
    dict(
        role="agent",
        content="主要参与 Python 接口开发、数据库维护和接口测试，要求掌握 Python、SQL，以及一种后端框架。",
        payload={},
    ),
]
fixtures = [
    (
        "demo-chat.png",
        "chat.html",
        dict(
            active="chat",
            has_resume=True,
            resume_id=1,
            current_resume=resume,
            resumes=[resume],
            messages=messages,
            candidates=candidates,
        ),
        900,
    ),
    (
        "demo-resume.png",
        "resume_edit.html",
        dict(active="resume", resume=resume, doc=doc, section_types=["project", "education"], page_count=0),
        1100,
    ),
    (
        "demo-settings.png",
        "settings.html",
        dict(
            active="settings",
            base_url="https://api.example.com/v1",
            model="demo-chat",
            has_key=False,
            source="页面配置",
        ),
        800,
    ),
]
output = BASE / "docs/images"
output.mkdir(parents=True, exist_ok=True)
with sync_playwright() as pw:
    browser = pw.chromium.launch(channel="chrome", headless=True)
    for filename, template, context, height in fixtures:
        html = env.get_template(template).render(**context)
        page = browser.new_page(viewport={"width": 1360, "height": height}, device_scale_factor=1)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def handle(route):
            path = urlsplit(route.request.url).path
            if path.startswith("/static/"):
                file = (BASE / path.lstrip("/")).resolve()
                if file.is_relative_to(BASE / "static") and file.is_file():
                    route.fulfill(path=str(file))
                    return
            if path == "/demo":
                route.fulfill(body=html, content_type="text/html")
                return
            route.fulfill(status=200, body="", content_type="text/html")

        page.route("**/*", handle)
        page.goto("http://demo.test/demo")
        if template == "resume_edit.html":
            page.wait_for_selector("[data-fields-ready]", state="attached")
            page.locator(".item summary").first.click()
        if template == "chat.html":
            page.wait_for_selector(".opportunity-card")
            page.locator("#messages").evaluate("(el)=>el.scrollTop=0")
        page.evaluate("document.fonts.ready")
        page.wait_for_timeout(300)
        assert not errors, errors
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+2")
        page.screenshot(path=str(output / filename), full_page=template == "resume_edit.html")
        page.close()
    browser.close()
print("Saved 3 fictional-data screenshots to docs/images; no database or remote service used.")
