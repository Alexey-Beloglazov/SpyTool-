# adspy/db.py
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def get_db_path(root_dir: Path) -> Path:
    root_dir = Path(root_dir).resolve()
    data_dir = root_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "adspy.sqlite3"


def init_db(root_dir: Path) -> Path:
    db_path = get_db_path(root_dir)

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ads (
                id TEXT PRIMARY KEY,
                site TEXT,
                page_url TEXT,
                screenshot_path TEXT,
                network TEXT,
                advertiser_domain TEXT,
                redirect_source_domain TEXT,
                landing_url TEXT,
                landing_capture_path TEXT,
                created_at TEXT,

                text TEXT,
                links_json TEXT,
                image_urls_json TEXT,
                bbox_json TEXT
            );
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS redirects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ad_id TEXT NOT NULL,
                step INTEGER NOT NULL,
                url TEXT NOT NULL,
                domain TEXT,
                FOREIGN KEY(ad_id) REFERENCES ads(id) ON DELETE CASCADE
            );
            """
        )

        conn.execute("CREATE INDEX IF NOT EXISTS idx_redirects_ad_id ON redirects(ad_id);")
        conn.commit()
    finally:
        conn.close()

    return db_path


def insert_ad(root_dir: Path, meta: Dict[str, Any], redirects: Optional[List[str]] = None) -> None:
    db_path = init_db(root_dir)

    ad_id = meta.get("id")
    if not ad_id:
        raise ValueError("meta['id'] is required")

    links = meta.get("links") or []
    img_urls = meta.get("image_urls") or []
    bbox = meta.get("bbox") or {}

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA foreign_keys=ON;")

        conn.execute(
            """
            INSERT OR REPLACE INTO ads (
                id, site, page_url, screenshot_path,
                network, advertiser_domain, redirect_source_domain,
                landing_url, landing_capture_path, created_at,
                text, links_json, image_urls_json, bbox_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                meta.get("id"),
                meta.get("site"),
                meta.get("page_url"),
                meta.get("screenshot_path"),
                meta.get("network"),
                meta.get("advertiser_domain"),
                meta.get("redirect_source_domain"),
                meta.get("landing_url"),
                meta.get("landing_capture_path"),
                meta.get("created_at"),
                meta.get("text") or "",
                json.dumps(links, ensure_ascii=False),
                json.dumps(img_urls, ensure_ascii=False),
                json.dumps(bbox, ensure_ascii=False),
            ),
        )

        if redirects:
            # чтобы не плодить дубли при перезаписи того же ad_id
            conn.execute("DELETE FROM redirects WHERE ad_id = ?;", (ad_id,))
            rows: List[Tuple[str, int, str, str]] = []
            for i, u in enumerate(redirects, start=1):
                domain = _domain_from_url(u)
                rows.append((ad_id, i, u, domain))

            conn.executemany(
                "INSERT INTO redirects (ad_id, step, url, domain) VALUES (?, ?, ?, ?);",
                rows,
            )

        conn.commit()
    finally:
        conn.close()


def _domain_from_url(url: str) -> str:
    # простая доменная выжимка (без зависимостей)
    try:
        from urllib.parse import urlparse
        host = (urlparse(url).netloc or "").lower()
        host = host.split("@")[-1]
        if ":" in host:
            host = host.split(":", 1)[0]
        if host.startswith("www."):
            host = host[4:]
        return host or "unknown"
    except Exception:
        return "unknown"