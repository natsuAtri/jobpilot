"""Regression checks with isolated storage; no real resumes or model requests."""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.append(str(BASE / ".venvlib"))
temp = tempfile.TemporaryDirectory(prefix="jp-photos-")
os.environ["RA_DATA_DIR"] = temp.name

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agent import conversation, search_history
from app.db import get_conn, migrate
from app.models import ResumeDoc
from app.repo import personal, resume_photos, resumes
from app.routes import chat
from app.routes import resumes as routes

migrate()
app = FastAPI()
app.include_router(routes.router)
app.include_router(chat.router)
try:
    with TestClient(app) as api, patch.object(routes, "extract_pages", return_value=[SimpleNamespace(lines=[1])]), patch.object(
        routes, "extract_rules", return_value=ResumeDoc(name="Test")
    ), patch("app.llm.registry.configured", return_value=False):
        ids = []
        for i, photo in enumerate([(b"photo-one", "png"), (b"photo-two", "jpg"), None]):
            with patch.object(routes, "extract_photo", return_value=photo):
                response = api.post("/resumes/import", files={"file": (f"{i}.pdf", f"file-{i}".encode(), "application/pdf")}, follow_redirects=False)
            assert response.status_code == 303
            ids.append(int(response.headers["location"].split("/")[2]))
        first, second, empty = ids
        one = ResumeDoc(name="First", phone="111", email="first@example.test", location="Shanghai", links={"site": "first"})
        two = ResumeDoc(name="Second", phone="222", email="second@example.test", location="Beijing")
        resumes.update_profile(first, one)
        resumes.update_profile(second, two)
        assert resumes.load_doc(first).name == "First"
        assert resumes.load_doc(first).phone == "111"
        assert resumes.load_doc(second).name == "Second"
        resumes.update_profile(second, ResumeDoc(name="Second"))
        assert resumes.load_doc(second).phone is None
        assert resumes.load_doc(first).links == {"site": "first"}
        # Recover old shared contacts from the correct original without replacing sections.
        with get_conn() as conn:
            conn.execute("DELETE FROM resume_identity WHERE resume_id=?", (first,))
        with patch("app.parse.extract_pages", return_value=[SimpleNamespace(lines=[1])]), patch(
            "app.parse.extract_rules", return_value=one
        ):
            assert resumes.load_doc(first).email == "first@example.test"
        personal.set_photo(b"global", "jpg")
        a, b = resume_photos.data_uri(first), resume_photos.data_uri(second)
        assert a and b and a != b
        for rid, expected in [(first, a), (second, b), (empty, None)]:
            html = api.get(f"/resumes/{rid}/preview").text
            assert (expected in html) if expected else ('class="photo" src=' not in html)
        derived = resumes.create_resume(ResumeDoc(name="Test"), kind="tailored", title="Tailored", base_resume_id=second)
        assert resume_photos.data_uri(derived) == b
        resume_photos.save(second, (b"updated", "png"))
        assert resume_photos.data_uri(derived) == b  # saved version retains its own photo
        # Existing imports are repaired from their own original, not the global photo.
        with get_conn() as conn:
            conn.execute("DELETE FROM resume_photo WHERE resume_id=?", (first,))
        with patch("app.parse.pdf.extract_photo", return_value=(b"original-one", "png")) as extract:
            assert resume_photos.data_uri(first) != b
            assert extract.call_count == 1

        cid = conversation.get_for_resume(first)
        state = {"goal": {"city": "上海", "keyword": "Python", "job_type": "intern"},
                 "candidates": [{"cid": "sh1", "title": "Shanghai", "score": 72}]}
        search_history.save_current(state)
        old = state["active_search_id"]
        state.pop("active_search_id")
        state["goal"] = {"city": "北京", "keyword": "Java"}
        state["candidates"] = [{"cid": "bj1", "title": "Beijing", "score": 61}]
        search_history.save_current(state)
        conversation.set_state(cid, state)
        response = api.post("/chat/search/select", data={"resume_id": first, "search_id": old})
        assert response.status_code == 200
        assert response.json()["candidates"][0]["cid"] == "sh1"
        assert conversation.get_state(cid)["goal"]["city"] == "上海"
        assert not conversation.list_messages(cid)
        assert api.post("/chat/search/select", data={"resume_id": second, "search_id": old}).status_code == 404
        assert "searchHistory" in api.get("/chat").text
        print("PASS import isolation, no-photo, preview, tailored snapshot, old imports and query restore/isolation")
finally:
    temp.cleanup()
