CREATE TABLE browse_snapshots (
    id INTEGER PRIMARY KEY,
    result INTEGER NOT NULL REFERENCES availability_results(id),
    position INTEGER NOT NULL CHECK(position >= 0),
    opening TEXT NOT NULL REFERENCES openings(code),
    score REAL NOT NULL,
    opening_revision INTEGER NOT NULL,
    room_revision INTEGER NOT NULL,
    reading TEXT NOT NULL REFERENCES sound_readings(code),
    UNIQUE(result, position),
    UNIQUE(result, opening)
);
