import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


BASE_URL = "https://ps.vnu.edu.ua/cgi-bin/timetable.cgi"

FACULTY_ID = "1019"
FACULTY_NAME = "Факультет інформаційних технологій і математики"

COURSES = ["1", "2", "3", "4", "5", "6"]

START_DATE = "18.05.2026"
END_DATE = "31.05.2026"

OUTPUT_FILE = Path("fitm_timetable_db.json")

HEADLESS = False
SLEEP_AFTER_CLICK = 1500

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0 Safari/537.36"
    )
}

UKRAINIAN_PREFIXES = list("АБВГҐДЕЄЖЗИІЇЙКЛМНОПРСТУФХЦЧШЩЮЯ")
LATIN_PREFIXES = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
DIGIT_PREFIXES = list("0123456789")
PREFIXES = [""] + UKRAINIAN_PREFIXES + LATIN_PREFIXES + DIGIT_PREFIXES


def clean_text(value: Any) -> str:
    if value is None:
        return ""

    return re.sub(r"\s+", " ", str(value)).strip()


def normalize_key(value: Any) -> str:
    value = clean_text(value).lower()
    value = value.replace("`", "'")
    value = value.replace("’", "'")
    value = re.sub(r"[\"“”«».,;:()\[\]{}]", " ", value)
    value = re.sub(r"\s+", " ", value).strip()

    return value


def stable_id(prefix: str, *parts: Any) -> str:
    raw = "|".join(clean_text(x) for x in parts if clean_text(x))
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    return f"{prefix}_{digest}"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_date_for_site(value: str) -> str:
    value = clean_text(value)

    if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", value):
        return value

    if re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", value):
        return datetime.strptime(value, "%Y.%m.%d").strftime("%d.%m.%Y")

    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return datetime.strptime(value, "%Y-%m-%d").strftime("%d.%m.%Y")

    raise ValueError("Дата має бути 11.05.2026 або 2026.05.11 або 2026-05-11")


def normalize_site_date(value: str) -> str:
    value = clean_text(value)

    try:
        return datetime.strptime(value, "%d.%m.%Y").strftime("%Y-%m-%d")
    except ValueError:
        return value


def parse_time_range(value: str) -> Tuple[str, str]:
    value = clean_text(value).replace(".", ":")
    times = re.findall(r"\d{1,2}:\d{2}", value)

    if len(times) >= 2:
        return times[0], times[1]

    if len(times) == 1:
        return times[0], ""

    return "", ""


def decode_response(response: requests.Response) -> str:
    raw = response.content

    for enc in ["utf-8", "windows-1251", "cp1251", "koi8-u"]:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue

    return raw.decode("utf-8", errors="replace")


def parse_autocomplete_response(text: str) -> List[str]:
    text = clean_text(text)
    values = []

    try:
        data = json.loads(text)

        if isinstance(data, dict):
            suggestions = data.get("suggestions", [])
        elif isinstance(data, list):
            suggestions = data
        else:
            suggestions = []

        for item in suggestions:
            if isinstance(item, str):
                values.append(clean_text(item))

            elif isinstance(item, dict):
                value = (
                    item.get("value")
                    or item.get("name")
                    or item.get("label")
                    or item.get("text")
                    or item.get("title")
                    or ""
                )

                values.append(clean_text(value))

    except Exception:
        soup = BeautifulSoup(text, "lxml")

        for inp in soup.select("input[name='optionsRadios']"):
            value = clean_text(inp.get("value"))

            if value:
                values.append(value)

        for tag in soup.find_all(["td", "label", "li", "option"]):
            value = clean_text(tag.get_text(" ", strip=True))

            if value:
                values.append(value)

    values = [
        value
        for value in values
        if value
        and len(value) >= 2
        and not value.lower().startswith("оберіть")
        and "завантаження" not in value.lower()
    ]

    return values


def collect_teachers() -> List[Dict[str, Any]]:
    session = requests.Session()
    session.headers.update(HEADERS)

    result = {}

    for prefix in PREFIXES:
        payload_variants = [
            {
                "method": "get",
                "params": {
                    "n": "701",
                    "lev": "141",
                    "faculty": FACULTY_ID,
                    "query": prefix,
                },
            },
            {
                "method": "get",
                "params": {
                    "n": "701",
                    "lev": "141",
                    "faculty": FACULTY_ID,
                    "txt": prefix,
                },
            },
            {
                "method": "post",
                "data": {
                    "n": "701",
                    "lev": "141",
                    "faculty": FACULTY_ID,
                    "query": prefix,
                },
            },
            {
                "method": "post",
                "data": {
                    "n": "701",
                    "lev": "141",
                    "faculty": FACULTY_ID,
                    "txt": prefix,
                },
            },
        ]

        for variant in payload_variants:
            try:
                if variant["method"] == "get":
                    response = session.get(BASE_URL, params=variant["params"], timeout=30)
                else:
                    response = session.post(BASE_URL, data=variant["data"], timeout=30)

                response.raise_for_status()

                text = decode_response(response)

                for teacher_name in parse_autocomplete_response(text):
                    if len(teacher_name) < 5:
                        continue

                    teacher_id = stable_id("teacher", FACULTY_ID, teacher_name)

                    result[teacher_name] = {
                        "teacher_id": teacher_id,
                        "faculty_id": FACULTY_ID,
                        "name": teacher_name,
                    }

            except Exception:
                pass

        time.sleep(0.03)

    teachers = list(result.values())
    teachers.sort(key=lambda x: normalize_key(x["name"]))

    return teachers


def collect_groups() -> List[Dict[str, Any]]:
    session = requests.Session()
    session.headers.update(HEADERS)

    result = {}

    for course in COURSES:
        for prefix in PREFIXES:
            payload_variants = [
                {
                    "method": "get",
                    "params": {
                        "n": "701",
                        "lev": "142",
                        "faculty": FACULTY_ID,
                        "course": course,
                        "query": prefix,
                    },
                },
                {
                    "method": "get",
                    "params": {
                        "n": "701",
                        "lev": "142",
                        "faculty": FACULTY_ID,
                        "course": course,
                        "txt": prefix,
                    },
                },
                {
                    "method": "post",
                    "data": {
                        "n": "701",
                        "lev": "142",
                        "faculty": FACULTY_ID,
                        "course": course,
                        "query": prefix,
                    },
                },
                {
                    "method": "post",
                    "data": {
                        "n": "701",
                        "lev": "142",
                        "faculty": FACULTY_ID,
                        "course": course,
                        "txt": prefix,
                    },
                },
            ]

            for variant in payload_variants:
                try:
                    if variant["method"] == "get":
                        response = session.get(BASE_URL, params=variant["params"], timeout=30)
                    else:
                        response = session.post(BASE_URL, data=variant["data"], timeout=30)

                    response.raise_for_status()

                    text = decode_response(response)

                    for group_name in parse_autocomplete_response(text):
                        if len(group_name) < 2:
                            continue

                        group_id = stable_id("group", FACULTY_ID, group_name)

                        if group_name not in result:
                            result[group_name] = {
                                "group_id": group_id,
                                "faculty_id": FACULTY_ID,
                                "name": group_name,
                                "courses_found": [course],
                            }
                        else:
                            if course not in result[group_name]["courses_found"]:
                                result[group_name]["courses_found"].append(course)

                except Exception:
                    pass

            time.sleep(0.02)

    groups = list(result.values())
    groups.sort(key=lambda x: normalize_key(x["name"]))

    return groups


def build_group_index(groups: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    index = {}

    for group in groups:
        name = clean_text(group["name"])

        if not name:
            continue

        index[normalize_key(name)] = group

        compact = normalize_key(name.replace(" ", ""))

        if compact:
            index[compact] = group

    return index


def find_group_from_text(group_text: str, group_index: Dict[str, Dict[str, Any]]) -> Dict[str, Any] | None:
    group_text = clean_text(group_text)

    if not group_text:
        return None

    text_norm = normalize_key(group_text)
    text_compact = normalize_key(group_text.replace(" ", ""))

    if text_norm in group_index:
        return group_index[text_norm]

    if text_compact in group_index:
        return group_index[text_compact]

    for key, group in group_index.items():
        if key and key in text_norm:
            return group

    return None


def extract_lesson_fields(raw_lesson: str) -> Dict[str, str]:
    text = clean_text(raw_lesson)

    subject = text
    lesson_type = ""
    room = ""
    group_text = ""

    type_match = re.search(r"\(([^)]+)\)", text)

    if type_match:
        lesson_type = clean_text(type_match.group(1))

    room_match = re.search(
        r"(?:ауд\.?|аудиторія)\s*[:\-]?\s*([A-Za-zА-Яа-яІіЇїЄєҐґ0-9_./\\-]+)",
        text,
        flags=re.I,
    )

    if room_match:
        room = clean_text(room_match.group(1))

    subject = re.split(r"\s*\([^)]*\)", subject, maxsplit=1)[0]
    subject = re.split(
        r"\s+(?:ауд\.?|аудиторія)\s*",
        subject,
        maxsplit=1,
        flags=re.I,
    )[0]
    subject = clean_text(subject)

    if room_match:
        group_text = clean_text(text[room_match.end():].strip(" .,-;"))

    return {
        "subject": subject,
        "lesson_type": lesson_type,
        "room": room,
        "group_text": group_text,
    }


def parse_schedule_html(
    html: str,
    teacher: Dict[str, Any],
    source_url: str,
    group_index: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html, "lxml")
    lessons = []

    date_blocks = soup.select(".container .col-md-6.col-sm-6.col-xs-12")

    for block in date_blocks:
        h4 = block.find("h4")

        if not h4:
            continue

        h4_text = clean_text(h4.get_text(" ", strip=True))

        date_match = re.search(
            r"(\d{2}\.\d{2}\.\d{4})\s*([А-Яа-яІіЇїЄєҐґ'’]+)?",
            h4_text,
        )

        if not date_match:
            continue

        date_site = date_match.group(1)
        date_iso = normalize_site_date(date_site)
        weekday = clean_text(date_match.group(2) or "")

        table = block.find("table")

        if not table:
            continue

        for tr in table.find_all("tr"):
            cells = [
                clean_text(td.get_text(" ", strip=True))
                for td in tr.find_all("td")
            ]

            if len(cells) < 3:
                continue

            pair_no = clean_text(cells[0])
            time_text = clean_text(cells[1])
            raw_lesson = clean_text(cells[2])

            if not raw_lesson or raw_lesson in {"-", "—"}:
                continue

            fields = extract_lesson_fields(raw_lesson)
            time_start, time_end = parse_time_range(time_text)

            subject_id = stable_id("subject", FACULTY_ID, fields["subject"])
            room_id = stable_id("room", fields["room"]) if fields["room"] else ""
            lesson_type_id = stable_id("lesson_type", fields["lesson_type"]) if fields["lesson_type"] else ""

            matched_group = find_group_from_text(fields["group_text"], group_index)

            if matched_group:
                group_id = matched_group["group_id"]
                group_name = matched_group["name"]
            elif fields["group_text"]:
                group_id = stable_id("group", FACULTY_ID, fields["group_text"])
                group_name = fields["group_text"]
            else:
                group_id = ""
                group_name = ""

            lesson_id = stable_id(
                "lesson",
                FACULTY_ID,
                teacher["teacher_id"],
                date_iso,
                pair_no,
                time_text,
                raw_lesson,
            )

            lessons.append(
                {
                    "lesson_id": lesson_id,
                    "faculty_id": FACULTY_ID,
                    "teacher_id": teacher["teacher_id"],
                    "subject_id": subject_id,
                    "room_id": room_id,
                    "lesson_type_id": lesson_type_id,
                    "group_id": group_id,
                    "group_name_from_lesson": group_name,
                    "group_text_raw": fields["group_text"],
                    "date": date_iso,
                    "date_site": date_site,
                    "weekday": weekday,
                    "pair_no": pair_no,
                    "time_text": time_text,
                    "time_start": time_start,
                    "time_end": time_end,
                    "raw_lesson": raw_lesson,
                    "source_url": source_url,
                }
            )

    return lessons


def fill_and_submit(page, teacher_name: str) -> str:
    page.goto(BASE_URL, wait_until="networkidle", timeout=60000)

    page.locator("#faculty").select_option(FACULTY_ID)
    page.wait_for_timeout(300)

    page.locator("#course").select_option("0")
    page.wait_for_timeout(300)

    page.locator("#teacher").fill("")
    page.locator("#teacher").type(teacher_name, delay=20)

    page.locator("#group").fill("")

    start_date = normalize_date_for_site(START_DATE)
    end_date = normalize_date_for_site(END_DATE)

    page.evaluate(
        """
        ([startDate, endDate]) => {
            const sdate = document.querySelector("#sdate");
            const edate = document.querySelector("#edate");

            sdate.value = startDate;
            edate.value = endDate;

            sdate.dispatchEvent(new Event("input", { bubbles: true }));
            sdate.dispatchEvent(new Event("change", { bubbles: true }));

            edate.dispatchEvent(new Event("input", { bubbles: true }));
            edate.dispatchEvent(new Event("change", { bubbles: true }));
        }
        """,
        [start_date, end_date],
    )

    page.wait_for_timeout(300)

    real_sdate = page.locator("#sdate").input_value()
    real_edate = page.locator("#edate").input_value()

    print(f"DATE CHECK: з {real_sdate} по {real_edate}")

    page.locator("button[type='submit']").click()

    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        page.wait_for_timeout(SLEEP_AFTER_CLICK)

    return page.content()


def build_tables(
    teachers: List[Dict[str, Any]],
    groups: List[Dict[str, Any]],
    lessons: List[Dict[str, Any]],
) -> Dict[str, Any]:
    subjects = {}
    rooms = {}
    lesson_types = {}
    groups_map = {group["group_id"]: group for group in groups}
    lesson_teachers = {}
    lesson_groups = {}
    clean_lessons = {}

    for lesson in lessons:
        fields = extract_lesson_fields(lesson["raw_lesson"])

        if lesson["subject_id"]:
            subjects[lesson["subject_id"]] = {
                "subject_id": lesson["subject_id"],
                "faculty_id": FACULTY_ID,
                "name": fields["subject"],
            }

        if lesson["room_id"]:
            rooms[lesson["room_id"]] = {
                "room_id": lesson["room_id"],
                "name": fields["room"],
            }

        if lesson["lesson_type_id"]:
            lesson_types[lesson["lesson_type_id"]] = {
                "lesson_type_id": lesson["lesson_type_id"],
                "name": fields["lesson_type"],
            }

        if lesson["group_id"]:
            if lesson["group_id"] not in groups_map:
                groups_map[lesson["group_id"]] = {
                    "group_id": lesson["group_id"],
                    "faculty_id": FACULTY_ID,
                    "name": lesson["group_name_from_lesson"] or lesson["group_text_raw"],
                    "courses_found": [],
                }

            lesson_group_id = stable_id(
                "lesson_group",
                lesson["lesson_id"],
                lesson["group_id"],
            )

            lesson_groups[lesson_group_id] = {
                "lesson_group_id": lesson_group_id,
                "lesson_id": lesson["lesson_id"],
                "group_id": lesson["group_id"],
            }

        lesson_teacher_id = stable_id(
            "lesson_teacher",
            lesson["lesson_id"],
            lesson["teacher_id"],
        )

        lesson_teachers[lesson_teacher_id] = {
            "lesson_teacher_id": lesson_teacher_id,
            "lesson_id": lesson["lesson_id"],
            "teacher_id": lesson["teacher_id"],
        }

        clean_lesson = dict(lesson)
        clean_lesson.pop("group_name_from_lesson", None)
        clean_lesson.pop("group_text_raw", None)

        clean_lessons[clean_lesson["lesson_id"]] = clean_lesson

    return {
        "faculties": [
            {
                "faculty_id": FACULTY_ID,
                "name": FACULTY_NAME,
            }
        ],
        "teachers": teachers,
        "groups": list(groups_map.values()),
        "subjects": list(subjects.values()),
        "rooms": list(rooms.values()),
        "lesson_types": list(lesson_types.values()),
        "lessons": list(clean_lessons.values()),
        "lesson_teachers": list(lesson_teachers.values()),
        "lesson_groups": list(lesson_groups.values()),
    }


def main() -> None:
    print("1/3 Паршу викладачів факультету...")
    teachers = collect_teachers()
    print(f"Знайдено викладачів: {len(teachers)}")

    print("2/3 Паршу групи факультету...")
    groups = collect_groups()
    print(f"Знайдено груп: {len(groups)}")

    group_index = build_group_index(groups)

    print("3/3 Відкриваю браузер і паршу розклад кожного викладача без перебору курсів...")

    all_lessons = []
    statuses = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=HEADLESS)
        page = browser.new_page(viewport={"width": 1400, "height": 900})

        total = len(teachers)

        for index, teacher in enumerate(teachers, start=1):
            print(f"[{index}/{total}] {teacher['name']}")

            try:
                html = fill_and_submit(page, teacher["name"])

                lessons = parse_schedule_html(
                    html=html,
                    teacher=teacher,
                    source_url=page.url,
                    group_index=group_index,
                )

                all_lessons.extend(lessons)

                statuses.append(
                    {
                        "teacher_id": teacher["teacher_id"],
                        "teacher_name": teacher["name"],
                        "lessons_count": len(lessons),
                        "ok": len(lessons) > 0,
                        "url": page.url,
                    }
                )

            except Exception as error:
                statuses.append(
                    {
                        "teacher_id": teacher["teacher_id"],
                        "teacher_name": teacher["name"],
                        "lessons_count": 0,
                        "ok": False,
                        "error": str(error),
                    }
                )

        browser.close()

    tables = build_tables(
        teachers=teachers,
        groups=groups,
        lessons=all_lessons,
    )

    result = {
        "meta": {
            "source": BASE_URL,
            "generated_at": now_iso(),
            "faculty_id": FACULTY_ID,
            "faculty_name": FACULTY_NAME,
            "period": {
                "start": normalize_date_for_site(START_DATE),
                "end": normalize_date_for_site(END_DATE),
            },
            "mode": "faculty_teachers_schedules_without_course_loop",
            "stats": {
                "faculties": len(tables["faculties"]),
                "teachers": len(tables["teachers"]),
                "groups": len(tables["groups"]),
                "subjects": len(tables["subjects"]),
                "rooms": len(tables["rooms"]),
                "lesson_types": len(tables["lesson_types"]),
                "lessons": len(tables["lessons"]),
                "lesson_teachers": len(tables["lesson_teachers"]),
                "lesson_groups": len(tables["lesson_groups"]),
            },
        },
        "tables": tables,
        "statuses": statuses,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)

    print(f"\nГотово: {OUTPUT_FILE}")
    print(json.dumps(result["meta"]["stats"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()