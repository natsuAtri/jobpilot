"""Photos belong to a resume, never implicitly to the shared personal profile."""
import base64

from ..config import UPLOADS_DIR
from ..db import get_conn


def save(resume_id: int, photo: tuple[bytes, str] | None) -> None:
    uri = None
    if photo:
        data, ext = photo
        mime = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}[ext]
        uri = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    with get_conn() as conn:
        conn.execute("INSERT INTO resume_photo(resume_id, data_uri) VALUES (?, ?) "
                     "ON CONFLICT(resume_id) DO UPDATE SET data_uri=excluded.data_uri", (resume_id, uri))


def data_uri(resume_id: int, seen: set[int] | None = None) -> str | None:
    seen = set() if seen is None else seen
    if resume_id in seen:
        return None
    seen.add(resume_id)
    with get_conn() as conn:
        photo = conn.execute("SELECT data_uri FROM resume_photo WHERE resume_id=?", (resume_id,)).fetchone()
        row = conn.execute("SELECT source_file, base_resume_id FROM resume WHERE id=?", (resume_id,)).fetchone()
    if photo is not None:
        return photo["data_uri"]
    if row is None:
        return None
    if row["base_resume_id"]:
        return data_uri(row["base_resume_id"], seen)
    # Existing imports are repaired from their own originals on first preview.
    if row["source_file"]:
        from ..parse.pdf import extract_photo

        path = UPLOADS_DIR / row["source_file"]
        if path.exists():
            save(resume_id, extract_photo(path))
            return data_uri(resume_id)
    return None


def copy_from(source_id: int, target_id: int) -> None:
    uri = data_uri(source_id)
    with get_conn() as conn:
        conn.execute("INSERT INTO resume_photo(resume_id, data_uri) VALUES (?, ?) "
                     "ON CONFLICT(resume_id) DO UPDATE SET data_uri=excluded.data_uri", (target_id, uri))
