CREATE TABLE resume_photo (
    resume_id INTEGER PRIMARY KEY REFERENCES resume(id) ON DELETE CASCADE,
    data_uri TEXT
);
