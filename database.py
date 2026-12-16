import sqlite3
import os
import hashlib
import hmac
import math
import secrets
from datetime import date, timedelta

DB_PATH = None  # задаётся при первом обращении

# Пароли хранятся только как хеш PBKDF2; старые открытые пароли
# переводятся на хеш при первом успешном входе.
_PASSWORD_PREFIX = "pbkdf2_sha256"
_PASSWORD_ITERATIONS = 100_000


def _hash_password(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", str(password or "").encode("utf-8"),
        bytes.fromhex(salt), _PASSWORD_ITERATIONS).hex()
    return f"{_PASSWORD_PREFIX}${_PASSWORD_ITERATIONS}${salt}${digest}"


def _is_password_hash(stored):
    return isinstance(stored, str) and stored.startswith(_PASSWORD_PREFIX + "$")


def _verify_password(password, stored):
    """Проверяет пароль; поддерживает старые записи открытым текстом."""
    password = str(password or "")
    if _is_password_hash(stored):
        try:
            _, iterations, salt, digest = stored.split("$", 3)
            calc = hashlib.pbkdf2_hmac(
                "sha256", password.encode("utf-8"),
                bytes.fromhex(salt), int(iterations)).hex()
        except (ValueError, TypeError):
            return False
        return hmac.compare_digest(calc, digest)
    return hmac.compare_digest(password, str(stored or ""))


def _default_db_path():
    """Путь к БД. На десктопе — instance/ в проекте, на Android — домашняя папка
    приложения (песочница), куда можно писать."""
    # 1. явный путь из окружения
    env = os.environ.get("CALORIE_DB_PATH")
    if env:
        return env
    # 2. папка проекта (десктоп/разработка) — тот же путь, что и раньше
    proj = os.path.join(os.path.dirname(__file__), '..', 'instance', 'app.db')
    try:
        os.makedirs(os.path.dirname(proj), exist_ok=True)
        with open(proj, 'a'):
            pass
        return proj
    except OSError:
        pass
    # 3. домашняя папка пользователя (Android)
    home = os.path.join(os.path.expanduser('~'), 'calorie_counter.db')
    return home


def get_db():
    global DB_PATH
    if DB_PATH is None:
        DB_PATH = _default_db_path()
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn

def init_db():
    conn = get_db()
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS food_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            date TEXT NOT NULL,
            product_name TEXT NOT NULL,
            calories REAL NOT NULL,
            grams REAL DEFAULT 100,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            text TEXT NOT NULL,
            date TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'day',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS alarms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            days TEXT NOT NULL DEFAULT '1111111',
            start_time TEXT NOT NULL DEFAULT '08:00',
            end_time TEXT NOT NULL DEFAULT '09:00',
            interval_minutes INTEGER NOT NULL DEFAULT 60,
            sound_id INTEGER NOT NULL DEFAULT 0,
            last_fired TEXT,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            remind_date TEXT NOT NULL,
            text TEXT NOT NULL,
            annual INTEGER NOT NULL DEFAULT 1,
            last_stage TEXT,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
    ''')
    # миграция: добавляем колонку цели калорий
    cols = [r['name'] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
    if 'calorie_goal' not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN calorie_goal REAL DEFAULT 2000")
    if 'theme' not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN theme TEXT DEFAULT 'light'")
    if 'note_font_size' not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN note_font_size INTEGER DEFAULT 10")
    if 'reminder_font_size' not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN reminder_font_size INTEGER DEFAULT 10")
    # миграция: заметки бывают на день или постоянные.
    # Заметки, созданные до появления категорий, считаются постоянными.
    note_cols = [r['name'] for r in conn.execute("PRAGMA table_info(notes)").fetchall()]
    if 'kind' not in note_cols:
        conn.execute("ALTER TABLE notes ADD COLUMN kind TEXT NOT NULL DEFAULT 'permanent'")
    migrated = conn.execute(
        "SELECT value FROM meta WHERE key = ?", ("notes_kind_v1",)).fetchone()
    if not migrated:
        # 1.3.0 уже успел пометить старые заметки как 'day' — переносим их
        # в постоянные один раз; заметки на день, созданные позже, не трогаем.
        conn.execute("UPDATE notes SET kind = 'permanent' WHERE kind = 'day'")
        conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            ("notes_kind_v1", "1"))
    # миграция: отметка последнего звонка (чтобы не звонить дважды)
    alarm_cols = [r['name'] for r in conn.execute("PRAGMA table_info(alarms)").fetchall()]
    if 'last_fired' not in alarm_cols:
        conn.execute("ALTER TABLE alarms ADD COLUMN last_fired TEXT")
    conn.commit()
    conn.close()

def add_user(username, password):
    conn = get_db()
    try:
        conn.execute("INSERT INTO users (username, password) VALUES (?, ?)",
                     (username, _hash_password(password)))
        conn.commit()
        return conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()['id']
    except sqlite3.IntegrityError:
        return None
    finally:
        conn.close()

def get_user(username, password):
    conn = get_db()
    row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if not row or not _verify_password(password, row['password']):
        conn.close()
        return None
    user = dict(row)
    if not _is_password_hash(row['password']):
        # миграция: были открытым текстом — сохраняем хеш
        user['password'] = _hash_password(password)
        conn.execute("UPDATE users SET password = ? WHERE id = ?",
                     (user['password'], row['id']))
        conn.commit()
    conn.close()
    return user

def get_user_by_username(username):
    """Для автовхода: достаёт пользователя по логину без пароля."""
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    conn.close()
    return dict(user) if user else None

def add_food_entry(user_id, product_name, calories, grams=100, entry_date=None):
    entry_date = entry_date or str(date.today())
    conn = get_db()
    conn.execute("INSERT INTO food_entries (user_id, date, product_name, calories, grams) VALUES (?, ?, ?, ?, ?)",
                 (user_id, entry_date, product_name, calories, grams))
    conn.commit()
    conn.close()

def get_daily_food(user_id, entry_date=None):
    entry_date = entry_date or str(date.today())
    conn = get_db()
    rows = conn.execute("SELECT * FROM food_entries WHERE user_id = ? AND date = ? ORDER BY id", (user_id, entry_date)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_daily_calories(user_id, entry_date=None):
    entry_date = entry_date or str(date.today())
    conn = get_db()
    row = conn.execute("SELECT COALESCE(SUM(calories * grams / 100.0), 0) as total FROM food_entries WHERE user_id = ? AND date = ?", (user_id, entry_date)).fetchone()
    conn.close()
    return row['total']

NOTE_KINDS = ("day", "permanent")


def _check_note_kind(kind):
    if kind not in NOTE_KINDS:
        raise ValueError(f"Неизвестный вид заметки: {kind}")


def add_note(user_id, text, entry_date=None, kind="day"):
    _check_note_kind(kind)
    entry_date = entry_date or str(date.today())
    conn = get_db()
    conn.execute(
        "INSERT INTO notes (user_id, text, date, kind) VALUES (?, ?, ?, ?)",
        (user_id, text, entry_date, kind))
    conn.commit()
    conn.close()

def get_notes(user_id, entry_date=None, kind=None):
    if kind is not None:
        _check_note_kind(kind)
    conn = get_db()
    query = "SELECT * FROM notes WHERE user_id = ?"
    params = [user_id]
    if kind:
        query += " AND kind = ?"
        params.append(kind)
    if entry_date and kind != "permanent":
        query += " AND date = ?"
        params.append(entry_date)
    if kind == "permanent":
        query += " ORDER BY id DESC"
    else:
        query += " ORDER BY date DESC, id DESC"
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def set_note_kind(note_id, kind, entry_date=None):
    """Переносит заметку между «на день» и «постоянные»."""
    _check_note_kind(kind)
    conn = get_db()
    if kind == "day":
        entry_date = entry_date or str(date.today())
        conn.execute("UPDATE notes SET kind = ?, date = ? WHERE id = ?",
                     (kind, entry_date, note_id))
    else:
        conn.execute("UPDATE notes SET kind = ? WHERE id = ?", (kind, note_id))
    conn.commit()
    conn.close()
def delete_note(note_id):
    conn = get_db()
    conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
    conn.commit()
    conn.close()

def update_note(note_id, text):
    conn = get_db()
    conn.execute("UPDATE notes SET text = ? WHERE id = ?", (text, note_id))
    conn.commit()
    conn.close()

def delete_food_entry(entry_id):
    conn = get_db()
    conn.execute("DELETE FROM food_entries WHERE id = ?", (entry_id,))
    conn.commit()
    conn.close()

def update_food_entry(entry_id, product_name, calories, grams, entry_date=None):
    conn = get_db()
    if entry_date:
        conn.execute(
            "UPDATE food_entries SET product_name = ?, calories = ?, grams = ?, date = ? WHERE id = ?",
            (product_name, calories, grams, entry_date, entry_id))
    else:
        conn.execute("UPDATE food_entries SET product_name = ?, calories = ?, grams = ? WHERE id = ?",
                     (product_name, calories, grams, entry_id))
    conn.commit()
    conn.close()

def get_entry_dates(user_id):
    """Возвращает список дат, в которые есть внесённые продукты"""
    conn = get_db()
    rows = conn.execute("SELECT DISTINCT date FROM food_entries WHERE user_id = ?", (user_id,)).fetchall()
    conn.close()
    return [r['date'] for r in rows]


def get_daily_totals(user_id):
    """Сумма ккал по датам: {дата: ккал}. Для подсветки календаря."""
    conn = get_db()
    rows = conn.execute(
        "SELECT date, SUM(calories * grams / 100.0) AS total "
        "FROM food_entries WHERE user_id = ? GROUP BY date", (user_id,)).fetchall()
    conn.close()
    return {r['date']: r['total'] or 0 for r in rows}


def get_period_stats(user_id, end_date, days=7):
    """(среднее ккал в день с записями, число дней с записями) за период."""
    end = date.fromisoformat(end_date)
    start = end - timedelta(days=days - 1)
    conn = get_db()
    rows = conn.execute(
        "SELECT date, SUM(calories * grams / 100.0) AS total "
        "FROM food_entries WHERE user_id = ? AND date BETWEEN ? AND ? "
        "GROUP BY date", (user_id, start.isoformat(), end.isoformat())).fetchall()
    conn.close()
    totals = [r['total'] or 0 for r in rows]
    if not totals:
        return 0.0, 0
    return sum(totals) / len(totals), len(totals)


def get_recent_products(user_id, limit=5):
    """Последние уникальные продукты пользователя (свежие сверху)."""
    conn = get_db()
    rows = conn.execute(
        "SELECT product_name, calories, grams FROM food_entries "
        "WHERE user_id = ? ORDER BY id DESC", (user_id,)).fetchall()
    conn.close()
    seen = set()
    result = []
    for r in rows:
        key = r['product_name'].strip().lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(dict(r))
        if len(result) >= limit:
            break
    return result

DEFAULT_GOAL = 2000

def get_calorie_goal(user_id):
    conn = get_db()
    row = conn.execute("SELECT calorie_goal FROM users WHERE id = ?", (user_id,)).fetchone()
    conn.close()
    value = row['calorie_goal'] if row else None
    return value if value is not None and value > 0 else DEFAULT_GOAL

def set_calorie_goal(user_id, goal):
    goal = float(goal)
    if not math.isfinite(goal) or goal <= 0:
        raise ValueError("Цель должна быть положительным числом")
    conn = get_db()
    conn.execute("UPDATE users SET calorie_goal = ? WHERE id = ?", (goal, user_id))
    conn.commit()
    conn.close()

def get_goal_progress(user_id, entry_date=None):
    """Возвращает (цель, съедено, осталось). Остаток может быть отрицательным."""
    goal = get_calorie_goal(user_id)
    eaten = get_daily_calories(user_id, entry_date)
    return goal, eaten, goal - eaten

DEFAULT_THEME = 'light'
# Размер шрифта текста (заметки, напоминания): 10 / 12 / 14
# 8 слишком мелкий на телефоне, поэтому в наборе его нет
NOTE_FONT_SIZES = (10, 12, 14)
DEFAULT_NOTE_FONT = 10

def get_theme(user_id):
    conn = get_db()
    row = conn.execute("SELECT theme FROM users WHERE id = ?", (user_id,)).fetchone()
    conn.close()
    return row['theme'] if row and row['theme'] else DEFAULT_THEME

def set_theme(user_id, theme):
    conn = get_db()
    conn.execute("UPDATE users SET theme = ? WHERE id = ?", (theme, user_id))
    conn.commit()
    conn.close()


def get_note_font_size(user_id):
    """Размер шрифта заметок; неизвестное значение -> DEFAULT_NOTE_FONT."""
    conn = get_db()
    row = conn.execute("SELECT note_font_size FROM users WHERE id = ?", (user_id,)).fetchone()
    conn.close()
    size = row['note_font_size'] if row and row['note_font_size'] else None
    return size if size in NOTE_FONT_SIZES else DEFAULT_NOTE_FONT


def get_reminder_font_size(user_id):
    """Размер шрифта напоминаний; неизвестное значение -> DEFAULT_NOTE_FONT."""
    conn = get_db()
    row = conn.execute("SELECT reminder_font_size FROM users WHERE id = ?",
                       (user_id,)).fetchone()
    conn.close()
    size = row['reminder_font_size'] if row and row['reminder_font_size'] else None
    return size if size in NOTE_FONT_SIZES else DEFAULT_NOTE_FONT


def set_reminder_font_size(user_id, size):
    if size not in NOTE_FONT_SIZES:
        raise ValueError(f"Недопустимый размер шрифта: {size}")
    conn = get_db()
    conn.execute("UPDATE users SET reminder_font_size = ? WHERE id = ?", (size, user_id))
    conn.commit()
    conn.close()


def set_note_font_size(user_id, size):
    if size not in NOTE_FONT_SIZES:
        raise ValueError(f"Недопустимый размер шрифта: {size}")
    conn = get_db()
    conn.execute("UPDATE users SET note_font_size = ? WHERE id = ?", (size, user_id))
    conn.commit()
    conn.close()


# ===== Будильники =====

def get_alarms(user_id):
    conn = get_db()
    rows = conn.execute("SELECT * FROM alarms WHERE user_id = ? ORDER BY id", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_alarm(alarm_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM alarms WHERE id = ?", (alarm_id,)).fetchone()
    conn.close()
    return dict(row) if row else None

def add_alarm(user_id, days, start_time, end_time, interval_minutes, sound_id, enabled=1):
    conn = get_db()
    conn.execute(
        "INSERT INTO alarms (user_id, enabled, days, start_time, end_time, interval_minutes, sound_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (user_id, enabled, days, start_time, end_time, interval_minutes, sound_id))
    conn.commit()
    alarm_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.close()
    return alarm_id

def update_alarm(alarm_id, days, start_time, end_time, interval_minutes, sound_id, enabled):
    conn = get_db()
    conn.execute(
        "UPDATE alarms SET days=?, start_time=?, end_time=?, interval_minutes=?, sound_id=?, enabled=? "
        "WHERE id=?",
        (days, start_time, end_time, interval_minutes, sound_id, enabled, alarm_id))
    conn.commit()
    conn.close()

def set_alarm_enabled(alarm_id, enabled):
    conn = get_db()
    conn.execute("UPDATE alarms SET enabled=? WHERE id=?", (int(enabled), alarm_id))
    conn.commit()
    conn.close()

def mark_alarm_fired(alarm_id, fired_at):
    conn = get_db()
    conn.execute("UPDATE alarms SET last_fired=? WHERE id=?", (fired_at, alarm_id))
    conn.commit()
    conn.close()

def delete_alarm(alarm_id):
    conn = get_db()
    conn.execute("DELETE FROM alarms WHERE id=?", (alarm_id,))
    conn.commit()
    conn.close()


# ===== Напоминания о памятных днях =====

def get_reminders(user_id):
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM reminders WHERE user_id = ? ORDER BY remind_date", (user_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_reminder(reminder_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def add_reminder(user_id, remind_date, text, annual=1):
    conn = get_db()
    conn.execute(
        "INSERT INTO reminders (user_id, remind_date, text, annual) VALUES (?, ?, ?, ?)",
        (user_id, remind_date, text, int(annual)))
    conn.commit()
    reminder_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.close()
    return reminder_id


def update_reminder(reminder_id, remind_date, text, annual):
    conn = get_db()
    conn.execute(
        "UPDATE reminders SET remind_date=?, text=?, annual=? WHERE id=?",
        (remind_date, text, int(annual), reminder_id))
    conn.commit()
    conn.close()


def delete_reminder(reminder_id):
    conn = get_db()
    conn.execute("DELETE FROM reminders WHERE id=?", (reminder_id,))
    conn.commit()
    conn.close()


def mark_reminder_shown(reminder_id, stage):
    """Отмечает, что окно этой стадии уже показано (чтобы не повторяться)."""
    conn = get_db()
    conn.execute("UPDATE reminders SET last_stage=? WHERE id=?", (stage, reminder_id))
    conn.commit()
    conn.close()
