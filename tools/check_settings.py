"""Settings API and UI checks using temporary secrets and a mocked model endpoint."""

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
from fastapi import FastAPI
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from app.llm import client as llm
from app.llm import registry, secrets
from app.routes.settings import router

app = FastAPI()
app.include_router(router)
with (
    tempfile.TemporaryDirectory() as temp,
    patch.object(secrets, "SECRETS_PATH", Path(temp) / "secrets.json"),
    patch.dict(
        os.environ,
        {
            "RA_LLM_BASE_URL": "https://old.example.test/v1",
            "RA_LLM_MODEL": "old-model",
            "RA_LLM_API_KEY": "TEST-ENV-KEY",
        },
    ),
):
    with TestClient(app) as api:
        assert registry.resolve("agent_tools")[1] == "old-model"
        html = api.get("/settings")
        assert (
            html.status_code == 200 and "TEST-ENV-KEY" not in html.text and html.headers["cache-control"] == "no-store"
        )
        secrets.set_secret("unrelated", "keep-this")
        values = {"base_url": "https://new.example.test/v1", "model": "new-model", "api_key": "TEST-SAVED-KEY"}
        for invalid in [
            "file:///tmp/config",
            "https://user:pass@example.test/v1",
            "https://example.test/v1?api_key=secret",
        ]:
            assert api.post("/settings/save", data={**values, "base_url": invalid}).status_code == 400
        assert api.post("/settings/save", data=values, headers={"Origin": "https://foreign.test"}).status_code == 403
        with patch.object(llm, "ping_provider", new=AsyncMock(return_value="可用")) as ping:
            result = api.post("/settings/test", data=values)
            assert result.json()["ok"]
            assert registry.resolve("agent_tools")[1] == "old-model"  # test doesn't save
            assert ping.call_args.args[0].api_key == "TEST-SAVED-KEY"
        assert api.post("/settings/save", data=values).json()["ok"]
        for task in ("agent_tools", "resume_parse", "rewrite"):
            provider, model = registry.resolve(task)
            assert model == "new-model" and provider.api_key == "TEST-SAVED-KEY"
        assert secrets.get_local_secret("unrelated") == "keep-this"
        assert "TEST-SAVED-KEY" not in api.get("/settings").text
        assert api.post("/settings/save", data={**values, "model": "updated-model", "api_key": ""}).json()["ok"]
        assert registry.resolve("agent_tools")[0].api_key == "TEST-SAVED-KEY"
        assert (
            api.post(
                "/settings/test", data={**values, "base_url": "https://another.test/v1", "api_key": ""}
            ).status_code
            == 400
        )
        with patch.object(llm, "ping_provider", new=AsyncMock(side_effect=Exception("TEST-SAVED-KEY"))):
            result = api.post("/settings/test", data={**values, "api_key": ""})
            assert not result.json()["ok"] and "TEST-SAVED-KEY" not in result.text
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            def route_handler(route):
                request = route.request
                path = request.url.split("http://testserver", 1)[1]
                if path.startswith("/static/"):
                    route.fulfill(path=str(BASE / "static" / path.split("/static/")[1].split("?")[0]))
                    return
                headers = {k: v for k, v in request.headers.items() if k.lower() not in ("host", "content-length")}
                result = api.request(request.method, path, content=request.post_data_buffer, headers=headers)
                route.fulfill(status=result.status_code, body=result.content, headers=dict(result.headers))

            page.route("http://testserver/**", route_handler)
            page.goto("http://testserver/settings")
            assert page.locator("[name=api_key]").input_value() == ""
            assert page.locator("a[aria-current=page]").inner_text() == "模型设置"
            page.locator("[name=model]").fill("browser-model")
            page.locator("[name=api_key]").fill("TEST-BROWSER-KEY")
            page.get_by_role("button", name="显示输入的 API Key").click()
            assert page.locator("[name=api_key]").get_attribute("type") == "text"
            page.get_by_role("button", name="保存配置").click()
            page.wait_for_function('document.getElementById("settingsMessage").textContent.includes("已保存")')
            assert (
                page.locator("[name=api_key]").input_value() == ""
                and page.locator("[name=api_key]").get_attribute("type") == "password"
            )
            assert registry.resolve("agent_tools")[1] == "browser-model"
            with patch.object(llm, "ping_provider", new=AsyncMock(return_value="可用")):
                page.get_by_role("button", name="测试连接").click()
                page.wait_for_function('document.getElementById("settingsMessage").textContent.includes("连接成功")')
            for theme in ("light", "dark"):
                page.evaluate('(dark)=>document.documentElement.classList.toggle("dark",dark)', theme == "dark")
                for width in (1440, 1024, 768, 390):
                    page.set_viewport_size({"width": width, "height": 900})
                    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+2")
                    sizes = page.locator("#modelSettings input").evaluate_all(
                        "(els)=>els.map(e=>e.getBoundingClientRect().height)"
                    )
                    assert all(h == 40 for h in sizes), sizes
            (BASE / "data/tmp").mkdir(parents=True, exist_ok=True)
            page.set_viewport_size({"width": 1280, "height": 900})
            page.evaluate('document.documentElement.classList.remove("dark")')
            page.wait_for_timeout(300)
            page.screenshot(path=str(BASE / "data/tmp/settings-check.png"), full_page=True)
            assert not errors, errors
            browser.close()
print(
    "PASS: settings save/test/validation, no key echo, environment fallback, immediate runtime precedence, key retention and replacement, test failure redaction, browser controls and responsive themes"
)
