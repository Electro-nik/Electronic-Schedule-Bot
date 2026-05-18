"""Handlers for Electronic Schedule Bot."""

from __future__ import annotations

import logging
import re
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from config import ADMIN_ID, TIMEZONE
from database import (
    add_lesson,
    clear_fitm_user_preference,
    delete_lesson,
    get_all_lessons,
    get_fitm_faculties,
    get_fitm_groups_by_faculty,
    get_fitm_lessons_by_group,
    get_fitm_lessons_by_teacher,
    get_fitm_teachers_by_faculty,
    get_fitm_user_preference,
    get_lesson_by_id,
    get_lessons_by_day,
    search_lessons_by_subject,
    upsert_fitm_user_preference,
    update_lesson,
)

logger = logging.getLogger(__name__)

DAY_NAMES_UA = [
    "Понеділок",
    "Вівторок",
    "Середа",
    "Четвер",
    "П'ятниця",
    "Субота",
    "Неділя",
]

DAY_INPUT_MAP = {
    "1": 0,
    "понеділок": 0,
    "пн": 0,
    "monday": 0,
    "2": 1,
    "вівторок": 1,
    "второк": 1,
    "вт": 1,
    "tuesday": 1,
    "3": 2,
    "середа": 2,
    "ср": 2,
    "wednesday": 2,
    "4": 3,
    "четвер": 3,
    "чт": 3,
    "thursday": 3,
    "5": 4,
    "п'ятниця": 4,
    "пятниця": 4,
    "пт": 4,
    "friday": 4,
    "6": 5,
    "субота": 5,
    "сб": 5,
    "saturday": 5,
    "7": 6,
    "неділя": 6,
    "нд": 6,
    "sunday": 6,
}

(
    ADD_DAY,
    ADD_NUMBER,
    ADD_START,
    ADD_END,
    ADD_SUBJECT,
    ADD_TEACHER,
    ADD_CLASSROOM,
    EDIT_ID,
    EDIT_ACTION,
    EDIT_INPUT,
    DELETE_ID,
    FITM_ENTITY_INPUT,
) = range(12)

EDIT_SESSION_KEY = "edit_session"

EDITABLE_FIELDS = [
    {
        "key": "day_of_week",
        "label": "День тижня",
        "input_prompt": "Введіть 1-7 або назву дня (наприклад: понеділок).",
    },
    {
        "key": "lesson_number",
        "label": "Номер пари",
        "input_prompt": "Введіть додатнє ціле число, наприклад 3.",
    },
    {
        "key": "start_time",
        "label": "Час початку",
        "input_prompt": "Введіть час у форматі HH:MM, наприклад 08:30.",
    },
    {
        "key": "end_time",
        "label": "Час завершення",
        "input_prompt": "Введіть час у форматі HH:MM, наприклад 09:50.",
    },
    {
        "key": "subject_name",
        "label": "Назва предмета",
        "input_prompt": "Введіть нову назву предмета.",
    },
    {
        "key": "teacher_name",
        "label": "Викладач",
        "input_prompt": "Введіть ім'я викладача.",
    },
    {
        "key": "classroom",
        "label": "Аудиторія/посилання",
        "input_prompt": "Введіть аудиторію або онлайн-посилання.",
    },
]

FITM_FLOW_KEY = "fitm_flow"
FITM_DEFAULT_FACULTY_ID = "1019"
FITM_PAGE_SIZE = 10

BTN_VIEW_SCHEDULE = "📅 Переглянути розклад"
BTN_SELECT_FACULTY = "🎓 Обрати факультет"
BTN_SELECT_TEACHER = "👨‍🏫 Обрати викладача"
BTN_SELECT_GROUP = "👥 Обрати групу"
BTN_MY_SELECTION = "⚙️ Мій вибір"
BTN_HELP = "ℹ️ Допомога"

MAIN_MENU_BUTTONS = {
    BTN_VIEW_SCHEDULE,
    BTN_SELECT_FACULTY,
    BTN_SELECT_TEACHER,
    BTN_SELECT_GROUP,
    BTN_MY_SELECTION,
    BTN_HELP,
}
MAIN_MENU_REGEX = (
    r"^(📅 Переглянути розклад|🎓 Обрати факультет|👨‍🏫 Обрати викладача|👥 Обрати групу|⚙️ Мій вибір|ℹ️ Допомога)$"
)
FITM_MENU_ENTRY_REGEX = (
    r"^(📅 Переглянути розклад|🎓 Обрати факультет|👨‍🏫 Обрати викладача|👥 Обрати групу|⚙️ Мій вибір)$"
)
HELP_MENU_REGEX = r"^ℹ️ Допомога$"


def is_admin(user_id: Optional[int]) -> bool:
    """Check whether user has administrator access."""
    return bool(user_id and user_id == ADMIN_ID)


def normalize_day_text(value: str) -> str:
    """Normalize text for day parsing."""
    return value.strip().lower().replace("’", "'").replace("ʼ", "'")


def parse_day_input(value: str) -> Optional[int]:
    """Parse day input into weekday index (0 = Monday)."""
    return DAY_INPUT_MAP.get(normalize_day_text(value))


def is_valid_time(value: str) -> bool:
    """Validate HH:MM time format."""
    if not re.fullmatch(r"\d{2}:\d{2}", value.strip()):
        return False
    hour_str, minute_str = value.split(":")
    hour = int(hour_str)
    minute = int(minute_str)
    return 0 <= hour <= 23 and 0 <= minute <= 59


def time_to_minutes(value: str) -> int:
    """Convert HH:MM time to minutes."""
    hour_str, minute_str = value.split(":")
    return int(hour_str) * 60 + int(minute_str)


def get_now() -> datetime:
    """Return current datetime in configured timezone."""
    try:
        return datetime.now(ZoneInfo(TIMEZONE))
    except ZoneInfoNotFoundError:
        logger.warning("Timezone '%s' not found. Falling back to local time.", TIMEZONE)
        return datetime.now()


def format_lesson(lesson: Dict[str, Any], include_id: bool = False) -> str:
    """Format one lesson for readable output."""
    lines = []
    if include_id:
        lines.append(f"ID: {lesson['id']}")
    lines.extend(
        [
            f"{lesson['lesson_number']}. {lesson['start_time']} - {lesson['end_time']}",
            f"Предмет: {lesson['subject_name']}",
            f"Викладач: {lesson['teacher_name']}",
            f"Місце/посилання: {lesson['classroom']}",
        ]
    )
    return "\n".join(lines)


def format_day_schedule(
    day_index: int, lessons: List[Dict[str, Any]], include_id: bool = False
) -> str:
    """Format schedule for a single day."""
    header = f"📅 {DAY_NAMES_UA[day_index]}"
    if not lessons:
        return f"{header}\nНа цей день пар поки немає."

    blocks = [header]
    for lesson in lessons:
        blocks.append(format_lesson(lesson, include_id=include_id))
    return "\n\n".join(blocks)


def format_week_schedule(include_id: bool = False) -> str:
    """Format full week schedule grouped by weekdays."""
    all_lessons = get_all_lessons()
    lessons_by_day: Dict[int, List[Dict[str, Any]]] = {i: [] for i in range(7)}
    for lesson in all_lessons:
        lessons_by_day[lesson["day_of_week"]].append(lesson)

    parts = ["🗓 Повний розклад на тиждень:"]
    for day_index in range(7):
        parts.append(format_day_schedule(day_index, lessons_by_day[day_index], include_id))
    return "\n\n".join(parts)


def build_day_keyboard() -> InlineKeyboardMarkup:
    """Create inline keyboard for day selection."""
    keyboard = [
        [
            InlineKeyboardButton(DAY_NAMES_UA[0], callback_data="day_0"),
            InlineKeyboardButton(DAY_NAMES_UA[1], callback_data="day_1"),
        ],
        [
            InlineKeyboardButton(DAY_NAMES_UA[2], callback_data="day_2"),
            InlineKeyboardButton(DAY_NAMES_UA[3], callback_data="day_3"),
        ],
        [
            InlineKeyboardButton(DAY_NAMES_UA[4], callback_data="day_4"),
            InlineKeyboardButton(DAY_NAMES_UA[5], callback_data="day_5"),
        ],
        [InlineKeyboardButton(DAY_NAMES_UA[6], callback_data="day_6")],
        [InlineKeyboardButton("Закрити", callback_data="day_close")],
    ]
    return InlineKeyboardMarkup(keyboard)


def build_edit_choice_keyboard() -> InlineKeyboardMarkup:
    """Create keyboard for per-field edit action."""
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Залишити поточне", callback_data="edit_keep")],
            [InlineKeyboardButton("Ввести нове", callback_data="edit_new")],
            [InlineKeyboardButton("Скасувати", callback_data="edit_cancel")],
        ]
    )


def build_edit_confirm_keyboard() -> InlineKeyboardMarkup:
    """Create keyboard for final edit confirmation."""
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Зберегти", callback_data="edit_save")],
            [InlineKeyboardButton("Скасувати", callback_data="edit_cancel")],
        ]
    )


def get_edit_session(context: ContextTypes.DEFAULT_TYPE) -> Optional[Dict[str, Any]]:
    """Return edit session object from context."""
    return context.user_data.get(EDIT_SESSION_KEY)


def clear_edit_session(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Clear edit session from context."""
    context.user_data.pop(EDIT_SESSION_KEY, None)


def format_field_value(field_key: str, value: Any) -> str:
    """Format a field value for admin edit prompts."""
    if field_key == "day_of_week":
        day_index = int(value)
        if 0 <= day_index <= 6:
            return DAY_NAMES_UA[day_index]
    return str(value)


def validate_lesson_payload(lesson: Dict[str, Any]) -> Optional[str]:
    """Validate full lesson payload. Return error text or None."""
    if not 0 <= int(lesson["day_of_week"]) <= 6:
        return "Некоректний день тижня."
    if int(lesson["lesson_number"]) <= 0:
        return "Номер пари має бути додатнім."
    if not is_valid_time(str(lesson["start_time"])) or not is_valid_time(str(lesson["end_time"])):
        return "Час має бути у форматі HH:MM."
    if time_to_minutes(str(lesson["end_time"])) <= time_to_minutes(str(lesson["start_time"])):
        return "Час завершення має бути пізніше за час початку."
    if not str(lesson["subject_name"]).strip():
        return "Назва предмета не може бути порожньою."
    if not str(lesson["teacher_name"]).strip():
        return "Ім'я викладача не може бути порожнім."
    if not str(lesson["classroom"]).strip():
        return "Поле аудиторії/посилання не може бути порожнім."
    return None


def get_current_day_free_windows(lessons: List[Dict[str, Any]]) -> List[str]:
    """Return free windows between today's lessons."""
    if len(lessons) < 2:
        return []

    ordered = sorted(lessons, key=lambda item: time_to_minutes(item["start_time"]))
    free_windows: List[str] = []
    for previous, following in zip(ordered, ordered[1:]):
        previous_end = time_to_minutes(previous["end_time"])
        next_start = time_to_minutes(following["start_time"])
        if next_start > previous_end:
            free_windows.append(f"{previous['end_time']} - {following['start_time']}")
    return free_windows


def build_main_menu_keyboard() -> ReplyKeyboardMarkup:
    """Return persistent main menu keyboard."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(BTN_VIEW_SCHEDULE)],
            [KeyboardButton(BTN_SELECT_FACULTY), KeyboardButton(BTN_MY_SELECTION)],
            [KeyboardButton(BTN_SELECT_TEACHER), KeyboardButton(BTN_SELECT_GROUP)],
            [KeyboardButton(BTN_HELP)],
        ],
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=True,
        input_field_placeholder="Оберіть дію з меню нижче",
    )


def get_effective_user_id(update: Update) -> Optional[int]:
    """Extract Telegram user id from update."""
    return update.effective_user.id if update.effective_user else None


def get_preference_safe(user_id: Optional[int]) -> Optional[Dict[str, Any]]:
    """Load saved user preference with safe fallback."""
    if not user_id:
        return None
    try:
        return get_fitm_user_preference(user_id)
    except Exception:
        logger.exception("Failed to load FITM user preference for user_id=%s", user_id)
        return None


def save_preference_safe(
    user_id: Optional[int],
    faculty_id: Optional[str],
    faculty_name: Optional[str],
    mode: Optional[str],
    teacher_id: Optional[str],
    teacher_name: Optional[str],
    group_id: Optional[str],
    group_name: Optional[str],
) -> bool:
    """Persist user preference safely. Returns success flag."""
    if not user_id:
        return False
    faculty_id = str(faculty_id).strip() if faculty_id is not None else None
    faculty_name = str(faculty_name).strip() if faculty_name is not None else None
    mode = str(mode).strip() if mode is not None else None
    teacher_id = str(teacher_id).strip() if teacher_id is not None else None
    teacher_name = str(teacher_name).strip() if teacher_name is not None else None
    group_id = str(group_id).strip() if group_id is not None else None
    group_name = str(group_name).strip() if group_name is not None else None

    if not faculty_id:
        faculty_id = None
    if not faculty_name:
        faculty_name = None
    if mode not in {"teacher", "group"}:
        mode = None
    if not teacher_id:
        teacher_id = None
    if not teacher_name:
        teacher_name = None
    if not group_id:
        group_id = None
    if not group_name:
        group_name = None

    try:
        upsert_fitm_user_preference(
            user_id=user_id,
            faculty_id=faculty_id,
            faculty_name=faculty_name,
            mode=mode,
            teacher_id=teacher_id,
            teacher_name=teacher_name,
            group_id=group_id,
            group_name=group_name,
        )
        return True
    except Exception:
        logger.exception("Failed to save FITM user preference for user_id=%s", user_id)
        return False


def clear_preference_safe(user_id: Optional[int]) -> bool:
    """Clear saved user preference safely."""
    if not user_id:
        return False
    try:
        return clear_fitm_user_preference(user_id)
    except Exception:
        logger.exception("Failed to clear FITM user preference for user_id=%s", user_id)
        return False


def get_selected_entity_from_preference(pref: Optional[Dict[str, Any]]) -> Tuple[Optional[str], Optional[str]]:
    """Return selected entity mode and id from saved preference."""
    if not pref:
        return None, None
    mode = str(pref.get("mode") or "")
    if mode == "teacher" and pref.get("teacher_id"):
        return "teacher", str(pref.get("teacher_id"))
    if mode == "group" and pref.get("group_id"):
        return "group", str(pref.get("group_id"))
    return None, None


def has_saved_selection(pref: Optional[Dict[str, Any]]) -> bool:
    """Check whether preference has a selected teacher/group."""
    mode, entity_id = get_selected_entity_from_preference(pref)
    return bool(mode and entity_id)


def apply_preference_to_flow(flow: Dict[str, Any], pref: Optional[Dict[str, Any]]) -> None:
    """Copy saved preference values into in-memory FITM flow state."""
    if not pref:
        return
    flow["faculty_id"] = pref.get("faculty_id") or flow.get("faculty_id")
    flow["faculty_name"] = pref.get("faculty_name") or flow.get("faculty_name")
    flow["mode"] = pref.get("mode") or flow.get("mode")
    flow["selected_teacher_id"] = pref.get("teacher_id")
    flow["selected_teacher_name"] = pref.get("teacher_name")
    flow["selected_group_id"] = pref.get("group_id")
    flow["selected_group_name"] = pref.get("group_name")


def get_flow_selected_label(flow: Dict[str, Any]) -> str:
    """Return currently selected teacher/group for display."""
    mode = str(flow.get("mode") or "")
    if mode == "teacher":
        return normalize_display_text(flow.get("selected_teacher_name", "")) or "не обрано"
    if mode == "group":
        return normalize_display_text(flow.get("selected_group_name", "")) or "не обрано"
    return "не обрано"


def format_preference_summary(pref: Optional[Dict[str, Any]]) -> str:
    """Format compact user selection summary."""
    if not pref:
        return "Факультет: не обрано\nРежим: не обрано\nОбрано: не обрано"

    faculty_name = normalize_display_text(pref.get("faculty_name", "")) or "не обрано"
    mode = str(pref.get("mode") or "")
    if mode == "teacher":
        mode_label = "Викладач"
        selected_name = normalize_display_text(pref.get("teacher_name", "")) or "не обрано"
    elif mode == "group":
        mode_label = "Група"
        selected_name = normalize_display_text(pref.get("group_name", "")) or "не обрано"
    else:
        mode_label = "не обрано"
        selected_name = "не обрано"

    return "\n".join(
        [
            f"Факультет: {faculty_name}",
            f"Режим: {mode_label}",
            f"Обрано: {selected_name}",
        ]
    )


def build_my_selection_keyboard(pref: Optional[Dict[str, Any]]) -> InlineKeyboardMarkup:
    """Build inline keyboard for user selection actions."""
    mode, _ = get_selected_entity_from_preference(pref)
    rows: List[List[InlineKeyboardButton]] = []
    if mode:
        rows.append([InlineKeyboardButton("📅 Показати розклад", callback_data="fitm_my_show")])
    rows.append(
        [
            InlineKeyboardButton("👨‍🏫 Обрати викладача", callback_data="fitm_mode_teacher"),
            InlineKeyboardButton("👥 Обрати групу", callback_data="fitm_mode_group"),
        ]
    )
    rows.append([InlineKeyboardButton("🎓 Змінити факультет", callback_data="fitm_change_faculty")])
    if mode:
        rows.append([InlineKeyboardButton("🧹 Очистити вибір", callback_data="fitm_pref_clear")])
    rows.append([InlineKeyboardButton("❌ Закрити", callback_data="fitm_close")])
    return InlineKeyboardMarkup(rows)


def mojibake_score(value: str) -> int:
    """Return a rough score for mojibake-like text."""
    markers = ("Р", "С", "вЂ", "Ѓ", "‚", "„", "…", "†", "‡", "‰")
    return sum(value.count(marker) for marker in markers)


def normalize_display_text(value: Any) -> str:
    """Decode common cp1251/utf-8 mojibake if conversion is clearly better."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        candidate = text.encode("cp1251").decode("utf-8")
    except UnicodeError:
        return text
    if mojibake_score(candidate) < mojibake_score(text):
        return candidate
    return text


def normalize_search_text(value: str) -> str:
    """Normalize text for case-insensitive search."""
    return normalize_display_text(value).casefold().strip()


def trim_text(value: str, max_len: int = 52) -> str:
    """Trim long strings for inline button labels."""
    if len(value) <= max_len:
        return value
    return value[: max_len - 1].rstrip() + "…"


def clear_fitm_flow(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Remove FITM flow state from user context."""
    context.user_data.pop(FITM_FLOW_KEY, None)


def get_fitm_flow(context: ContextTypes.DEFAULT_TYPE) -> Dict[str, Any]:
    """Get FITM flow state, creating defaults when missing."""
    flow = context.user_data.setdefault(FITM_FLOW_KEY, {})
    flow.setdefault("faculty_id", None)
    flow.setdefault("faculty_name", None)
    flow.setdefault("mode", None)
    flow.setdefault("query", "")
    flow.setdefault("faculty_page", 0)
    flow.setdefault("entity_page", 0)
    flow.setdefault("selected_teacher_id", None)
    flow.setdefault("selected_teacher_name", None)
    flow.setdefault("selected_group_id", None)
    flow.setdefault("selected_group_name", None)
    return flow


def get_fitm_mode_label(mode: Optional[str]) -> str:
    """Readable label for search mode."""
    if mode == "teacher":
        return "Викладачі"
    if mode == "group":
        return "Групи"
    return "Не обрано"


def get_fitm_entity_label(entity: Dict[str, Any], mode: str) -> str:
    """Format entity label for inline keyboard."""
    name = normalize_display_text(entity.get("name", ""))
    prefix = "👨‍🏫" if mode == "teacher" else "👥"
    return f"{prefix} {trim_text(name)}"


def paginate_rows(
    rows: List[Dict[str, Any]], page: int, page_size: int = FITM_PAGE_SIZE
) -> Tuple[List[Dict[str, Any]], int, int]:
    """Return paginated rows with normalized page and total pages."""
    if not rows:
        return [], 0, 1
    total_pages = max(1, (len(rows) + page_size - 1) // page_size)
    safe_page = max(0, min(page, total_pages - 1))
    start = safe_page * page_size
    end = start + page_size
    return rows[start:end], safe_page, total_pages


def build_fitm_faculty_keyboard(
    faculties: List[Dict[str, Any]], selected_id: Optional[str], page: int
) -> InlineKeyboardMarkup:
    """Build paginated faculty selection keyboard."""
    rows, safe_page, total_pages = paginate_rows(faculties, page)
    keyboard: List[List[InlineKeyboardButton]] = []

    for faculty in rows:
        faculty_id = str(faculty["faculty_id"])
        name = normalize_display_text(faculty.get("name", ""))
        selected = "✅ " if faculty_id == selected_id else ""
        keyboard.append(
            [
                InlineKeyboardButton(
                    f"{selected}{trim_text(name)}", callback_data=f"fitm_fac_{faculty_id}"
                )
            ]
        )

    nav_row: List[InlineKeyboardButton] = []
    if safe_page > 0:
        nav_row.append(InlineKeyboardButton("⬅️", callback_data="fitm_fac_prev"))
    nav_row.append(
        InlineKeyboardButton(
            f"{safe_page + 1}/{total_pages}", callback_data="fitm_fac_page"
        )
    )
    if safe_page + 1 < total_pages:
        nav_row.append(InlineKeyboardButton("➡️", callback_data="fitm_fac_next"))
    keyboard.append(nav_row)

    keyboard.append([InlineKeyboardButton("⬅️ Назад", callback_data="fitm_back_mode")])
    keyboard.append([InlineKeyboardButton("❌ Закрити", callback_data="fitm_close")])
    return InlineKeyboardMarkup(keyboard)


def build_fitm_mode_keyboard() -> InlineKeyboardMarkup:
    """Build mode selection keyboard."""
    keyboard = [
        [
            InlineKeyboardButton("👨‍🏫 Викладач", callback_data="fitm_mode_teacher"),
            InlineKeyboardButton("👥 Група", callback_data="fitm_mode_group"),
        ],
        [InlineKeyboardButton("⚙️ Мій вибір", callback_data="fitm_my_panel")],
        [InlineKeyboardButton("🏛 Змінити факультет", callback_data="fitm_change_faculty")],
        [InlineKeyboardButton("❌ Закрити", callback_data="fitm_close")],
    ]
    return InlineKeyboardMarkup(keyboard)


def get_fitm_entities_for_mode(faculty_id: str, mode: str) -> List[Dict[str, Any]]:
    """Load entities for selected faculty and mode."""
    if mode == "teacher":
        return get_fitm_teachers_by_faculty(faculty_id)
    return get_fitm_groups_by_faculty(faculty_id)


def filter_fitm_entities(
    entities: List[Dict[str, Any]], query: str
) -> List[Dict[str, Any]]:
    """Filter entities by case-insensitive text query."""
    normalized_query = normalize_search_text(query)
    if not normalized_query:
        return entities

    return [
        entity
        for entity in entities
        if normalized_query in normalize_search_text(str(entity.get("name", "")))
    ]


def build_fitm_entity_keyboard(
    entities: List[Dict[str, Any]], mode: str, page: int
) -> InlineKeyboardMarkup:
    """Build paginated entity list keyboard."""
    rows, safe_page, total_pages = paginate_rows(entities, page)
    keyboard: List[List[InlineKeyboardButton]] = []

    for entity in rows:
        entity_id_key = "teacher_id" if mode == "teacher" else "group_id"
        entity_id = str(entity.get(entity_id_key, ""))
        if not entity_id:
            continue
        keyboard.append(
            [
                InlineKeyboardButton(
                    get_fitm_entity_label(entity, mode),
                    callback_data=f"fitm_pick_{mode}_{entity_id}",
                )
            ]
        )

    nav_row: List[InlineKeyboardButton] = []
    if safe_page > 0:
        nav_row.append(InlineKeyboardButton("⬅️", callback_data="fitm_ent_prev"))
    nav_row.append(
        InlineKeyboardButton(
            f"{safe_page + 1}/{total_pages}", callback_data="fitm_ent_page"
        )
    )
    if safe_page + 1 < total_pages:
        nav_row.append(InlineKeyboardButton("➡️", callback_data="fitm_ent_next"))
    keyboard.append(nav_row)

    keyboard.append(
        [
            InlineKeyboardButton("🔄 Скинути пошук", callback_data="fitm_reset_query"),
            InlineKeyboardButton("🎛 Режим", callback_data="fitm_back_mode"),
        ]
    )
    keyboard.append([InlineKeyboardButton("⚙️ Мій вибір", callback_data="fitm_my_panel")])
    keyboard.append([InlineKeyboardButton("🏛 Факультет", callback_data="fitm_change_faculty")])
    keyboard.append([InlineKeyboardButton("❌ Закрити", callback_data="fitm_close")])
    return InlineKeyboardMarkup(keyboard)


def format_fitm_lesson_card(lesson: Dict[str, Any]) -> str:
    """Format one FITM lesson as readable card."""
    pair_no = normalize_display_text(lesson.get("pair_no", "")) or "?"
    time_start = normalize_display_text(lesson.get("time_start", "")) or "--:--"
    time_end = normalize_display_text(lesson.get("time_end", "")) or "--:--"
    subject = normalize_display_text(lesson.get("subject_name", "")) or "—"
    lesson_type = normalize_display_text(lesson.get("lesson_type_name", "")) or "—"
    teacher = normalize_display_text(lesson.get("teacher_name", "")) or "—"
    room = normalize_display_text(lesson.get("room_name", "")) or "—"
    groups_raw = normalize_display_text(lesson.get("group_names", ""))
    group_names = ", ".join(
        normalize_display_text(item.strip())
        for item in groups_raw.split(",")
        if item.strip()
    )
    if not group_names:
        group_names = "—"

    return "\n".join(
        [
            f"{pair_no}. {time_start} - {time_end}",
            f"Предмет: {subject}",
            f"Тип: {lesson_type}",
            f"Викладач: {teacher}",
            f"Групи: {group_names}",
            f"Аудиторія: {room}",
        ]
    )


def format_fitm_lessons_grouped(
    lessons: List[Dict[str, Any]], entity_name: str, mode: str
) -> str:
    """Format FITM schedule grouped by date/day."""
    if not lessons:
        if mode == "teacher":
            return f"Для викладача «{entity_name}» пар не знайдено."
        return f"Для групи «{entity_name}» пар не знайдено."

    label = "викладача" if mode == "teacher" else "групи"
    lines = [f"Розклад для {label}: {entity_name}", ""]
    current_key: Tuple[str, str] = ("", "")

    for lesson in lessons:
        date_site = normalize_display_text(lesson.get("date_site", "")) or normalize_display_text(
            lesson.get("date", "")
        )
        weekday = normalize_display_text(lesson.get("weekday", ""))
        key = (date_site, weekday)
        if key != current_key:
            if current_key != ("", ""):
                lines.append("")
            header = f"📅 {date_site}"
            if weekday:
                header += f" ({weekday})"
            lines.append(header)
            current_key = key

        lines.append(format_fitm_lesson_card(lesson))
        lines.append("")

    if lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def build_fitm_entity_prompt(flow: Dict[str, Any], total: int) -> str:
    """Create prompt text for entity search/selection step."""
    faculty_name = normalize_display_text(flow.get("faculty_name", "")) or "не обрано"
    mode_label = get_fitm_mode_label(flow.get("mode"))
    selected_label = get_flow_selected_label(flow)
    query = normalize_display_text(flow.get("query", ""))

    lines = [
        f"Факультет: {faculty_name}",
        f"Режим: {mode_label}",
        f"Обрано: {selected_label}",
        f"Знайдено: {total}",
        "",
        "Введіть частину назви або оберіть зі списку нижче.",
    ]
    if query:
        lines.append(f"Пошук: «{query}»")
    if total == 0:
        lines.append("Збігів не знайдено. Спробуйте інший запит або скиньте пошук.")
    return "\n".join(lines)


async def reply_with_chunks(
    message_target: Any, text: str, chunk_size: int = 3800
) -> None:
    """Send long text in chunks to avoid Telegram size limits."""
    for start in range(0, len(text), chunk_size):
        await message_target.reply_text(text[start : start + chunk_size])


async def ensure_admin(update: Update) -> bool:
    """Send warning message if the user is not admin."""
    user_id = update.effective_user.id if update.effective_user else None
    if is_admin(user_id):
        return True
    if update.effective_message:
        await update.effective_message.reply_text(
            "Ця команда доступна лише адміністратору."
        )
    return False


async def send_edit_field_prompt(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Show current editable field with action buttons."""
    session = get_edit_session(context)
    if not session:
        if update.effective_message:
            await update.effective_message.reply_text("Сесію редагування не знайдено.")
        return ConversationHandler.END

    field_index = session["field_index"]
    if field_index >= len(EDITABLE_FIELDS):
        draft = session["draft"]
        text = (
            "Перевірте оновлені дані:\n\n"
            f"{format_lesson(draft, include_id=True)}\n\n"
            "Підтвердьте збереження."
        )
        if update.callback_query and update.callback_query.message:
            await update.callback_query.message.reply_text(
                text, reply_markup=build_edit_confirm_keyboard()
            )
        elif update.effective_message:
            await update.effective_message.reply_text(
                text, reply_markup=build_edit_confirm_keyboard()
            )
        return EDIT_ACTION

    field = EDITABLE_FIELDS[field_index]
    current_value = format_field_value(field["key"], session["draft"][field["key"]])
    text = (
        f"Поле: {field['label']}\n"
        f"Поточне значення: {current_value}\n\n"
        "Оберіть дію:"
    )
    if update.callback_query and update.callback_query.message:
        await update.callback_query.message.reply_text(
            text, reply_markup=build_edit_choice_keyboard()
        )
    elif update.effective_message:
        await update.effective_message.reply_text(
            text, reply_markup=build_edit_choice_keyboard()
        )
    return EDIT_ACTION


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /start command."""
    _ = context
    user_id = get_effective_user_id(update)
    pref = get_preference_safe(user_id)
    if has_saved_selection(pref):
        selection = format_preference_summary(pref)
        text = (
            "Вітаємо у боті розкладу ВНУ.\n"
            "Знаходьте пари за факультетом, викладачем або групою за кілька натискань.\n\n"
            "Поточний вибір:\n"
            f"{selection}\n\n"
            "Оберіть дію кнопками нижче."
        )
    else:
        text = (
            "Вітаємо у боті розкладу ВНУ.\n"
            "Ще нічого не обрано. Оберіть факультет і викладача або групу.\n\n"
            "Оберіть дію кнопками нижче."
        )
    await update.effective_message.reply_text(text, reply_markup=build_main_menu_keyboard())


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /help command."""
    _ = context
    user_id = update.effective_user.id if update.effective_user else None
    lines = [
        "Як користуватись ботом:",
        f"1) Натисніть «{BTN_SELECT_FACULTY}»",
        f"2) Оберіть «{BTN_SELECT_TEACHER}» або «{BTN_SELECT_GROUP}»",
        f"3) Відкрийте «{BTN_VIEW_SCHEDULE}»",
        "",
        "Команди (резервний варіант):",
        "/start - початок роботи",
        "/help - список команд",
        "/today - розклад на сьогодні",
        "/tomorrow - розклад на завтра",
        "/week - розклад на весь тиждень",
        "/day - обрати день кнопками",
        "/next - найближча пара",
        "/search_subject <текст> - пошук предмета",
        "/free_today - вільні вікна між парами сьогодні",
        "/fitm - FITM: факультет -> викладач або група",
        "/fitm_teacher - FITM пошук за викладачем",
        "/fitm_group - FITM пошук за групою",
        "/my_selection - показати поточний вибір",
    ]

    if is_admin(user_id):
        lines.extend(
            [
                "",
                "Адмін-команди:",
                "/admin_add - додати заняття",
                "/admin_edit - редагувати заняття (кнопками)",
                "/admin_delete - видалити заняття",
                "/admin_list - переглянути всі заняття",
                "/cancel - скасувати поточну адмін-дію",
            ]
        )

    await update.effective_message.reply_text(
        "\n".join(lines),
        reply_markup=build_main_menu_keyboard(),
    )


async def show_my_selection(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Show user's saved FITM selection."""
    _ = context
    user_id = get_effective_user_id(update)
    pref = get_preference_safe(user_id)
    if has_saved_selection(pref):
        text = (
            "⚙️ Мій вибір\n\n"
            f"{format_preference_summary(pref)}\n\n"
            "Ви можете швидко змінити або очистити вибір кнопками нижче."
        )
    else:
        text = (
            "⚙️ Мій вибір\n\n"
            "Ще нічого не обрано.\n"
            "Оберіть викладача або групу кнопками нижче."
        )
    await update.effective_message.reply_text(
        text,
        reply_markup=build_my_selection_keyboard(pref),
    )
    return FITM_ENTITY_INPUT


async def show_schedule_from_saved_selection(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Show FITM schedule from persisted user selection."""
    _ = context
    user_id = get_effective_user_id(update)
    pref = get_preference_safe(user_id)
    mode, entity_id = get_selected_entity_from_preference(pref)
    faculty_id = str(pref.get("faculty_id") or "") if pref else ""

    if not mode or not entity_id or not faculty_id:
        await update.effective_message.reply_text(
            "Ще нічого не обрано. Спочатку виберіть викладача або групу.",
            reply_markup=build_main_menu_keyboard(),
        )
        return await show_my_selection(update, context)

    if mode == "teacher":
        entity_name = normalize_display_text(pref.get("teacher_name", "")) or "викладач"
    else:
        entity_name = normalize_display_text(pref.get("group_name", "")) or "група"

    try:
        if mode == "teacher":
            lessons = get_fitm_lessons_by_teacher(faculty_id, entity_id)
        else:
            lessons = get_fitm_lessons_by_group(faculty_id, entity_id)
    except Exception:
        logger.exception("Failed to load schedule for persisted selection.")
        await update.effective_message.reply_text(
            "Не вдалося завантажити розклад з бази. Спробуйте пізніше."
        )
        return FITM_ENTITY_INPUT

    schedule_text = format_fitm_lessons_grouped(lessons, entity_name, mode)
    await reply_with_chunks(update.effective_message, schedule_text)
    return FITM_ENTITY_INPUT


def get_fitm_payload_from_preference(
    pref: Optional[Dict[str, Any]],
) -> Optional[Tuple[str, str, str, List[Dict[str, Any]]]]:
    """Return (mode, faculty_id, entity_name, lessons) from saved preference."""
    mode, entity_id = get_selected_entity_from_preference(pref)
    faculty_id = str(pref.get("faculty_id") or "") if pref else ""
    if not mode or not entity_id or not faculty_id:
        return None

    if mode == "teacher":
        entity_name = normalize_display_text(pref.get("teacher_name", "")) or "викладач"
        lessons = get_fitm_lessons_by_teacher(faculty_id, entity_id)
    else:
        entity_name = normalize_display_text(pref.get("group_name", "")) or "група"
        lessons = get_fitm_lessons_by_group(faculty_id, entity_id)
    return mode, faculty_id, entity_name, lessons


def parse_fitm_lesson_date(lesson: Dict[str, Any]) -> Optional[datetime]:
    """Parse lesson date (YYYY-MM-DD)."""
    date_str = str(lesson.get("date") or "").strip()
    if not date_str:
        return None
    try:
        return datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        return None


def filter_fitm_lessons_by_date(lessons: List[Dict[str, Any]], target_date: datetime) -> List[Dict[str, Any]]:
    """Filter FITM lessons by specific calendar date."""
    target = target_date.strftime("%Y-%m-%d")
    return [lesson for lesson in lessons if str(lesson.get("date") or "") == target]


def filter_fitm_lessons_by_weekday(lessons: List[Dict[str, Any]], day_index: int) -> List[Dict[str, Any]]:
    """Filter FITM lessons by weekday index (0=Mon)."""
    target_name = normalize_search_text(DAY_NAMES_UA[day_index])
    result: List[Dict[str, Any]] = []
    for lesson in lessons:
        weekday_text = normalize_search_text(str(lesson.get("weekday") or ""))
        if weekday_text and weekday_text == target_name:
            result.append(lesson)
            continue

        parsed = parse_fitm_lesson_date(lesson)
        if parsed and parsed.weekday() == day_index:
            result.append(lesson)
    return result


def filter_fitm_lessons_for_next_days(
    lessons: List[Dict[str, Any]], start_date: datetime, days_count: int = 7
) -> List[Dict[str, Any]]:
    """Filter FITM lessons from start_date to start_date + (days_count - 1)."""
    start_day = start_date.date()
    end_day = (start_date + timedelta(days=max(days_count - 1, 0))).date()
    result: List[Dict[str, Any]] = []

    for lesson in lessons:
        parsed = parse_fitm_lesson_date(lesson)
        if not parsed:
            continue
        lesson_day = parsed.date()
        if start_day <= lesson_day <= end_day:
            result.append(lesson)
    return result


def build_fitm_day_keyboard() -> InlineKeyboardMarkup:
    """Build weekday keyboard for selected FITM entity."""
    keyboard = [
        [
            InlineKeyboardButton(DAY_NAMES_UA[0], callback_data="fitmday_0"),
            InlineKeyboardButton(DAY_NAMES_UA[1], callback_data="fitmday_1"),
        ],
        [
            InlineKeyboardButton(DAY_NAMES_UA[2], callback_data="fitmday_2"),
            InlineKeyboardButton(DAY_NAMES_UA[3], callback_data="fitmday_3"),
        ],
        [
            InlineKeyboardButton(DAY_NAMES_UA[4], callback_data="fitmday_4"),
            InlineKeyboardButton(DAY_NAMES_UA[5], callback_data="fitmday_5"),
        ],
        [InlineKeyboardButton(DAY_NAMES_UA[6], callback_data="fitmday_6")],
        [InlineKeyboardButton("⚙️ Мій вибір", callback_data="fitm_my_panel")],
        [InlineKeyboardButton("Закрити", callback_data="fitmday_close")],
    ]
    return InlineKeyboardMarkup(keyboard)


def format_fitm_single_day_result(
    lessons: List[Dict[str, Any]],
    entity_name: str,
    mode: str,
    day_label: str,
) -> str:
    """Format one-day FITM result with a friendly empty-state."""
    if not lessons:
        role = "викладача" if mode == "teacher" else "групи"
        return f"На {day_label.lower()} для {role} «{entity_name}» пар немає."
    return format_fitm_lessons_grouped(lessons, entity_name, mode)


def parse_fitm_lesson_times(lesson: Dict[str, Any], tzinfo: Any) -> Optional[Tuple[datetime, datetime]]:
    """Parse start/end datetimes for a FITM lesson."""
    date_text = str(lesson.get("date") or "").strip()
    start_text = str(lesson.get("time_start") or "").strip()
    end_text = str(lesson.get("time_end") or "").strip()
    if not date_text or not start_text or not end_text:
        return None
    try:
        start_dt = datetime.strptime(f"{date_text} {start_text}", "%Y-%m-%d %H:%M")
        end_dt = datetime.strptime(f"{date_text} {end_text}", "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    if tzinfo is not None:
        start_dt = start_dt.replace(tzinfo=tzinfo)
        end_dt = end_dt.replace(tzinfo=tzinfo)
    return start_dt, end_dt


def find_current_or_next_fitm_lesson(
    lessons: List[Dict[str, Any]], now: datetime
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Return ('current'|'next', lesson) or (None, None)."""
    ordered: List[Tuple[datetime, datetime, Dict[str, Any]]] = []
    for lesson in lessons:
        parsed = parse_fitm_lesson_times(lesson, now.tzinfo)
        if parsed is None:
            continue
        ordered.append((parsed[0], parsed[1], lesson))

    ordered.sort(key=lambda item: item[0])
    for start_dt, end_dt, lesson in ordered:
        if start_dt <= now < end_dt:
            return "current", lesson
    for start_dt, _end_dt, lesson in ordered:
        if start_dt > now:
            return "next", lesson
    return None, None


async def menu_select_faculty(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Open faculty picker from main menu button."""
    return await fitm_start_flow(update, context, open_faculty=True)


async def menu_select_teacher(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Open teacher picker from main menu button."""
    return await fitm_start_flow(update, context, preferred_mode="teacher")


async def menu_select_group(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Open group picker from main menu button."""
    return await fitm_start_flow(update, context, preferred_mode="group")


async def menu_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Open help from menu."""
    await help_command(update, context)
    return FITM_ENTITY_INPUT


async def my_selection_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Command alias for current FITM selection."""
    await show_my_selection(update, context)


async def main_menu_button_router(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Route main reply-keyboard button presses."""
    text = (update.effective_message.text or "").strip()
    if text == BTN_VIEW_SCHEDULE:
        return await show_schedule_from_saved_selection(update, context)
    if text == BTN_SELECT_FACULTY:
        return await menu_select_faculty(update, context)
    if text == BTN_SELECT_TEACHER:
        return await menu_select_teacher(update, context)
    if text == BTN_SELECT_GROUP:
        return await menu_select_group(update, context)
    if text == BTN_MY_SELECTION:
        return await show_my_selection(update, context)
    if text == BTN_HELP:
        return await menu_help(update, context)
    return FITM_ENTITY_INPUT


async def today_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show today's schedule."""
    _ = context
    pref = get_preference_safe(get_effective_user_id(update))
    try:
        payload = get_fitm_payload_from_preference(pref)
    except Exception:
        logger.exception("Failed to load FITM payload for /today")
        payload = None

    if payload:
        mode, _faculty_id, entity_name, lessons = payload
        today_dt = get_now()
        filtered = filter_fitm_lessons_by_date(lessons, today_dt)
        text = format_fitm_single_day_result(filtered, entity_name, mode, "\u0421\u044c\u043e\u0433\u043e\u0434\u043d\u0456")
        await reply_with_chunks(update.effective_message, text)
        return

    await update.effective_message.reply_text(
        "\u0429\u043e\u0431 \u043f\u043e\u0434\u0438\u0432\u0438\u0442\u0438\u0441\u044f \u0440\u043e\u0437\u043a\u043b\u0430\u0434, \u0441\u043f\u043e\u0447\u0430\u0442\u043a\u0443 \u043e\u0431\u0435\u0440\u0456\u0442\u044c \u0432\u0438\u043a\u043b\u0430\u0434\u0430\u0447\u0430 \u0430\u0431\u043e \u0433\u0440\u0443\u043f\u0443.",
        reply_markup=build_main_menu_keyboard(),
    )
    await show_my_selection(update, context)


async def tomorrow_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show tomorrow's schedule."""
    _ = context
    pref = get_preference_safe(get_effective_user_id(update))
    try:
        payload = get_fitm_payload_from_preference(pref)
    except Exception:
        logger.exception("Failed to load FITM payload for /tomorrow")
        payload = None

    if payload:
        mode, _faculty_id, entity_name, lessons = payload
        tomorrow_dt = get_now() + timedelta(days=1)
        filtered = filter_fitm_lessons_by_date(lessons, tomorrow_dt)
        text = format_fitm_single_day_result(filtered, entity_name, mode, "Завтра")
        await reply_with_chunks(update.effective_message, text)
        return

    await update.effective_message.reply_text(
        "Щоб подивитися розклад, спочатку оберіть викладача або групу.",
        reply_markup=build_main_menu_keyboard(),
    )
    await show_my_selection(update, context)


async def week_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show 7-day schedule window: today + next 6 days."""
    _ = context
    pref = get_preference_safe(get_effective_user_id(update))
    try:
        payload = get_fitm_payload_from_preference(pref)
    except Exception:
        logger.exception("Failed to load FITM payload for /week")
        payload = None

    if payload:
        mode, _faculty_id, entity_name, lessons = payload
        now = get_now()
        window_start = datetime(now.year, now.month, now.day)
        filtered = filter_fitm_lessons_for_next_days(lessons, window_start, days_count=7)

        if not filtered:
            role = "\u0432\u0438\u043a\u043b\u0430\u0434\u0430\u0447\u0430" if mode == "teacher" else "\u0433\u0440\u0443\u043f\u0438"
            await update.effective_message.reply_text(
                f"\u0414\u043b\u044f {role} \u00ab{entity_name}\u00bb \u043d\u0435\u043c\u0430\u0454 \u043f\u0430\u0440 \u043d\u0430 \u043d\u0430\u0439\u0431\u043b\u0438\u0436\u0447\u0456 7 \u0434\u043d\u0456\u0432."
            )
            return

        start_label = window_start.strftime("%d.%m.%Y")
        end_label = (window_start + timedelta(days=6)).strftime("%d.%m.%Y")
        schedule_text = format_fitm_lessons_grouped(filtered, entity_name, mode)
        text = f"\U0001f4c6 \u0420\u043e\u0437\u043a\u043b\u0430\u0434 \u043d\u0430 7 \u0434\u043d\u0456\u0432 ({start_label} - {end_label})\n\n{schedule_text}"
        await reply_with_chunks(update.effective_message, text)
        return

    await update.effective_message.reply_text(
        "\u0429\u043e\u0431 \u043f\u043e\u0434\u0438\u0432\u0438\u0442\u0438\u0441\u044f \u0440\u043e\u0437\u043a\u043b\u0430\u0434, \u0441\u043f\u043e\u0447\u0430\u0442\u043a\u0443 \u043e\u0431\u0435\u0440\u0456\u0442\u044c \u0432\u0438\u043a\u043b\u0430\u0434\u0430\u0447\u0430 \u0430\u0431\u043e \u0433\u0440\u0443\u043f\u0443.",
        reply_markup=build_main_menu_keyboard(),
    )
    await show_my_selection(update, context)


async def choose_day_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show inline buttons for day selection."""
    _ = context
    pref = get_preference_safe(get_effective_user_id(update))
    try:
        payload = get_fitm_payload_from_preference(pref)
    except Exception:
        logger.exception("Failed to load FITM payload for /day")
        payload = None

    if payload:
        mode, _faculty_id, entity_name, _lessons = payload
        role = "викладача" if mode == "teacher" else "групи"
        await update.effective_message.reply_text(
            f"Оберіть день тижня для {role} «{entity_name}»:",
            reply_markup=build_fitm_day_keyboard(),
        )
        return

    await update.effective_message.reply_text(
        "Щоб подивитися розклад по днях, спочатку оберіть викладача або групу.",
        reply_markup=build_main_menu_keyboard(),
    )
    await show_my_selection(update, context)


async def next_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show the next upcoming lesson."""
    _ = context
    pref = get_preference_safe(get_effective_user_id(update))
    try:
        payload = get_fitm_payload_from_preference(pref)
    except Exception:
        logger.exception("Failed to load FITM payload for /next")
        payload = None

    if payload:
        mode, _faculty_id, entity_name, lessons = payload
        now = get_now()
        status, lesson = find_current_or_next_fitm_lesson(lessons, now)
        if not status or not lesson:
            role = "викладача" if mode == "teacher" else "групи"
            await update.effective_message.reply_text(
                f"Для {role} «{entity_name}» найближчих пар не знайдено."
            )
            return

        date_label = normalize_display_text(lesson.get("date_site", "")) or normalize_display_text(
            lesson.get("date", "")
        )
        weekday_label = normalize_display_text(lesson.get("weekday", ""))
        when_line = date_label
        if weekday_label:
            when_line += f" ({weekday_label})"

        if status == "current":
            title = "Зараз триває пара:"
        else:
            title = "Найближча пара:"

        text = "\n".join([title, when_line, "", format_fitm_lesson_card(lesson)])
        await update.effective_message.reply_text(text)
        return

    await update.effective_message.reply_text(
        "Щоб подивитися найближчу пару, спочатку оберіть викладача або групу.",
        reply_markup=build_main_menu_keyboard(),
    )
    await show_my_selection(update, context)


async def search_subject_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Search lessons by subject name text."""
    if not context.args:
        await update.effective_message.reply_text(
            "Введіть ключове слово після команди.\nПриклад: /search_subject математика"
        )
        return

    keyword = " ".join(context.args).strip()
    if not keyword:
        await update.effective_message.reply_text("Ключове слово не може бути порожнім.")
        return

    lessons = search_lessons_by_subject(keyword)
    if not lessons:
        await update.effective_message.reply_text("Нічого не знайдено за цим запитом.")
        return

    lines = [f"Результати пошуку за запитом: {keyword}"]
    for lesson in lessons:
        lines.extend(
            [
                "",
                f"{DAY_NAMES_UA[lesson['day_of_week']]}, пара {lesson['lesson_number']}",
                f"{lesson['start_time']} - {lesson['end_time']}",
                f"Предмет: {lesson['subject_name']}",
                f"Викладач: {lesson['teacher_name']}",
                f"Місце/посилання: {lesson['classroom']}",
            ]
        )
    await reply_with_chunks(update.effective_message, "\n".join(lines))


async def free_today_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show free windows between lessons for today."""
    _ = context
    day_index = get_now().weekday()
    lessons = get_lessons_by_day(day_index)
    if not lessons:
        await update.effective_message.reply_text(
            "Сьогодні пар немає. Увесь день вільний."
        )
        return

    windows = get_current_day_free_windows(lessons)
    if not windows:
        await update.effective_message.reply_text(
            "Сьогодні між парами немає вільних вікон."
        )
        return

    lines = [f"Вільні вікна на сьогодні ({DAY_NAMES_UA[day_index]}):"]
    lines.extend(f"- {window}" for window in windows)
    await update.effective_message.reply_text("\n".join(lines))


def find_faculty_by_id(
    faculties: List[Dict[str, Any]], faculty_id: str
) -> Optional[Dict[str, Any]]:
    """Find faculty in list by ID."""
    for faculty in faculties:
        if str(faculty.get("faculty_id")) == str(faculty_id):
            return faculty
    return None


def build_fitm_mode_text(flow: Dict[str, Any]) -> str:
    """Build mode-selection screen text."""
    faculty_name = normalize_display_text(flow.get("faculty_name", "")) or "не обрано"
    selected_label = get_flow_selected_label(flow)
    mode_label = get_fitm_mode_label(flow.get("mode"))
    return "\n".join(
        [
            "📚 Розклад ВНУ (ФІТМ)",
            f"Факультет: {faculty_name}",
            f"Режим: {mode_label}",
            f"Обрано: {selected_label}",
            "",
            "Оберіть, як зручно шукати розклад:",
            "• за викладачем",
            "• за групою",
        ]
    )


def build_fitm_faculty_text(flow: Dict[str, Any]) -> str:
    """Build faculty-selection screen text."""
    faculty_name = normalize_display_text(flow.get("faculty_name", "")) or "не обрано"
    return "\n".join(
        [
            "🏛 Вибір факультету",
            f"Поточний: {faculty_name}",
            "",
            "Оберіть факультет зі списку.",
        ]
    )


def collect_fitm_entities(flow: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Load and filter entities for current faculty/mode/query."""
    faculty_id = str(flow.get("faculty_id") or "")
    mode = str(flow.get("mode") or "")
    if not faculty_id or mode not in {"teacher", "group"}:
        return []
    entities = get_fitm_entities_for_mode(faculty_id, mode)
    return filter_fitm_entities(entities, str(flow.get("query", "")))


def render_fitm_entity_view(
    flow: Dict[str, Any],
) -> Tuple[str, InlineKeyboardMarkup]:
    """Render entity prompt text and keyboard for current flow state."""
    mode = str(flow.get("mode") or "")
    entities = collect_fitm_entities(flow)
    _, safe_page, _ = paginate_rows(entities, int(flow.get("entity_page", 0)))
    flow["entity_page"] = safe_page

    text = build_fitm_entity_prompt(flow, len(entities))
    keyboard = build_fitm_entity_keyboard(entities, mode, safe_page)
    return text, keyboard


async def fitm_start_flow(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    preferred_mode: Optional[str] = None,
    open_faculty: bool = False,
) -> int:
    """Initialize FITM flow and show first screen."""
    clear_fitm_flow(context)
    flow = get_fitm_flow(context)
    user_id = get_effective_user_id(update)
    pref = get_preference_safe(user_id)
    apply_preference_to_flow(flow, pref)

    try:
        faculties = get_fitm_faculties()
    except Exception:
        logger.exception("FITM flow failed to load faculties.")
        await update.effective_message.reply_text(
            "Не вдалося завантажити факультети з бази. Спробуйте пізніше."
        )
        return ConversationHandler.END

    if not faculties:
        await update.effective_message.reply_text(
            "У FITM-базі немає факультетів. Спочатку запустіть імпорт seeder-ом."
        )
        return ConversationHandler.END

    selected = (
        find_faculty_by_id(faculties, str(flow.get("faculty_id") or ""))
        or find_faculty_by_id(faculties, FITM_DEFAULT_FACULTY_ID)
        or faculties[0]
    )
    flow["faculty_id"] = str(selected.get("faculty_id", ""))
    flow["faculty_name"] = normalize_display_text(selected.get("name", ""))
    if preferred_mode in {"teacher", "group"}:
        flow["mode"] = preferred_mode
    elif flow.get("mode") not in {"teacher", "group"}:
        flow["mode"] = None
    flow["query"] = ""
    flow["faculty_page"] = int(flow.get("faculty_page", 0))
    flow["entity_page"] = 0

    if open_faculty:
        _, safe_page, _ = paginate_rows(faculties, int(flow.get("faculty_page", 0)))
        flow["faculty_page"] = safe_page
        keyboard = build_fitm_faculty_keyboard(
            faculties, str(flow.get("faculty_id") or ""), int(flow.get("faculty_page", 0))
        )
        await update.effective_message.reply_text(
            build_fitm_faculty_text(flow), reply_markup=keyboard
        )
        return FITM_ENTITY_INPUT

    if flow["mode"] in {"teacher", "group"}:
        text, keyboard = render_fitm_entity_view(flow)
        await update.effective_message.reply_text(text, reply_markup=keyboard)
        return FITM_ENTITY_INPUT

    await update.effective_message.reply_text(
        build_fitm_mode_text(flow), reply_markup=build_fitm_mode_keyboard()
    )
    return FITM_ENTITY_INPUT


async def fitm_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Entry command for FITM timetable flow."""
    return await fitm_start_flow(update, context, preferred_mode=None)


async def fitm_teacher_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Shortcut command for teacher mode."""
    return await fitm_start_flow(update, context, preferred_mode="teacher")


async def fitm_group_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Shortcut command for group mode."""
    return await fitm_start_flow(update, context, preferred_mode="group")


async def fitm_entity_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle text query input for FITM entity filtering."""
    flow = get_fitm_flow(context)
    mode = str(flow.get("mode") or "")
    if mode not in {"teacher", "group"}:
        await update.effective_message.reply_text(
            "Спочатку оберіть режим (викладач або група) через /fitm."
        )
        return FITM_ENTITY_INPUT

    query = update.effective_message.text.strip()
    flow["query"] = query
    flow["entity_page"] = 0

    try:
        text, keyboard = render_fitm_entity_view(flow)
    except Exception:
        logger.exception("FITM flow failed during entity filtering.")
        await update.effective_message.reply_text(
            "Сталася помилка під час пошуку. Спробуйте ще раз."
        )
        return FITM_ENTITY_INPUT

    await update.effective_message.reply_text(text, reply_markup=keyboard)
    return FITM_ENTITY_INPUT


async def fitm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle all FITM inline-button actions."""
    query = update.callback_query
    await query.answer()

    flow = get_fitm_flow(context)
    user_id = get_effective_user_id(update)
    data = query.data or ""

    if data.startswith("fitm_") and data not in {"fitm_close", "fitm_my_show", "fitm_my_panel", "fitm_pref_clear"} and not flow.get("faculty_id"):
        apply_preference_to_flow(flow, get_preference_safe(user_id))
        if not flow.get("faculty_id"):
            await query.edit_message_text(
                "Сесія застаріла. Відкрийте меню знову через кнопку «📅 Переглянути розклад»."
            )
            clear_fitm_flow(context)
            return ConversationHandler.END

    if data == "fitm_my_panel":
        await show_my_selection(update, context)
        return FITM_ENTITY_INPUT

    if data == "fitm_my_show":
        if query.message:
            await show_schedule_from_saved_selection(update, context)
        return FITM_ENTITY_INPUT

    if data == "fitm_pref_clear":
        cleared = clear_preference_safe(user_id)
        flow["selected_teacher_id"] = None
        flow["selected_teacher_name"] = None
        flow["selected_group_id"] = None
        flow["selected_group_name"] = None
        flow["mode"] = None
        flow["query"] = ""
        flow["entity_page"] = 0
        if cleared:
            await query.message.reply_text("Збережений вибір очищено.")
        else:
            await query.message.reply_text("Вибір був порожній або не вдалося очистити.")
        await query.message.reply_text(
            build_fitm_mode_text(flow),
            reply_markup=build_fitm_mode_keyboard(),
        )
        return FITM_ENTITY_INPUT

    if data == "fitm_close":
        clear_fitm_flow(context)
        await query.edit_message_text("FITM-меню закрито.")
        return ConversationHandler.END

    if data == "fitm_mode_teacher":
        flow["mode"] = "teacher"
        flow["query"] = ""
        flow["entity_page"] = 0
        save_preference_safe(
            user_id=user_id,
            faculty_id=str(flow.get("faculty_id") or ""),
            faculty_name=normalize_display_text(flow.get("faculty_name", "")),
            mode="teacher",
            teacher_id=flow.get("selected_teacher_id"),
            teacher_name=normalize_display_text(flow.get("selected_teacher_name", "")),
            group_id=flow.get("selected_group_id"),
            group_name=normalize_display_text(flow.get("selected_group_name", "")),
        )
        text, keyboard = render_fitm_entity_view(flow)
        await query.edit_message_text(text, reply_markup=keyboard)
        return FITM_ENTITY_INPUT

    if data == "fitm_mode_group":
        flow["mode"] = "group"
        flow["query"] = ""
        flow["entity_page"] = 0
        save_preference_safe(
            user_id=user_id,
            faculty_id=str(flow.get("faculty_id") or ""),
            faculty_name=normalize_display_text(flow.get("faculty_name", "")),
            mode="group",
            teacher_id=flow.get("selected_teacher_id"),
            teacher_name=normalize_display_text(flow.get("selected_teacher_name", "")),
            group_id=flow.get("selected_group_id"),
            group_name=normalize_display_text(flow.get("selected_group_name", "")),
        )
        text, keyboard = render_fitm_entity_view(flow)
        await query.edit_message_text(text, reply_markup=keyboard)
        return FITM_ENTITY_INPUT

    if data == "fitm_back_mode":
        flow["query"] = ""
        flow["entity_page"] = 0
        await query.edit_message_text(
            build_fitm_mode_text(flow), reply_markup=build_fitm_mode_keyboard()
        )
        return FITM_ENTITY_INPUT

    if data == "fitm_change_faculty":
        flow["faculty_page"] = 0
        faculties = get_fitm_faculties()
        _, safe_page, _ = paginate_rows(faculties, int(flow.get("faculty_page", 0)))
        flow["faculty_page"] = safe_page
        keyboard = build_fitm_faculty_keyboard(
            faculties, str(flow.get("faculty_id") or ""), int(flow.get("faculty_page", 0))
        )
        await query.edit_message_text(build_fitm_faculty_text(flow), reply_markup=keyboard)
        return FITM_ENTITY_INPUT

    if data == "fitm_fac_prev":
        flow["faculty_page"] = int(flow.get("faculty_page", 0)) - 1
        faculties = get_fitm_faculties()
        _, safe_page, _ = paginate_rows(faculties, int(flow.get("faculty_page", 0)))
        flow["faculty_page"] = safe_page
        keyboard = build_fitm_faculty_keyboard(
            faculties, str(flow.get("faculty_id") or ""), int(flow.get("faculty_page", 0))
        )
        await query.edit_message_text(build_fitm_faculty_text(flow), reply_markup=keyboard)
        return FITM_ENTITY_INPUT

    if data == "fitm_fac_next":
        flow["faculty_page"] = int(flow.get("faculty_page", 0)) + 1
        faculties = get_fitm_faculties()
        _, safe_page, _ = paginate_rows(faculties, int(flow.get("faculty_page", 0)))
        flow["faculty_page"] = safe_page
        keyboard = build_fitm_faculty_keyboard(
            faculties, str(flow.get("faculty_id") or ""), int(flow.get("faculty_page", 0))
        )
        await query.edit_message_text(build_fitm_faculty_text(flow), reply_markup=keyboard)
        return FITM_ENTITY_INPUT

    if data == "fitm_fac_page":
        return FITM_ENTITY_INPUT

    if data.startswith("fitm_fac_"):
        faculty_id = data.replace("fitm_fac_", "", 1)
        faculties = get_fitm_faculties()
        selected = find_faculty_by_id(faculties, faculty_id)
        if not selected:
            await query.answer("Факультет не знайдено.", show_alert=False)
            return FITM_ENTITY_INPUT

        flow["faculty_id"] = str(selected.get("faculty_id", ""))
        flow["faculty_name"] = normalize_display_text(selected.get("name", ""))
        flow["query"] = ""
        flow["entity_page"] = 0
        flow["faculty_page"] = 0
        flow["selected_teacher_id"] = None
        flow["selected_teacher_name"] = None
        flow["selected_group_id"] = None
        flow["selected_group_name"] = None
        save_preference_safe(
            user_id=user_id,
            faculty_id=str(flow.get("faculty_id") or ""),
            faculty_name=normalize_display_text(flow.get("faculty_name", "")),
            mode=flow.get("mode"),
            teacher_id=None,
            teacher_name=None,
            group_id=None,
            group_name=None,
        )

        if flow.get("mode") in {"teacher", "group"}:
            text, keyboard = render_fitm_entity_view(flow)
            await query.edit_message_text(text, reply_markup=keyboard)
        else:
            await query.edit_message_text(
                build_fitm_mode_text(flow), reply_markup=build_fitm_mode_keyboard()
            )
        return FITM_ENTITY_INPUT

    if data == "fitm_ent_prev":
        flow["entity_page"] = int(flow.get("entity_page", 0)) - 1
        text, keyboard = render_fitm_entity_view(flow)
        await query.edit_message_text(text, reply_markup=keyboard)
        return FITM_ENTITY_INPUT

    if data == "fitm_ent_next":
        flow["entity_page"] = int(flow.get("entity_page", 0)) + 1
        text, keyboard = render_fitm_entity_view(flow)
        await query.edit_message_text(text, reply_markup=keyboard)
        return FITM_ENTITY_INPUT

    if data == "fitm_ent_page":
        return FITM_ENTITY_INPUT

    if data == "fitm_reset_query":
        flow["query"] = ""
        flow["entity_page"] = 0
        text, keyboard = render_fitm_entity_view(flow)
        await query.edit_message_text(text, reply_markup=keyboard)
        return FITM_ENTITY_INPUT

    if data.startswith("fitm_pick_teacher_") or data.startswith("fitm_pick_group_"):
        mode = "teacher" if data.startswith("fitm_pick_teacher_") else "group"
        prefix = "fitm_pick_teacher_" if mode == "teacher" else "fitm_pick_group_"
        entity_id = data.replace(prefix, "", 1)
        faculty_id = str(flow.get("faculty_id") or "")
        if not faculty_id:
            await query.answer("Спочатку оберіть факультет.", show_alert=False)
            return FITM_ENTITY_INPUT

        try:
            entities = get_fitm_entities_for_mode(faculty_id, mode)
            selected = None
            key = "teacher_id" if mode == "teacher" else "group_id"
            for entity in entities:
                if str(entity.get(key)) == entity_id:
                    selected = entity
                    break
            entity_name = (
                normalize_display_text(selected.get("name", "")) if selected else entity_id
            )

            if mode == "teacher":
                lessons = get_fitm_lessons_by_teacher(faculty_id, entity_id)
            else:
                lessons = get_fitm_lessons_by_group(faculty_id, entity_id)
        except Exception:
            logger.exception("FITM flow failed while loading lessons.")
            await query.message.reply_text(
                "Не вдалося отримати розклад із бази. Спробуйте пізніше."
            )
            return FITM_ENTITY_INPUT

        schedule_text = format_fitm_lessons_grouped(lessons, entity_name, mode)
        if mode == "teacher":
            flow["selected_teacher_id"] = entity_id
            flow["selected_teacher_name"] = entity_name
            flow["selected_group_id"] = None
            flow["selected_group_name"] = None
            save_preference_safe(
                user_id=user_id,
                faculty_id=faculty_id,
                faculty_name=normalize_display_text(flow.get("faculty_name", "")),
                mode="teacher",
                teacher_id=entity_id,
                teacher_name=entity_name,
                group_id=None,
                group_name=None,
            )
        else:
            flow["selected_group_id"] = entity_id
            flow["selected_group_name"] = entity_name
            flow["selected_teacher_id"] = None
            flow["selected_teacher_name"] = None
            save_preference_safe(
                user_id=user_id,
                faculty_id=faculty_id,
                faculty_name=normalize_display_text(flow.get("faculty_name", "")),
                mode="group",
                teacher_id=None,
                teacher_name=None,
                group_id=entity_id,
                group_name=entity_name,
            )
        await reply_with_chunks(query.message, schedule_text)
        await query.message.reply_text(
            "Вибір збережено. Ви можете відкривати розклад кнопкою «📅 Переглянути розклад».",
            reply_markup=build_main_menu_keyboard(),
        )
        return FITM_ENTITY_INPUT

    await query.answer("Невідома дія.", show_alert=False)
    return FITM_ENTITY_INPUT


async def fitm_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Cancel FITM flow."""
    clear_fitm_flow(context)
    await update.effective_message.reply_text(
        "FITM-пошук скасовано.",
        reply_markup=build_main_menu_keyboard(),
    )
    return ConversationHandler.END


async def fitm_day_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle weekday buttons for selected FITM preference."""
    _ = context
    query = update.callback_query
    await query.answer()

    if query.data == "fitmday_close":
        await query.edit_message_text("Меню вибору дня закрито.")
        return

    try:
        day_index = int((query.data or "").split("_", maxsplit=1)[1])
    except (ValueError, IndexError):
        await query.edit_message_text("Не вдалося обробити вибір дня.")
        return

    pref = get_preference_safe(get_effective_user_id(update))
    try:
        payload = get_fitm_payload_from_preference(pref)
    except Exception:
        logger.exception("Failed to load FITM payload for weekday callback")
        payload = None

    if not payload:
        await query.edit_message_text(
            "Спочатку оберіть викладача або групу, а потім повторіть."
        )
        return

    mode, _faculty_id, entity_name, lessons = payload
    filtered = filter_fitm_lessons_by_weekday(lessons, day_index)
    text = format_fitm_single_day_result(filtered, entity_name, mode, DAY_NAMES_UA[day_index])
    await query.edit_message_text(text, reply_markup=build_fitm_day_keyboard())


async def day_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline day selection callbacks."""
    _ = context
    query = update.callback_query
    await query.answer()

    if query.data == "day_close":
        await query.edit_message_text("Меню вибору дня закрито.")
        return

    try:
        day_index = int(query.data.split("_", maxsplit=1)[1])
    except (ValueError, IndexError):
        await query.edit_message_text("Не вдалося обробити вибір дня.")
        return

    lessons = get_lessons_by_day(day_index)
    await query.edit_message_text(
        format_day_schedule(day_index, lessons), reply_markup=build_day_keyboard()
    )


async def admin_list_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show all lessons (admin only)."""
    _ = context
    if not await ensure_admin(update):
        return

    if not get_all_lessons():
        await update.effective_message.reply_text("Розклад порожній. Додайте перше заняття.")
        return

    await reply_with_chunks(update.effective_message, format_week_schedule(include_id=True))


async def admin_add_start(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Start add-lesson conversation."""
    if not await ensure_admin(update):
        return ConversationHandler.END

    context.user_data["new_lesson"] = {}
    await update.effective_message.reply_text(
        "Додавання заняття.\n"
        "Введіть день тижня (1-7 або назву, наприклад: понеділок).\n"
        "Для скасування: /cancel"
    )
    return ADD_DAY


async def admin_add_day(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Read day of week for new lesson."""
    day_index = parse_day_input(update.effective_message.text)
    if day_index is None:
        await update.effective_message.reply_text(
            "Невірний день. Спробуйте ще раз (1-7 або назва дня)."
        )
        return ADD_DAY

    context.user_data["new_lesson"]["day_of_week"] = day_index
    await update.effective_message.reply_text("Введіть номер пари (ціле число):")
    return ADD_NUMBER


async def admin_add_number(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Read lesson number for new lesson."""
    text = update.effective_message.text.strip()
    if not text.isdigit() or int(text) <= 0:
        await update.effective_message.reply_text("Номер пари має бути додатнім цілим числом.")
        return ADD_NUMBER

    context.user_data["new_lesson"]["lesson_number"] = int(text)
    await update.effective_message.reply_text("Введіть час початку у форматі HH:MM (наприклад 08:30):")
    return ADD_START


async def admin_add_start_time(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Read start time for new lesson."""
    value = update.effective_message.text.strip()
    if not is_valid_time(value):
        await update.effective_message.reply_text(
            "Невірний формат часу. Використайте HH:MM, наприклад 08:30."
        )
        return ADD_START

    context.user_data["new_lesson"]["start_time"] = value
    await update.effective_message.reply_text("Введіть час завершення у форматі HH:MM:")
    return ADD_END


async def admin_add_end_time(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Read end time for new lesson."""
    value = update.effective_message.text.strip()
    if not is_valid_time(value):
        await update.effective_message.reply_text(
            "Невірний формат часу. Використайте HH:MM, наприклад 10:05."
        )
        return ADD_END

    start_time = context.user_data["new_lesson"]["start_time"]
    if time_to_minutes(value) <= time_to_minutes(start_time):
        await update.effective_message.reply_text(
            "Час завершення має бути пізніше за час початку."
        )
        return ADD_END

    context.user_data["new_lesson"]["end_time"] = value
    await update.effective_message.reply_text("Введіть назву предмета:")
    return ADD_SUBJECT


async def admin_add_subject(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Read subject name for new lesson."""
    value = update.effective_message.text.strip()
    if not value:
        await update.effective_message.reply_text("Назва предмета не може бути порожньою.")
        return ADD_SUBJECT

    context.user_data["new_lesson"]["subject_name"] = value
    await update.effective_message.reply_text("Введіть ім'я викладача:")
    return ADD_TEACHER


async def admin_add_teacher(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Read teacher name for new lesson."""
    value = update.effective_message.text.strip()
    if not value:
        await update.effective_message.reply_text("Ім'я викладача не може бути порожнім.")
        return ADD_TEACHER

    context.user_data["new_lesson"]["teacher_name"] = value
    await update.effective_message.reply_text("Введіть аудиторію або онлайн-посилання:")
    return ADD_CLASSROOM


async def admin_add_classroom(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Read classroom/link and save new lesson."""
    value = update.effective_message.text.strip()
    if not value:
        await update.effective_message.reply_text(
            "Поле не може бути порожнім. Введіть аудиторію або посилання."
        )
        return ADD_CLASSROOM

    lesson = context.user_data["new_lesson"]
    lesson["classroom"] = value

    try:
        new_id = add_lesson(
            day_of_week=lesson["day_of_week"],
            lesson_number=lesson["lesson_number"],
            start_time=lesson["start_time"],
            end_time=lesson["end_time"],
            subject_name=lesson["subject_name"],
            teacher_name=lesson["teacher_name"],
            classroom=lesson["classroom"],
        )
    except sqlite3.IntegrityError:
        await update.effective_message.reply_text(
            "Помилка: на цей день уже існує пара з таким номером."
        )
        context.user_data.pop("new_lesson", None)
        return ConversationHandler.END

    context.user_data.pop("new_lesson", None)
    await update.effective_message.reply_text(f"Заняття додано успішно. ID: {new_id}")
    return ConversationHandler.END


async def admin_edit_start(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Start edit conversation."""
    if not await ensure_admin(update):
        return ConversationHandler.END

    clear_edit_session(context)
    await update.effective_message.reply_text(
        "Редагування заняття.\n"
        "Введіть ID заняття, яке потрібно змінити.\n"
        "Для скасування: /cancel"
    )
    return EDIT_ID


async def admin_edit_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Read lesson ID and initialize edit session."""
    text = update.effective_message.text.strip()
    if not text.isdigit():
        await update.effective_message.reply_text("ID має бути цілим числом. Спробуйте ще раз.")
        return EDIT_ID

    lesson = get_lesson_by_id(int(text))
    if not lesson:
        await update.effective_message.reply_text("Заняття з таким ID не знайдено. Спробуйте ще раз.")
        return EDIT_ID

    context.user_data[EDIT_SESSION_KEY] = {
        "original": lesson,
        "draft": dict(lesson),
        "field_index": 0,
    }
    await update.effective_message.reply_text(
        "Поточні дані:\n\n"
        f"{format_lesson(lesson, include_id=True)}\n\n"
        "Далі для кожного поля обирайте: залишити поточне або ввести нове."
    )
    return await send_edit_field_prompt(update, context)


async def admin_edit_action(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle per-field edit button actions and final confirmation."""
    query = update.callback_query
    await query.answer()

    session = get_edit_session(context)
    if not session:
        await query.message.reply_text("Сесію редагування не знайдено. Запустіть /admin_edit ще раз.")
        return ConversationHandler.END

    action = query.data.replace("edit_", "", 1)
    field_index = session["field_index"]

    if action == "cancel":
        clear_edit_session(context)
        await query.message.reply_text("Дію скасовано.")
        return ConversationHandler.END

    if field_index >= len(EDITABLE_FIELDS):
        if action != "save":
            await query.message.reply_text("Натисніть «Зберегти» або «Скасувати».")
            return EDIT_ACTION

        draft = session["draft"]
        payload_error = validate_lesson_payload(draft)
        if payload_error:
            await query.message.reply_text(
                f"Не вдалося зберегти: {payload_error}\n"
                "Виправте дані командою /admin_edit."
            )
            clear_edit_session(context)
            return ConversationHandler.END

        try:
            updated = update_lesson(
                lesson_id=int(draft["id"]),
                day_of_week=int(draft["day_of_week"]),
                lesson_number=int(draft["lesson_number"]),
                start_time=str(draft["start_time"]).strip(),
                end_time=str(draft["end_time"]).strip(),
                subject_name=str(draft["subject_name"]).strip(),
                teacher_name=str(draft["teacher_name"]).strip(),
                classroom=str(draft["classroom"]).strip(),
            )
        except sqlite3.IntegrityError:
            await query.message.reply_text(
                "Помилка: конфлікт розкладу. На цей день уже є така пара."
            )
            clear_edit_session(context)
            return ConversationHandler.END

        clear_edit_session(context)
        if updated:
            await query.message.reply_text("Заняття успішно оновлено.")
        else:
            await query.message.reply_text("Не вдалося оновити заняття.")
        return ConversationHandler.END

    if action == "keep":
        session["field_index"] += 1
        return await send_edit_field_prompt(update, context)

    if action == "new":
        field = EDITABLE_FIELDS[field_index]
        session["waiting_input_key"] = field["key"]
        await query.message.reply_text(
            f"{field['label']}.\n{field['input_prompt']}\nДля скасування: /cancel"
        )
        return EDIT_INPUT

    await query.message.reply_text("Невідома дія. Спробуйте ще раз.")
    return EDIT_ACTION


async def admin_edit_input(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Read and validate new value for selected edit field."""
    session = get_edit_session(context)
    if not session:
        await update.effective_message.reply_text("Сесію редагування не знайдено. Запустіть /admin_edit.")
        return ConversationHandler.END

    field_index = session["field_index"]
    if field_index >= len(EDITABLE_FIELDS):
        await update.effective_message.reply_text("Усі поля вже пройдено. Натисніть «Зберегти» або «Скасувати».")
        return EDIT_ACTION

    field = EDITABLE_FIELDS[field_index]
    field_key = field["key"]
    raw_value = update.effective_message.text.strip()

    if field_key == "day_of_week":
        day_index = parse_day_input(raw_value)
        if day_index is None:
            await update.effective_message.reply_text(
                "Невірний день. Введіть 1-7 або назву дня."
            )
            return EDIT_INPUT
        session["draft"][field_key] = day_index

    elif field_key == "lesson_number":
        if not raw_value.isdigit() or int(raw_value) <= 0:
            await update.effective_message.reply_text(
                "Номер пари має бути додатнім цілим числом."
            )
            return EDIT_INPUT
        session["draft"][field_key] = int(raw_value)

    elif field_key == "start_time":
        if not is_valid_time(raw_value):
            await update.effective_message.reply_text("Невірний формат часу. Використайте HH:MM.")
            return EDIT_INPUT
        session["draft"][field_key] = raw_value

    elif field_key == "end_time":
        if not is_valid_time(raw_value):
            await update.effective_message.reply_text("Невірний формат часу. Використайте HH:MM.")
            return EDIT_INPUT
        start_time = str(session["draft"]["start_time"])
        if time_to_minutes(raw_value) <= time_to_minutes(start_time):
            await update.effective_message.reply_text(
                "Час завершення має бути пізніше за час початку."
            )
            return EDIT_INPUT
        session["draft"][field_key] = raw_value

    else:
        if not raw_value:
            await update.effective_message.reply_text("Поле не може бути порожнім.")
            return EDIT_INPUT
        session["draft"][field_key] = raw_value

    session.pop("waiting_input_key", None)
    session["field_index"] += 1
    return await send_edit_field_prompt(update, context)


async def admin_delete_start(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Start delete conversation."""
    if not await ensure_admin(update):
        return ConversationHandler.END

    await update.effective_message.reply_text(
        "Видалення заняття.\n"
        "Введіть ID заняття для видалення.\n"
        "Для скасування: /cancel"
    )
    return DELETE_ID


async def admin_delete_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Delete lesson by ID."""
    _ = context
    value = update.effective_message.text.strip()
    if not value.isdigit():
        await update.effective_message.reply_text("ID має бути цілим числом.")
        return DELETE_ID

    lesson_id = int(value)
    if delete_lesson(lesson_id):
        await update.effective_message.reply_text("Заняття успішно видалено.")
    else:
        await update.effective_message.reply_text("Заняття з таким ID не знайдено.")
    return ConversationHandler.END


async def cancel_conversation(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Cancel any admin conversation."""
    context.user_data.pop("new_lesson", None)
    clear_edit_session(context)
    await update.effective_message.reply_text("Дію скасовано.")
    return ConversationHandler.END


async def unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle unknown commands."""
    _ = context
    await update.effective_message.reply_text(
        "Невідома команда. Скористайтеся кнопками меню або /help.",
        reply_markup=build_main_menu_keyboard(),
    )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log errors and notify user."""
    logger.exception("Unexpected error: %s", context.error)

    if isinstance(update, Update) and update.effective_message:
        await update.effective_message.reply_text(
            "Сталася несподівана помилка. Спробуйте ще раз пізніше."
        )


def register_handlers(application: Application) -> None:
    """Register all handlers in the Telegram application."""
    add_conversation = ConversationHandler(
        entry_points=[CommandHandler("admin_add", admin_add_start)],
        states={
            ADD_DAY: [MessageHandler(filters.TEXT & ~filters.COMMAND, admin_add_day)],
            ADD_NUMBER: [MessageHandler(filters.TEXT & ~filters.COMMAND, admin_add_number)],
            ADD_START: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, admin_add_start_time)
            ],
            ADD_END: [MessageHandler(filters.TEXT & ~filters.COMMAND, admin_add_end_time)],
            ADD_SUBJECT: [MessageHandler(filters.TEXT & ~filters.COMMAND, admin_add_subject)],
            ADD_TEACHER: [MessageHandler(filters.TEXT & ~filters.COMMAND, admin_add_teacher)],
            ADD_CLASSROOM: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, admin_add_classroom)
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel_conversation)],
    )

    edit_conversation = ConversationHandler(
        entry_points=[CommandHandler("admin_edit", admin_edit_start)],
        states={
            EDIT_ID: [MessageHandler(filters.TEXT & ~filters.COMMAND, admin_edit_id)],
            EDIT_ACTION: [
                CallbackQueryHandler(
                    admin_edit_action, pattern=r"^edit_(keep|new|cancel|save)$"
                )
            ],
            EDIT_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, admin_edit_input)],
        },
        fallbacks=[CommandHandler("cancel", cancel_conversation)],
    )

    delete_conversation = ConversationHandler(
        entry_points=[CommandHandler("admin_delete", admin_delete_start)],
        states={
            DELETE_ID: [MessageHandler(filters.TEXT & ~filters.COMMAND, admin_delete_id)],
        },
        fallbacks=[CommandHandler("cancel", cancel_conversation)],
    )

    fitm_conversation = ConversationHandler(
        entry_points=[
            CommandHandler("fitm", fitm_command),
            CommandHandler("fitm_teacher", fitm_teacher_command),
            CommandHandler("fitm_group", fitm_group_command),
            MessageHandler(filters.Regex(FITM_MENU_ENTRY_REGEX), main_menu_button_router),
        ],
        states={
            FITM_ENTITY_INPUT: [
                CallbackQueryHandler(fitm_callback, pattern=r"^fitm_"),
                MessageHandler(filters.Regex(MAIN_MENU_REGEX), main_menu_button_router),
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND & ~filters.Regex(MAIN_MENU_REGEX),
                    fitm_entity_input,
                ),
            ],
        },
        fallbacks=[CommandHandler("cancel", fitm_cancel)],
    )

    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("today", today_command))
    application.add_handler(CommandHandler("tomorrow", tomorrow_command))
    application.add_handler(CommandHandler("week", week_command))
    application.add_handler(CommandHandler("day", choose_day_command))
    application.add_handler(CommandHandler("next", next_command))
    application.add_handler(CommandHandler("search_subject", search_subject_command))
    application.add_handler(CommandHandler("free_today", free_today_command))
    application.add_handler(CommandHandler("my_selection", my_selection_command))
    application.add_handler(CommandHandler("admin_list", admin_list_command))
    application.add_handler(add_conversation)
    application.add_handler(edit_conversation)
    application.add_handler(delete_conversation)
    application.add_handler(fitm_conversation)
    application.add_handler(CallbackQueryHandler(fitm_day_callback, pattern=r"^fitmday_(\d|close)$"))
    application.add_handler(CallbackQueryHandler(day_callback, pattern=r"^day_(\d|close)$"))
    application.add_handler(MessageHandler(filters.Regex(HELP_MENU_REGEX), help_command))
    application.add_handler(MessageHandler(filters.COMMAND, unknown_command))
