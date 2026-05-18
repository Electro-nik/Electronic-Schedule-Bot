"""Seeder for Electronic Schedule Bot.

Supports two JSON formats:
1) Legacy weekly format (seed_schedule.json style)
2) FITM export format (fitm_timetable_db.json)

Examples:
    python seeder.py --file fitm_timetable_db.json --format fitm_db --reset
    python seeder.py --file fitm_timetable_db.json --reset
    python seeder.py --file seed_schedule.json --format legacy --reset
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from database import (
    clear_fitm_data,
    clear_schedule,
    get_connection,
    init_db,
    upsert_lesson,
)

DAY_NAME_TO_INDEX = {
    "понеділок": 0,
    "пн": 0,
    "monday": 0,
    "1": 0,
    "вівторок": 1,
    "второк": 1,
    "вт": 1,
    "tuesday": 1,
    "2": 1,
    "середа": 2,
    "ср": 2,
    "wednesday": 2,
    "3": 2,
    "четвер": 3,
    "чт": 3,
    "thursday": 3,
    "4": 3,
    "п'ятниця": 4,
    "пятниця": 4,
    "пт": 4,
    "friday": 4,
    "5": 4,
    "субота": 5,
    "сб": 5,
    "saturday": 5,
    "6": 5,
    "неділя": 6,
    "нд": 6,
    "sunday": 6,
    "7": 6,
}

FITM_TABLE_KEYS = [
    "faculties",
    "teachers",
    "groups",
    "subjects",
    "rooms",
    "lesson_types",
    "lessons",
    "lesson_teachers",
    "lesson_groups",
]


def to_str(value: Any) -> str:
    """Convert value to stripped string."""
    if value is None:
        return ""
    return str(value).strip()


def to_optional_str(value: Any) -> Optional[str]:
    """Convert value to stripped string or None."""
    normalized = to_str(value)
    return normalized if normalized else None


def normalize_day(value: str) -> str:
    """Normalize day text for matching."""
    return value.strip().lower().replace("’", "'").replace("`", "'")


def parse_day_index(day_key: str) -> int:
    """Convert day name/index to weekday number (0 = Monday)."""
    normalized = normalize_day(day_key)
    if normalized not in DAY_NAME_TO_INDEX:
        raise ValueError(f"Unknown weekday: {day_key}")
    return DAY_NAME_TO_INDEX[normalized]


def is_valid_time(value: str) -> bool:
    """Validate HH:MM time format."""
    parts = value.split(":")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return False
    hour = int(parts[0])
    minute = int(parts[1])
    return 0 <= hour <= 23 and 0 <= minute <= 59 and len(parts[0]) == 2 and len(parts[1]) == 2


def time_to_minutes(value: str) -> int:
    """Convert HH:MM to absolute minutes."""
    hour, minute = value.split(":")
    return int(hour) * 60 + int(minute)


def validate_legacy_lesson(day_key: str, lesson: Dict[str, Any]) -> None:
    """Validate one lesson object from legacy seeder data."""
    required_fields = [
        "lesson_number",
        "start_time",
        "end_time",
        "subject_name",
        "teacher_name",
        "classroom",
    ]
    for field_name in required_fields:
        if field_name not in lesson:
            raise ValueError(f"Day '{day_key}': missing field '{field_name}'")

    lesson_number = lesson["lesson_number"]
    if not isinstance(lesson_number, int) or lesson_number <= 0:
        raise ValueError(f"Day '{day_key}': lesson_number must be a positive integer")

    start_time = to_str(lesson["start_time"])
    end_time = to_str(lesson["end_time"])
    if not is_valid_time(start_time) or not is_valid_time(end_time):
        raise ValueError(f"Day '{day_key}', lesson {lesson_number}: time must be HH:MM")
    if time_to_minutes(end_time) <= time_to_minutes(start_time):
        raise ValueError(f"Day '{day_key}', lesson {lesson_number}: end_time must be later than start_time")

    for text_field in ("subject_name", "teacher_name", "classroom"):
        if not to_str(lesson[text_field]):
            raise ValueError(f"Day '{day_key}', lesson {lesson_number}: '{text_field}' cannot be empty")


def iter_legacy_rows(schedule: Dict[str, List[Dict[str, Any]]]) -> Iterable[Tuple[int, Dict[str, Any], str]]:
    """Yield normalized rows: (day_index, lesson, original_day_key)."""
    for day_key, lessons in schedule.items():
        if not isinstance(lessons, list):
            raise ValueError(f"For day '{day_key}' expected a list of lessons.")
        day_index = parse_day_index(day_key)
        for lesson in lessons:
            if not isinstance(lesson, dict):
                raise ValueError(f"Day '{day_key}': each lesson must be an object.")
            validate_legacy_lesson(day_key, lesson)
            yield day_index, lesson, day_key


def load_json_file(file_path: Path) -> Any:
    """Load JSON from disk."""
    if not file_path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")
    with file_path.open("r", encoding="utf-8") as file:
        return json.load(file)


def detect_format(payload: Any, selected_format: str) -> str:
    """Auto-detect payload format unless explicitly selected."""
    if selected_format != "auto":
        return selected_format

    if isinstance(payload, dict):
        tables = payload.get("tables")
        if isinstance(tables, dict):
            if all(key in tables for key in FITM_TABLE_KEYS):
                return "fitm_db"
        schedule = payload.get("schedule", payload)
        if isinstance(schedule, dict):
            return "legacy"

    raise ValueError("Unable to detect input format. Use --format legacy or --format fitm_db.")


def run_legacy_seed(payload: Any, reset: bool) -> int:
    """Seed old single-table schedule format into schedule_items."""
    schedule = payload
    if isinstance(payload, dict) and "schedule" in payload and isinstance(payload["schedule"], dict):
        schedule = payload["schedule"]

    if not isinstance(schedule, dict):
        raise ValueError("Legacy format must be a JSON object: {'Day': [lessons...]}")

    if reset:
        removed = clear_schedule()
        print(f"[INFO] Legacy table cleared. Removed rows: {removed}")

    stats = {"inserted": 0, "updated": 0, "skipped": 0, "errors": 0}
    for day_index, lesson, day_key in iter_legacy_rows(schedule):
        try:
            result = upsert_lesson(
                day_of_week=day_index,
                lesson_number=int(lesson["lesson_number"]),
                start_time=to_str(lesson["start_time"]),
                end_time=to_str(lesson["end_time"]),
                subject_name=to_str(lesson["subject_name"]),
                teacher_name=to_str(lesson["teacher_name"]),
                classroom=to_str(lesson["classroom"]),
            )
            stats[result] += 1
        except Exception as error:
            stats["errors"] += 1
            lesson_number = lesson.get("lesson_number", "?")
            print(f"[ERROR] Day '{day_key}', lesson {lesson_number}: {error}")

    print("\n=== Legacy seed summary ===")
    print(f"Inserted: {stats['inserted']}")
    print(f"Updated: {stats['updated']}")
    print(f"Skipped: {stats['skipped']}")
    print(f"Errors: {stats['errors']}")
    return 1 if stats["errors"] > 0 else 0


def get_table_rows(tables: Dict[str, Any], key: str) -> List[Dict[str, Any]]:
    """Read and validate one FITM table payload."""
    value = tables.get(key, [])
    if not isinstance(value, list):
        raise ValueError(f"tables.{key} must be an array.")
    rows: List[Dict[str, Any]] = []
    for index, row in enumerate(value, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"tables.{key}[{index}] must be an object.")
        rows.append(row)
    return rows


def get_db_table_count(table_name: str) -> int:
    """Return row count for one DB table."""
    with get_connection() as conn:
        row = conn.execute(f"SELECT COUNT(*) AS total FROM {table_name};").fetchone()
    return int(row["total"]) if row else 0


def run_fitm_seed(payload: Any, reset: bool) -> int:
    """Seed FITM export tables into normalized SQLite tables."""
    if not isinstance(payload, dict):
        raise ValueError("FITM format must be a JSON object with top-level 'tables'.")

    tables = payload.get("tables")
    if not isinstance(tables, dict):
        raise ValueError("FITM format must include an object 'tables'.")

    faculties = get_table_rows(tables, "faculties")
    teachers = get_table_rows(tables, "teachers")
    groups = get_table_rows(tables, "groups")
    subjects = get_table_rows(tables, "subjects")
    rooms = get_table_rows(tables, "rooms")
    lesson_types = get_table_rows(tables, "lesson_types")
    lessons = get_table_rows(tables, "lessons")
    lesson_teachers = get_table_rows(tables, "lesson_teachers")
    lesson_groups = get_table_rows(tables, "lesson_groups")

    if reset:
        removed = clear_fitm_data()
        total_removed = sum(removed.values())
        print(f"[INFO] FITM tables cleared. Removed rows: {total_removed}")

    stats = {
        "faculties": 0,
        "teachers": 0,
        "groups": 0,
        "subjects": 0,
        "rooms": 0,
        "lesson_types": 0,
        "lessons": 0,
        "lesson_teachers": 0,
        "lesson_groups": 0,
        "meta": 0,
        "errors": 0,
        "skipped_links": 0,
    }

    with get_connection() as conn:
        faculty_ids: set[str] = set()
        teacher_ids: set[str] = set()
        group_ids: set[str] = set()
        subject_ids: set[str] = set()
        room_ids: set[str] = set()
        lesson_type_ids: set[str] = set()
        lesson_ids: set[str] = set()

        for row in faculties:
            faculty_id = to_optional_str(row.get("faculty_id"))
            name = to_optional_str(row.get("name"))
            if not faculty_id or not name:
                stats["errors"] += 1
                continue
            conn.execute(
                "INSERT OR REPLACE INTO fitm_faculties (faculty_id, name) VALUES (?, ?);",
                (faculty_id, name),
            )
            faculty_ids.add(faculty_id)
            stats["faculties"] += 1

        for row in teachers:
            teacher_id = to_optional_str(row.get("teacher_id"))
            faculty_id = to_optional_str(row.get("faculty_id"))
            name = to_optional_str(row.get("name"))
            if not teacher_id or not faculty_id or not name or faculty_id not in faculty_ids:
                stats["errors"] += 1
                continue
            conn.execute(
                "INSERT OR REPLACE INTO fitm_teachers (teacher_id, faculty_id, name) VALUES (?, ?, ?);",
                (teacher_id, faculty_id, name),
            )
            teacher_ids.add(teacher_id)
            stats["teachers"] += 1

        for row in groups:
            group_id = to_optional_str(row.get("group_id"))
            faculty_id = to_optional_str(row.get("faculty_id"))
            name = to_optional_str(row.get("name"))
            courses_found = row.get("courses_found", [])
            if courses_found is None:
                courses_found = []
            if not isinstance(courses_found, list):
                courses_found = [courses_found]
            if not group_id or not faculty_id or not name or faculty_id not in faculty_ids:
                stats["errors"] += 1
                continue
            conn.execute(
                "INSERT OR REPLACE INTO fitm_groups (group_id, faculty_id, name, courses_found_json) VALUES (?, ?, ?, ?);",
                (group_id, faculty_id, name, json.dumps(courses_found, ensure_ascii=False)),
            )
            group_ids.add(group_id)
            stats["groups"] += 1

        for row in subjects:
            subject_id = to_optional_str(row.get("subject_id"))
            faculty_id = to_optional_str(row.get("faculty_id"))
            name = to_optional_str(row.get("name"))
            if not subject_id or not faculty_id or not name or faculty_id not in faculty_ids:
                stats["errors"] += 1
                continue
            conn.execute(
                "INSERT OR REPLACE INTO fitm_subjects (subject_id, faculty_id, name) VALUES (?, ?, ?);",
                (subject_id, faculty_id, name),
            )
            subject_ids.add(subject_id)
            stats["subjects"] += 1

        for row in rooms:
            room_id = to_optional_str(row.get("room_id"))
            name = to_optional_str(row.get("name"))
            if not room_id or not name:
                stats["errors"] += 1
                continue
            conn.execute(
                "INSERT OR REPLACE INTO fitm_rooms (room_id, name) VALUES (?, ?);",
                (room_id, name),
            )
            room_ids.add(room_id)
            stats["rooms"] += 1

        for row in lesson_types:
            lesson_type_id = to_optional_str(row.get("lesson_type_id"))
            name = to_optional_str(row.get("name"))
            if not lesson_type_id or not name:
                stats["errors"] += 1
                continue
            conn.execute(
                "INSERT OR REPLACE INTO fitm_lesson_types (lesson_type_id, name) VALUES (?, ?);",
                (lesson_type_id, name),
            )
            lesson_type_ids.add(lesson_type_id)
            stats["lesson_types"] += 1

        for row in lessons:
            lesson_id = to_optional_str(row.get("lesson_id"))
            faculty_id = to_optional_str(row.get("faculty_id"))
            if not lesson_id or not faculty_id or faculty_id not in faculty_ids:
                stats["errors"] += 1
                continue

            teacher_id = to_optional_str(row.get("teacher_id"))
            subject_id = to_optional_str(row.get("subject_id"))
            room_id = to_optional_str(row.get("room_id"))
            lesson_type_id = to_optional_str(row.get("lesson_type_id"))
            group_id = to_optional_str(row.get("group_id"))

            if teacher_id and teacher_id not in teacher_ids:
                teacher_id = None
                stats["skipped_links"] += 1
            if subject_id and subject_id not in subject_ids:
                subject_id = None
                stats["skipped_links"] += 1
            if room_id and room_id not in room_ids:
                room_id = None
                stats["skipped_links"] += 1
            if lesson_type_id and lesson_type_id not in lesson_type_ids:
                lesson_type_id = None
                stats["skipped_links"] += 1
            if group_id and group_id not in group_ids:
                group_id = None
                stats["skipped_links"] += 1

            conn.execute(
                """
                INSERT OR REPLACE INTO fitm_lessons (
                    lesson_id, faculty_id, teacher_id, subject_id, room_id, lesson_type_id, group_id,
                    date, date_site, weekday, pair_no, time_text, time_start, time_end, raw_lesson, source_url
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    lesson_id,
                    faculty_id,
                    teacher_id,
                    subject_id,
                    room_id,
                    lesson_type_id,
                    group_id,
                    to_optional_str(row.get("date")),
                    to_optional_str(row.get("date_site")),
                    to_optional_str(row.get("weekday")),
                    to_optional_str(row.get("pair_no")),
                    to_optional_str(row.get("time_text")),
                    to_optional_str(row.get("time_start")),
                    to_optional_str(row.get("time_end")),
                    to_optional_str(row.get("raw_lesson")),
                    to_optional_str(row.get("source_url")),
                ),
            )
            lesson_ids.add(lesson_id)
            stats["lessons"] += 1

        # Resolve existing IDs from DB (important when --reset is not used).
        db_lesson_ids = {row["lesson_id"] for row in conn.execute("SELECT lesson_id FROM fitm_lessons;").fetchall()}
        db_teacher_ids = {row["teacher_id"] for row in conn.execute("SELECT teacher_id FROM fitm_teachers;").fetchall()}
        db_group_ids = {row["group_id"] for row in conn.execute("SELECT group_id FROM fitm_groups;").fetchall()}

        for row in lesson_teachers:
            lesson_teacher_id = to_optional_str(row.get("lesson_teacher_id"))
            lesson_id = to_optional_str(row.get("lesson_id"))
            teacher_id = to_optional_str(row.get("teacher_id"))
            if not lesson_teacher_id or not lesson_id or not teacher_id:
                stats["errors"] += 1
                continue
            if lesson_id not in db_lesson_ids or teacher_id not in db_teacher_ids:
                stats["skipped_links"] += 1
                continue
            conn.execute(
                "INSERT OR REPLACE INTO fitm_lesson_teachers (lesson_teacher_id, lesson_id, teacher_id) VALUES (?, ?, ?);",
                (lesson_teacher_id, lesson_id, teacher_id),
            )
            stats["lesson_teachers"] += 1

        for row in lesson_groups:
            lesson_group_id = to_optional_str(row.get("lesson_group_id"))
            lesson_id = to_optional_str(row.get("lesson_id"))
            group_id = to_optional_str(row.get("group_id"))
            if not lesson_group_id or not lesson_id or not group_id:
                stats["errors"] += 1
                continue
            if lesson_id not in db_lesson_ids or group_id not in db_group_ids:
                stats["skipped_links"] += 1
                continue
            conn.execute(
                "INSERT OR REPLACE INTO fitm_lesson_groups (lesson_group_id, lesson_id, group_id) VALUES (?, ?, ?);",
                (lesson_group_id, lesson_id, group_id),
            )
            stats["lesson_groups"] += 1

        meta = payload.get("meta", {})
        if isinstance(meta, dict):
            for key, value in meta.items():
                serialized = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else to_str(value)
                conn.execute(
                    "INSERT OR REPLACE INTO fitm_import_meta (key, value) VALUES (?, ?);",
                    (to_str(key), serialized),
                )
                stats["meta"] += 1

        statuses = payload.get("statuses")
        if isinstance(statuses, list):
            conn.execute(
                "INSERT OR REPLACE INTO fitm_import_meta (key, value) VALUES (?, ?);",
                ("statuses_count", str(len(statuses))),
            )
            stats["meta"] += 1

        conn.commit()

    print("\n=== FITM seed summary ===")
    print(f"Faculties: {stats['faculties']}")
    print(f"Teachers: {stats['teachers']}")
    print(f"Groups: {stats['groups']}")
    print(f"Subjects: {stats['subjects']}")
    print(f"Rooms: {stats['rooms']}")
    print(f"Lesson types: {stats['lesson_types']}")
    print(f"Lessons: {stats['lessons']}")
    print(f"Lesson-teacher links: {stats['lesson_teachers']}")
    print(f"Lesson-group links: {stats['lesson_groups']}")
    print(f"Meta rows: {stats['meta']}")
    print(f"Skipped broken links: {stats['skipped_links']}")
    print(f"Errors: {stats['errors']}")

    print("\n=== Current DB counts (FITM tables) ===")
    for table_name in [
        "fitm_faculties",
        "fitm_teachers",
        "fitm_groups",
        "fitm_subjects",
        "fitm_rooms",
        "fitm_lesson_types",
        "fitm_lessons",
        "fitm_lesson_teachers",
        "fitm_lesson_groups",
        "fitm_import_meta",
    ]:
        print(f"{table_name}: {get_db_table_count(table_name)}")

    return 1 if stats["errors"] > 0 else 0


def parse_args() -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(description="Schedule database seeder.")
    parser.add_argument(
        "--file",
        type=Path,
        default=Path("fitm_timetable_db.json"),
        help="Path to JSON file (default: fitm_timetable_db.json)",
    )
    parser.add_argument(
        "--format",
        choices=["auto", "legacy", "fitm_db"],
        default="auto",
        help="Input format: auto | legacy | fitm_db",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Clear target tables before import.",
    )
    return parser.parse_args()


def run_seeder(file_path: Path, selected_format: str, reset: bool) -> int:
    """Run seeding process and return process exit code."""
    init_db()
    payload = load_json_file(file_path)
    detected_format = detect_format(payload, selected_format)
    print(f"[INFO] Input file: {file_path}")
    print(f"[INFO] Detected format: {detected_format}")

    if detected_format == "legacy":
        return run_legacy_seed(payload=payload, reset=reset)
    if detected_format == "fitm_db":
        return run_fitm_seed(payload=payload, reset=reset)
    raise ValueError(f"Unsupported format: {detected_format}")


def main() -> int:
    """Entrypoint."""
    args = parse_args()
    return run_seeder(file_path=args.file, selected_format=args.format, reset=args.reset)


if __name__ == "__main__":
    raise SystemExit(main())
