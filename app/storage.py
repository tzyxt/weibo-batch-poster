"""SQLite storage for accounts, groups, templates, and jobs."""

from __future__ import annotations

import json
import shutil
import sqlite3
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
DB_PATH = DATA_DIR / "weibo_autoposter.db"
PROFILES_DIR = DATA_DIR / "profiles"
UPLOADS_DIR = DATA_DIR / "uploads"
IMAGES_DIR = UPLOADS_DIR / "images"


def now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex


class Store:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.lock = threading.RLock()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        PROFILES_DIR.mkdir(parents=True, exist_ok=True)
        IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        self.init_db()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    def init_db(self) -> None:
        with self.lock, self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    profile_dir TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'new',
                    last_login_at TEXT,
                    last_post_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS groups (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    color TEXT NOT NULL DEFAULT '#1f7a8c',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS account_groups (
                    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
                    PRIMARY KEY (account_id, group_id)
                );

                CREATE TABLE IF NOT EXISTS templates (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS images (
                    id TEXT PRIMARY KEY,
                    original_name TEXT NOT NULL,
                    stored_name TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    meta TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT
                );

                CREATE TABLE IF NOT EXISTS job_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                    account_id TEXT,
                    level TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def state(self) -> Dict[str, Any]:
        return {
            "accounts": self.list_accounts(),
            "groups": self.list_groups(),
            "templates": self.list_templates(),
            "images": self.list_images(),
            "jobs": self.list_jobs(limit=30),
        }

    def list_accounts(self) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM accounts ORDER BY created_at DESC").fetchall()
            links = conn.execute("SELECT account_id, group_id FROM account_groups").fetchall()
        group_map: Dict[str, List[str]] = {}
        for link in links:
            group_map.setdefault(link["account_id"], []).append(link["group_id"])
        return [self._account_dict(row, group_map.get(row["id"], [])) for row in rows]

    def get_account(self, account_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            links = conn.execute(
                "SELECT group_id FROM account_groups WHERE account_id = ?", (account_id,)
            ).fetchall()
        if not row:
            return None
        return self._account_dict(row, [link["group_id"] for link in links])

    def create_account(self, name: str, note: str, group_ids: Iterable[str]) -> Dict[str, Any]:
        account_id = new_id()
        stamp = now_text()
        profile_dir = str(PROFILES_DIR / account_id)
        with self.lock, self.connect() as conn:
            conn.execute(
                """
                INSERT INTO accounts (id, name, note, profile_dir, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'new', ?, ?)
                """,
                (account_id, name, note, profile_dir, stamp, stamp),
            )
            self._replace_account_groups(conn, account_id, group_ids)
        return self.get_account(account_id)  # type: ignore[return-value]

    def update_account(
        self,
        account_id: str,
        name: Optional[str] = None,
        note: Optional[str] = None,
        group_ids: Optional[Iterable[str]] = None,
        status: Optional[str] = None,
        last_login_at: Optional[str] = None,
        last_post_at: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        fields: List[str] = []
        values: List[Any] = []
        if name is not None:
            fields.append("name = ?")
            values.append(name)
        if note is not None:
            fields.append("note = ?")
            values.append(note)
        if status is not None:
            fields.append("status = ?")
            values.append(status)
        if last_login_at is not None:
            fields.append("last_login_at = ?")
            values.append(last_login_at)
        if last_post_at is not None:
            fields.append("last_post_at = ?")
            values.append(last_post_at)
        fields.append("updated_at = ?")
        values.append(now_text())
        values.append(account_id)
        with self.lock, self.connect() as conn:
            conn.execute(f"UPDATE accounts SET {', '.join(fields)} WHERE id = ?", values)
            if group_ids is not None:
                self._replace_account_groups(conn, account_id, group_ids)
        return self.get_account(account_id)

    def delete_account(self, account_id: str) -> bool:
        account = self.get_account(account_id)
        if not account:
            return False
        with self.lock, self.connect() as conn:
            conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        profile_path = Path(account["profile_dir"]).resolve()
        profiles_root = PROFILES_DIR.resolve()
        if profile_path.exists() and profiles_root in profile_path.parents:
            shutil.rmtree(profile_path, ignore_errors=True)
        return True

    def list_groups(self) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM groups ORDER BY created_at DESC").fetchall()
        return [dict(row) for row in rows]

    def get_group(self, group_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM groups WHERE id = ?", (group_id,)).fetchone()
        return dict(row) if row else None

    def create_group(self, name: str, color: str) -> Dict[str, Any]:
        group_id = new_id()
        stamp = now_text()
        with self.lock, self.connect() as conn:
            conn.execute(
                """
                INSERT INTO groups (id, name, color, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (group_id, name, color, stamp, stamp),
            )
        return self.get_group(group_id)  # type: ignore[return-value]

    def update_group(self, group_id: str, name: Optional[str], color: Optional[str]) -> Optional[Dict[str, Any]]:
        fields: List[str] = []
        values: List[Any] = []
        if name is not None:
            fields.append("name = ?")
            values.append(name)
        if color is not None:
            fields.append("color = ?")
            values.append(color)
        if not fields:
            return self.get_group(group_id)
        fields.append("updated_at = ?")
        values.append(now_text())
        values.append(group_id)
        with self.lock, self.connect() as conn:
            conn.execute(f"UPDATE groups SET {', '.join(fields)} WHERE id = ?", values)
        return self.get_group(group_id)

    def delete_group(self, group_id: str) -> bool:
        with self.lock, self.connect() as conn:
            cur = conn.execute("DELETE FROM groups WHERE id = ?", (group_id,))
        return cur.rowcount > 0

    def list_templates(self) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM templates ORDER BY created_at DESC").fetchall()
        return [dict(row) for row in rows]

    def get_template(self, template_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM templates WHERE id = ?", (template_id,)).fetchone()
        return dict(row) if row else None

    def create_template(self, name: str, content: str) -> Dict[str, Any]:
        template_id = new_id()
        stamp = now_text()
        with self.lock, self.connect() as conn:
            conn.execute(
                """
                INSERT INTO templates (id, name, content, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (template_id, name, content, stamp, stamp),
            )
        return self.get_template(template_id)  # type: ignore[return-value]

    def update_template(self, template_id: str, name: Optional[str], content: Optional[str]) -> Optional[Dict[str, Any]]:
        fields: List[str] = []
        values: List[Any] = []
        if name is not None:
            fields.append("name = ?")
            values.append(name)
        if content is not None:
            fields.append("content = ?")
            values.append(content)
        if not fields:
            return self.get_template(template_id)
        fields.append("updated_at = ?")
        values.append(now_text())
        values.append(template_id)
        with self.lock, self.connect() as conn:
            conn.execute(f"UPDATE templates SET {', '.join(fields)} WHERE id = ?", values)
        return self.get_template(template_id)

    def delete_template(self, template_id: str) -> bool:
        with self.lock, self.connect() as conn:
            cur = conn.execute("DELETE FROM templates WHERE id = ?", (template_id,))
        return cur.rowcount > 0

    def list_images(self) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM images ORDER BY created_at DESC").fetchall()
        return [self._image_dict(row) for row in rows]

    def get_image(self, image_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
        return self._image_dict(row) if row else None

    def create_image(
        self,
        original_name: str,
        stored_name: str,
        file_path: Path,
        mime_type: str,
        size_bytes: int,
    ) -> Dict[str, Any]:
        image_id = stored_name.split(".", 1)[0]
        with self.lock, self.connect() as conn:
            conn.execute(
                """
                INSERT INTO images
                    (id, original_name, stored_name, file_path, mime_type, size_bytes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    image_id,
                    original_name,
                    stored_name,
                    str(file_path),
                    mime_type,
                    size_bytes,
                    now_text(),
                ),
            )
        return self.get_image(image_id)  # type: ignore[return-value]

    def delete_image(self, image_id: str) -> bool:
        image = self.get_image(image_id)
        if not image:
            return False
        with self.lock, self.connect() as conn:
            cur = conn.execute("DELETE FROM images WHERE id = ?", (image_id,))
        image_path = Path(image["file_path"]).resolve()
        image_root = IMAGES_DIR.resolve()
        if image_path.exists() and image_root in image_path.parents:
            image_path.unlink(missing_ok=True)
        return cur.rowcount > 0

    def get_images(self, image_ids: Iterable[str]) -> List[Dict[str, Any]]:
        ids = list(dict.fromkeys(image_ids))
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM images WHERE id IN ({placeholders})",
                ids,
            ).fetchall()
        found = {row["id"]: self._image_dict(row) for row in rows}
        return [found[image_id] for image_id in ids if image_id in found]

    def create_job(self, job_type: str, title: str, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        job_id = new_id()
        stamp = now_text()
        with self.lock, self.connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (id, type, title, status, meta, created_at)
                VALUES (?, ?, ?, 'queued', ?, ?)
                """,
                (job_id, job_type, title, json.dumps(meta or {}, ensure_ascii=False), stamp),
            )
        return self.get_job(job_id)  # type: ignore[return-value]

    def start_job(self, job_id: str) -> None:
        with self.lock, self.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'running', started_at = ? WHERE id = ?",
                (now_text(), job_id),
            )

    def finish_job(self, job_id: str, status: str, summary: str) -> None:
        with self.lock, self.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, summary = ?, finished_at = ? WHERE id = ?",
                (status, summary, now_text(), job_id),
            )

    def add_job_log(
        self,
        job_id: str,
        level: str,
        message: str,
        account_id: Optional[str] = None,
    ) -> None:
        with self.lock, self.connect() as conn:
            conn.execute(
                """
                INSERT INTO job_logs (job_id, account_id, level, message, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (job_id, account_id, level, message, now_text()),
            )

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            logs = conn.execute(
                "SELECT * FROM job_logs WHERE job_id = ? ORDER BY id ASC",
                (job_id,),
            ).fetchall()
        if not job:
            return None
        data = dict(job)
        data["meta"] = json.loads(data.get("meta") or "{}")
        data["logs"] = [dict(row) for row in logs]
        return data

    def list_jobs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        jobs = []
        for row in rows:
            item = dict(row)
            item["meta"] = json.loads(item.get("meta") or "{}")
            jobs.append(item)
        return jobs

    def _replace_account_groups(
        self, conn: sqlite3.Connection, account_id: str, group_ids: Iterable[str]
    ) -> None:
        conn.execute("DELETE FROM account_groups WHERE account_id = ?", (account_id,))
        for group_id in dict.fromkeys(group_ids):
            conn.execute(
                "INSERT OR IGNORE INTO account_groups (account_id, group_id) VALUES (?, ?)",
                (account_id, group_id),
            )

    def _account_dict(self, row: sqlite3.Row, group_ids: List[str]) -> Dict[str, Any]:
        data = dict(row)
        data["group_ids"] = group_ids
        return data

    def _image_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        data = dict(row)
        data["url"] = f"/api/images/{data['id']}/file"
        return data
