"""Database module for Electronic Schedule Bot.

Contains all SQLite logic and CRUD operations for schedule lessons.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Dict, List, Optional

from config import DATABASE_PATH


FITM_TABLES_CLEAR_ORDER = [
    "fitm_lesson_groups",
    "fitm_lesson_teachers",
    "fitm_lessons",
    "fitm_lesson_types",
    "fitm_rooms",
    "fitm_subjects",
    "fitm_groups",
    "fitm_teachers",
    "fitm_faculties",
    "fitm_import_meta",
]


def get_connection() -> sqlite3.Connection:
    """Create SQLite connection with dictionary-like row access."""
    connection = sqlite3.connect(str(DATABASE_PATH))
    connection.execute("PRAGMA foreign_keys = ON;")
    connection.row_factory = sqlite3.Row
    return connection


def init_db() -> None:
    """Create database table if it does not exist."""
    legacy_query = """
    CREATE TABLE IF NOT EXISTS schedule_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        day_of_week INTEGER NOT NULL CHECK(day_of_week BETWEEN 0 AND 6),
        lesson_number INTEGER NOT NULL CHECK(lesson_number > 0),
        start_time TEXT NOT NULL,
        end_time TEXT NOT NULL,
        subject_name TEXT NOT NULL,
        teacher_name TEXT NOT NULL,
        classroom TEXT NOT NULL,
        UNIQUE(day_of_week, lesson_number)
    );
    """
    fitm_queries = [
        """
        CREATE TABLE IF NOT EXISTS fitm_faculties (
            faculty_id TEXT PRIMARY KEY,
            name TEXT NOT NULL
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS fitm_teachers (
            teacher_id TEXT PRIMARY KEY,
            faculty_id TEXT NOT NULL,
            name TEXT NOT NULL,
            FOREIGN KEY (faculty_id) REFERENCES fitm_faculties(faculty_id) ON DELETE CASCADE
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS fitm_groups (
            group_id TEXT PRIMARY KEY,
            faculty_id TEXT NOT NULL,
            name TEXT NOT NULL,
            courses_found_json TEXT,
            FOREIGN KEY (faculty_id) REFERENCES fitm_faculties(faculty_id) ON DELETE CASCADE
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS fitm_subjects (
            subject_id TEXT PRIMARY KEY,
            faculty_id TEXT NOT NULL,
            name TEXT NOT NULL,
            FOREIGN KEY (faculty_id) REFERENCES fitm_faculties(faculty_id) ON DELETE CASCADE
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS fitm_rooms (
            room_id TEXT PRIMARY KEY,
            name TEXT NOT NULL
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS fitm_lesson_types (
            lesson_type_id TEXT PRIMARY KEY,
            name TEXT NOT NULL
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS fitm_lessons (
            lesson_id TEXT PRIMARY KEY,
            faculty_id TEXT NOT NULL,
            teacher_id TEXT,
            subject_id TEXT,
            room_id TEXT,
            lesson_type_id TEXT,
            group_id TEXT,
            date TEXT,
            date_site TEXT,
            weekday TEXT,
            pair_no TEXT,
            time_text TEXT,
            time_start TEXT,
            time_end TEXT,
            raw_lesson TEXT,
            source_url TEXT,
            FOREIGN KEY (faculty_id) REFERENCES fitm_faculties(faculty_id) ON DELETE CASCADE,
            FOREIGN KEY (teacher_id) REFERENCES fitm_teachers(teacher_id) ON DELETE SET NULL,
            FOREIGN KEY (subject_id) REFERENCES fitm_subjects(subject_id) ON DELETE SET NULL,
            FOREIGN KEY (room_id) REFERENCES fitm_rooms(room_id) ON DELETE SET NULL,
            FOREIGN KEY (lesson_type_id) REFERENCES fitm_lesson_types(lesson_type_id) ON DELETE SET NULL,
            FOREIGN KEY (group_id) REFERENCES fitm_groups(group_id) ON DELETE SET NULL
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS fitm_lesson_teachers (
            lesson_teacher_id TEXT PRIMARY KEY,
            lesson_id TEXT NOT NULL,
            teacher_id TEXT NOT NULL,
            UNIQUE (lesson_id, teacher_id),
            FOREIGN KEY (lesson_id) REFERENCES fitm_lessons(lesson_id) ON DELETE CASCADE,
            FOREIGN KEY (teacher_id) REFERENCES fitm_teachers(teacher_id) ON DELETE CASCADE
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS fitm_lesson_groups (
            lesson_group_id TEXT PRIMARY KEY,
            lesson_id TEXT NOT NULL,
            group_id TEXT NOT NULL,
            UNIQUE (lesson_id, group_id),
            FOREIGN KEY (lesson_id) REFERENCES fitm_lessons(lesson_id) ON DELETE CASCADE,
            FOREIGN KEY (group_id) REFERENCES fitm_groups(group_id) ON DELETE CASCADE
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS fitm_import_meta (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS fitm_user_preferences (
            user_id INTEGER PRIMARY KEY,
            faculty_id TEXT,
            faculty_name TEXT,
            mode TEXT CHECK(mode IN ('teacher', 'group')),
            teacher_id TEXT,
            teacher_name TEXT,
            group_id TEXT,
            group_name TEXT,
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (faculty_id) REFERENCES fitm_faculties(faculty_id) ON DELETE SET NULL,
            FOREIGN KEY (teacher_id) REFERENCES fitm_teachers(teacher_id) ON DELETE SET NULL,
            FOREIGN KEY (group_id) REFERENCES fitm_groups(group_id) ON DELETE SET NULL
        );
        """,
        "CREATE INDEX IF NOT EXISTS idx_fitm_teachers_faculty ON fitm_teachers(faculty_id, name);",
        "CREATE INDEX IF NOT EXISTS idx_fitm_groups_faculty ON fitm_groups(faculty_id, name);",
        "CREATE INDEX IF NOT EXISTS idx_fitm_subjects_faculty ON fitm_subjects(faculty_id, name);",
        "CREATE INDEX IF NOT EXISTS idx_fitm_lessons_faculty_date ON fitm_lessons(faculty_id, date, time_start);",
        "CREATE INDEX IF NOT EXISTS idx_fitm_lessons_teacher ON fitm_lessons(teacher_id, date, time_start);",
        "CREATE INDEX IF NOT EXISTS idx_fitm_lessons_group ON fitm_lessons(group_id, date, time_start);",
        "CREATE INDEX IF NOT EXISTS idx_fitm_lesson_teachers_teacher ON fitm_lesson_teachers(teacher_id, lesson_id);",
        "CREATE INDEX IF NOT EXISTS idx_fitm_lesson_groups_group ON fitm_lesson_groups(group_id, lesson_id);",
        "CREATE INDEX IF NOT EXISTS idx_fitm_user_preferences_faculty ON fitm_user_preferences(faculty_id);",
    ]
    with get_connection() as conn:
        conn.execute(legacy_query)
        for query in fitm_queries:
            conn.execute(query)
        conn.commit()


def clear_schedule() -> int:
    """Delete all lessons. Returns number of removed rows."""
    query = "DELETE FROM schedule_items;"
    with get_connection() as conn:
        cursor = conn.execute(query)
        conn.commit()
        return cursor.rowcount


def add_lesson(
    day_of_week: int,
    lesson_number: int,
    start_time: str,
    end_time: str,
    subject_name: str,
    teacher_name: str,
    classroom: str,
) -> int:
    """Insert a lesson and return its new ID."""
    query = """
    INSERT INTO schedule_items (
        day_of_week, lesson_number, start_time, end_time,
        subject_name, teacher_name, classroom
    )
    VALUES (?, ?, ?, ?, ?, ?, ?);
    """
    with get_connection() as conn:
        cursor = conn.execute(
            query,
            (
                day_of_week,
                lesson_number,
                start_time,
                end_time,
                subject_name,
                teacher_name,
                classroom,
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


def get_lesson_by_day_and_number(day_of_week: int, lesson_number: int) -> Optional[Dict[str, Any]]:
    """Return lesson by unique day + lesson number or None."""
    query = """
    SELECT * FROM schedule_items
    WHERE day_of_week = ? AND lesson_number = ?;
    """
    with get_connection() as conn:
        row = conn.execute(query, (day_of_week, lesson_number)).fetchone()
    return dict(row) if row else None


def update_lesson(
    lesson_id: int,
    day_of_week: int,
    lesson_number: int,
    start_time: str,
    end_time: str,
    subject_name: str,
    teacher_name: str,
    classroom: str,
) -> bool:
    """Update a lesson by ID. Returns True if updated."""
    query = """
    UPDATE schedule_items
    SET
        day_of_week = ?,
        lesson_number = ?,
        start_time = ?,
        end_time = ?,
        subject_name = ?,
        teacher_name = ?,
        classroom = ?
    WHERE id = ?;
    """
    with get_connection() as conn:
        cursor = conn.execute(
            query,
            (
                day_of_week,
                lesson_number,
                start_time,
                end_time,
                subject_name,
                teacher_name,
                classroom,
                lesson_id,
            ),
        )
        conn.commit()
        return cursor.rowcount > 0


def upsert_lesson(
    day_of_week: int,
    lesson_number: int,
    start_time: str,
    end_time: str,
    subject_name: str,
    teacher_name: str,
    classroom: str,
) -> str:
    """Insert or update lesson by (day_of_week, lesson_number).

    Returns one of:
    - "inserted"
    - "updated"
    - "skipped" (when data is unchanged)
    """
    existing = get_lesson_by_day_and_number(day_of_week, lesson_number)
    if not existing:
        add_lesson(
            day_of_week=day_of_week,
            lesson_number=lesson_number,
            start_time=start_time,
            end_time=end_time,
            subject_name=subject_name,
            teacher_name=teacher_name,
            classroom=classroom,
        )
        return "inserted"

    unchanged = (
        existing["start_time"] == start_time
        and existing["end_time"] == end_time
        and existing["subject_name"] == subject_name
        and existing["teacher_name"] == teacher_name
        and existing["classroom"] == classroom
    )
    if unchanged:
        return "skipped"

    update_lesson(
        lesson_id=existing["id"],
        day_of_week=day_of_week,
        lesson_number=lesson_number,
        start_time=start_time,
        end_time=end_time,
        subject_name=subject_name,
        teacher_name=teacher_name,
        classroom=classroom,
    )
    return "updated"


def delete_lesson(lesson_id: int) -> bool:
    """Delete a lesson by ID. Returns True if deleted."""
    query = "DELETE FROM schedule_items WHERE id = ?;"
    with get_connection() as conn:
        cursor = conn.execute(query, (lesson_id,))
        conn.commit()
        return cursor.rowcount > 0


def get_lesson_by_id(lesson_id: int) -> Optional[Dict[str, Any]]:
    """Return lesson by ID or None."""
    query = "SELECT * FROM schedule_items WHERE id = ?;"
    with get_connection() as conn:
        row = conn.execute(query, (lesson_id,)).fetchone()
    return dict(row) if row else None


def get_lessons_by_day(day_of_week: int) -> List[Dict[str, Any]]:
    """Return lessons for a specific day ordered by lesson number."""
    query = """
    SELECT * FROM schedule_items
    WHERE day_of_week = ?
    ORDER BY lesson_number;
    """
    with get_connection() as conn:
        rows = conn.execute(query, (day_of_week,)).fetchall()
    return [dict(row) for row in rows]


def get_all_lessons() -> List[Dict[str, Any]]:
    """Return all lessons ordered by day and lesson number."""
    query = """
    SELECT * FROM schedule_items
    ORDER BY day_of_week, lesson_number;
    """
    with get_connection() as conn:
        rows = conn.execute(query).fetchall()
    return [dict(row) for row in rows]


def search_lessons_by_subject(keyword: str) -> List[Dict[str, Any]]:
    """Search lessons by subject text (case-insensitive)."""
    pattern = keyword.strip().casefold()
    if not pattern:
        return []

    all_lessons = get_all_lessons()
    return [
        lesson
        for lesson in all_lessons
        if pattern in str(lesson["subject_name"]).casefold()
    ]


def clear_fitm_data() -> Dict[str, int]:
    """Delete all FITM-derived timetable data. Returns removed rows by table."""
    removed: Dict[str, int] = {}
    with get_connection() as conn:
        for table_name in FITM_TABLES_CLEAR_ORDER:
            row = conn.execute(f"SELECT COUNT(*) AS total FROM {table_name};").fetchone()
            removed[table_name] = int(row["total"]) if row else 0
            conn.execute(f"DELETE FROM {table_name};")
        conn.commit()
    return removed


def get_fitm_faculties() -> List[Dict[str, Any]]:
    """Return all faculties from FITM catalog."""
    query = """
    SELECT faculty_id, name
    FROM fitm_faculties
    ORDER BY name COLLATE NOCASE;
    """
    with get_connection() as conn:
        rows = conn.execute(query).fetchall()
    return [dict(row) for row in rows]


def get_fitm_teachers_by_faculty(faculty_id: str) -> List[Dict[str, Any]]:
    """Return teachers for a faculty."""
    query = """
    SELECT teacher_id, faculty_id, name
    FROM fitm_teachers
    WHERE faculty_id = ?
    ORDER BY name COLLATE NOCASE;
    """
    with get_connection() as conn:
        rows = conn.execute(query, (faculty_id,)).fetchall()
    return [dict(row) for row in rows]


def get_fitm_groups_by_faculty(faculty_id: str) -> List[Dict[str, Any]]:
    """Return groups for a faculty."""
    query = """
    SELECT group_id, faculty_id, name, courses_found_json
    FROM fitm_groups
    WHERE faculty_id = ?
    ORDER BY name COLLATE NOCASE;
    """
    with get_connection() as conn:
        rows = conn.execute(query, (faculty_id,)).fetchall()
    return [dict(row) for row in rows]


def get_fitm_lessons_by_teacher(faculty_id: str, teacher_id: str) -> List[Dict[str, Any]]:
    """Return lessons for selected faculty and teacher."""
    query = """
    SELECT
        l.lesson_id,
        l.faculty_id,
        l.date,
        l.date_site,
        l.weekday,
        l.pair_no,
        l.time_text,
        l.time_start,
        l.time_end,
        l.raw_lesson,
        l.source_url,
        s.subject_id,
        s.name AS subject_name,
        lt.lesson_type_id,
        lt.name AS lesson_type_name,
        r.room_id,
        r.name AS room_name,
        t.teacher_id,
        t.name AS teacher_name,
        COALESCE(GROUP_CONCAT(DISTINCT g.name), '') AS group_names
    FROM fitm_lessons l
    LEFT JOIN fitm_subjects s ON s.subject_id = l.subject_id
    LEFT JOIN fitm_lesson_types lt ON lt.lesson_type_id = l.lesson_type_id
    LEFT JOIN fitm_rooms r ON r.room_id = l.room_id
    LEFT JOIN fitm_teachers t ON t.teacher_id = l.teacher_id
    LEFT JOIN fitm_lesson_groups lg ON lg.lesson_id = l.lesson_id
    LEFT JOIN fitm_groups g ON g.group_id = lg.group_id
    WHERE l.faculty_id = ?
      AND (
        l.teacher_id = ?
        OR EXISTS (
            SELECT 1
            FROM fitm_lesson_teachers lte
            WHERE lte.lesson_id = l.lesson_id
              AND lte.teacher_id = ?
        )
      )
    GROUP BY l.lesson_id
    ORDER BY l.date, CAST(l.pair_no AS INTEGER), l.time_start, l.lesson_id;
    """
    with get_connection() as conn:
        rows = conn.execute(query, (faculty_id, teacher_id, teacher_id)).fetchall()
    return [dict(row) for row in rows]


def get_fitm_lessons_by_group(faculty_id: str, group_id: str) -> List[Dict[str, Any]]:
    """Return lessons for selected faculty and group."""
    query = """
    SELECT
        l.lesson_id,
        l.faculty_id,
        l.date,
        l.date_site,
        l.weekday,
        l.pair_no,
        l.time_text,
        l.time_start,
        l.time_end,
        l.raw_lesson,
        l.source_url,
        s.subject_id,
        s.name AS subject_name,
        lt.lesson_type_id,
        lt.name AS lesson_type_name,
        r.room_id,
        r.name AS room_name,
        t.teacher_id,
        t.name AS teacher_name,
        COALESCE(GROUP_CONCAT(DISTINCT g2.name), '') AS group_names
    FROM fitm_lessons l
    LEFT JOIN fitm_subjects s ON s.subject_id = l.subject_id
    LEFT JOIN fitm_lesson_types lt ON lt.lesson_type_id = l.lesson_type_id
    LEFT JOIN fitm_rooms r ON r.room_id = l.room_id
    LEFT JOIN fitm_teachers t ON t.teacher_id = l.teacher_id
    LEFT JOIN fitm_lesson_groups lg2 ON lg2.lesson_id = l.lesson_id
    LEFT JOIN fitm_groups g2 ON g2.group_id = lg2.group_id
    WHERE l.faculty_id = ?
      AND (
        l.group_id = ?
        OR EXISTS (
            SELECT 1
            FROM fitm_lesson_groups lg
            WHERE lg.lesson_id = l.lesson_id
              AND lg.group_id = ?
        )
      )
    GROUP BY l.lesson_id
    ORDER BY l.date, CAST(l.pair_no AS INTEGER), l.time_start, l.lesson_id;
    """
    with get_connection() as conn:
        rows = conn.execute(query, (faculty_id, group_id, group_id)).fetchall()
    return [dict(row) for row in rows]


def get_fitm_user_preference(user_id: int) -> Optional[Dict[str, Any]]:
    """Return saved FITM preference for one Telegram user."""
    query = """
    SELECT
        user_id,
        faculty_id,
        faculty_name,
        mode,
        teacher_id,
        teacher_name,
        group_id,
        group_name,
        updated_at
    FROM fitm_user_preferences
    WHERE user_id = ?;
    """
    with get_connection() as conn:
        row = conn.execute(query, (int(user_id),)).fetchone()
    return dict(row) if row else None


def upsert_fitm_user_preference(
    user_id: int,
    faculty_id: Optional[str],
    faculty_name: Optional[str],
    mode: Optional[str],
    teacher_id: Optional[str],
    teacher_name: Optional[str],
    group_id: Optional[str],
    group_name: Optional[str],
) -> None:
    """Create or update FITM user preference."""
    query = """
    INSERT INTO fitm_user_preferences (
        user_id, faculty_id, faculty_name, mode,
        teacher_id, teacher_name, group_id, group_name, updated_at
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
    ON CONFLICT(user_id) DO UPDATE SET
        faculty_id = excluded.faculty_id,
        faculty_name = excluded.faculty_name,
        mode = excluded.mode,
        teacher_id = excluded.teacher_id,
        teacher_name = excluded.teacher_name,
        group_id = excluded.group_id,
        group_name = excluded.group_name,
        updated_at = datetime('now');
    """
    with get_connection() as conn:
        conn.execute(
            query,
            (
                int(user_id),
                faculty_id,
                faculty_name,
                mode,
                teacher_id,
                teacher_name,
                group_id,
                group_name,
            ),
        )
        conn.commit()


def clear_fitm_user_preference(user_id: int) -> bool:
    """Delete saved FITM preference for a user."""
    query = "DELETE FROM fitm_user_preferences WHERE user_id = ?;"
    with get_connection() as conn:
        cursor = conn.execute(query, (int(user_id),))
        conn.commit()
    return cursor.rowcount > 0
