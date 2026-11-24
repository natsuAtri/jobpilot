-- Personal profile remains shared; document contact fields are independent snapshots.
CREATE TABLE resume_identity (
    resume_id INTEGER PRIMARY KEY REFERENCES resume(id) ON DELETE CASCADE,
    name TEXT NOT NULL DEFAULT '',
    phone TEXT,
    email TEXT,
    location TEXT,
    links_json TEXT NOT NULL DEFAULT '{}'
);
