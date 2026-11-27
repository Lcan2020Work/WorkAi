import sqlite3
import os
from datetime import datetime, date

DB_NAME = "worklog_data.db"

def get_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS log_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            project TEXT,
            title TEXT NOT NULL,
            detail TEXT,
            type TEXT CHECK(type IN ('done', 'doing', 'todo', 'blocked', 'note')),
            priority TEXT DEFAULT 'normal',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.commit()
    conn.close()

def add_log(title, log_type, detail="", project=""):
    conn = get_connection()
    today_str = date.today().strftime("%Y-%m-%d")
    conn.execute(
        "INSERT INTO log_entries (date, title, type, detail, project) VALUES (?, ?, ?, ?, ?)",
        (today_str, title, log_type, detail, project)
    )
    conn.commit()
    conn.close()

def get_today_logs():
    conn = get_connection()
    today_str = date.today().strftime("%Y-%m-%d")
    logs = conn.execute(
        "SELECT * FROM log_entries WHERE date=? ORDER BY created_at DESC", (today_str,)
    ).fetchall()
    conn.close()
    return [dict(row) for row in logs]

def get_recent_logs(limit=50):
    conn = get_connection()
    logs = conn.execute(
        "SELECT date, type, title, detail FROM log_entries ORDER BY date DESC, created_at DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [dict(row) for row in logs]