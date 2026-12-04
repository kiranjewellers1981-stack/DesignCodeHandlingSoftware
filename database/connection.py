import sqlite3
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS categories (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS designs (id INTEGER PRIMARY KEY, design_code TEXT UNIQUE NOT NULL, category_id INTEGER NOT NULL REFERENCES categories(id), status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS design_images (id INTEGER PRIMARY KEY, design_id INTEGER NOT NULL REFERENCES designs(id) ON DELETE CASCADE, image_path TEXT NOT NULL, image_hash TEXT NOT NULL UNIQUE, width INTEGER, height INTEGER, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS image_features (id INTEGER PRIMARY KEY, image_id INTEGER NOT NULL REFERENCES design_images(id) ON DELETE CASCADE, algorithm TEXT NOT NULL, descriptor BLOB NOT NULL, feature_count INTEGER NOT NULL, UNIQUE(image_id, algorithm));
CREATE TABLE IF NOT EXISTS search_history (id INTEGER PRIMARY KEY, query_image_path TEXT, algorithm TEXT NOT NULL, search_duration_ms INTEGER, selected_design_id INTEGER REFERENCES designs(id), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
"""

def connect(path: str | Path = "data/designs.db") -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db
