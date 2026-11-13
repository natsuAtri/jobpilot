CREATE TABLE IF NOT EXISTS resume_conversation (
    resume_id INTEGER PRIMARY KEY REFERENCES resume(id) ON DELETE CASCADE,
    conversation_id INTEGER NOT NULL UNIQUE REFERENCES conversation(id) ON DELETE CASCADE
);

-- Keep the existing shared chat attached to the resume selected by the old default.
INSERT OR IGNORE INTO resume_conversation (resume_id, conversation_id)
SELECT r.id, c.id
FROM (SELECT id FROM resume ORDER BY created_at DESC LIMIT 1) AS r
CROSS JOIN (SELECT id FROM conversation ORDER BY id LIMIT 1) AS c;
