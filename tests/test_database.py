import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import database
import tempfile
import pytest

def setup_function():
    # Use temp DB for tests
    tmp = tempfile.mkdtemp()
    database.DB_PATH = os.path.join(tmp, 'test.db')
    database.init_db()

def test_add_and_get_user():
    uid = database.add_user('testuser', 'pass123')
    assert uid is not None
    user = database.get_user('testuser', 'pass123')
    assert user['username'] == 'testuser'

def test_duplicate_user():
    database.add_user('dup', 'p1')
    assert database.add_user('dup', 'p2') is None

def test_wrong_password():
    database.add_user('u', 'correct')
    assert database.get_user('u', 'wrong') is None

def test_get_user_by_username():
    database.add_user('auto', 'p')
    user = database.get_user_by_username('auto')
    assert user is not None
    assert user['username'] == 'auto'

def test_get_user_by_username_missing():
    assert database.get_user_by_username('no_such_user') is None

def test_add_and_calc_calories():
    uid = database.add_user('cal', 'p')
    database.add_food_entry(uid, 'Яблоко', 52, 200)
    database.add_food_entry(uid, 'Хлеб', 260, 100)
    total = database.get_daily_calories(uid)
    # 52*2 + 260 = 364
    assert total == 364

def test_daily_food_empty_by_default():
    uid = database.add_user('d', 'p')
    assert database.get_daily_food(uid) == []

def test_add_and_get_notes():
    uid = database.add_user('n', 'p')
    database.add_note(uid, 'Тестовая заметка')
    notes = database.get_notes(uid)
    assert len(notes) == 1
    assert notes[0]['text'] == 'Тестовая заметка'

def test_delete_note():
    uid = database.add_user('nd', 'p')
    database.add_note(uid, 'Удалить меня')
    notes = database.get_notes(uid)
    database.delete_note(notes[0]['id'])
    assert database.get_notes(uid) == []

def test_update_note():
    uid = database.add_user('nu', 'p')
    database.add_note(uid, 'Старый текст')
    notes = database.get_notes(uid)
    database.update_note(notes[0]['id'], 'Новый текст')
    notes = database.get_notes(uid)
    assert notes[0]['text'] == 'Новый текст'

def test_delete_food_entry():
    uid = database.add_user('fd', 'p')
    database.add_food_entry(uid, 'Продукт', 100, 100)
    entries = database.get_daily_food(uid)
    database.delete_food_entry(entries[0]['id'])
    assert database.get_daily_food(uid) == []

def test_update_food_entry():
    uid = database.add_user('fu', 'p')
    database.add_food_entry(uid, 'Старое', 100, 100)
    entries = database.get_daily_food(uid)
    database.update_food_entry(entries[0]['id'], 'Новое', 200, 50)
    entries = database.get_daily_food(uid)
    assert entries[0]['product_name'] == 'Новое'
    assert entries[0]['calories'] == 200
    assert entries[0]['grams'] == 50

def test_get_entry_dates():
    uid = database.add_user('gd', 'p')
    # default date
    database.add_food_entry(uid, 'Продукт', 100, 100)
    # another date
    database.add_food_entry(uid, 'Другой', 50, 100, '2026-10-01')
    dates = database.get_entry_dates(uid)
    assert len(dates) == 2

def test_default_goal():
    uid = database.add_user('goal', 'p')
    assert database.get_calorie_goal(uid) == database.DEFAULT_GOAL

def test_set_goal():
    uid = database.add_user('goalset', 'p')
    database.set_calorie_goal(uid, 1500)
    assert database.get_calorie_goal(uid) == 1500

def test_goal_progress():
    uid = database.add_user('gp', 'p')
    database.set_calorie_goal(uid, 1000)
    database.add_food_entry(uid, 'Еда', 300, 100)
    goal, eaten, left = database.get_goal_progress(uid)
    assert goal == 1000
    assert eaten == 300
    assert left == 700

def test_goal_over():
    uid = database.add_user('go', 'p')
    database.set_calorie_goal(uid, 500)
    database.add_food_entry(uid, 'Много', 800, 100)
    goal, eaten, left = database.get_goal_progress(uid)
    assert left < 0

def test_default_theme():
    uid = database.add_user('theme', 'p')
    assert database.get_theme(uid) == database.DEFAULT_THEME

def test_set_theme():
    uid = database.add_user('themeset', 'p')
    database.set_theme(uid, 'green')
    assert database.get_theme(uid) == 'green'


def test_password_is_hashed():
    """В базе не должно оставаться пароля открытым текстом."""
    uid = database.add_user('hashed', 'secret')
    conn = database.get_db()
    stored = conn.execute("SELECT password FROM users WHERE id = ?", (uid,)).fetchone()['password']
    conn.close()
    assert stored != 'secret'
    assert stored.startswith('pbkdf2_sha256$')
    assert database.get_user('hashed', 'secret')['username'] == 'hashed'


def test_legacy_plaintext_password_upgraded_on_login():
    """Старый пользователь с паролем открытым текстом входит и получает хеш."""
    conn = database.get_db()
    conn.execute("INSERT INTO users (username, password) VALUES (?, ?)", ("legacy", "plain"))
    conn.commit()
    conn.close()
    assert database.get_user("legacy", "plain")["username"] == "legacy"
    conn = database.get_db()
    stored = conn.execute("SELECT password FROM users WHERE username = 'legacy'").fetchone()['password']
    conn.close()
    assert stored.startswith('pbkdf2_sha256$')
    assert database.get_user("legacy", "plain") is not None
    assert database.get_user("legacy", "wrong") is None


def test_goal_rejects_non_positive_and_non_finite():
    uid = database.add_user('badgoal', 'p')
    for bad in (0, -100, float('nan'), float('inf')):
        with pytest.raises(ValueError):
            database.set_calorie_goal(uid, bad)


def test_notes_filter_by_date():
    uid = database.add_user('notedate', 'p')
    database.add_note(uid, 'первая', '2026-01-01')
    database.add_note(uid, 'вторая', '2026-01-02')
    assert len(database.get_notes(uid)) == 2
    assert [n['text'] for n in database.get_notes(uid, '2026-01-02')] == ['вторая']


def test_note_kinds_and_move():
    uid = database.add_user('notekinds', 'p')
    database.add_note(uid, 'постоянная', '2026-01-01', kind='permanent')
    database.add_note(uid, 'на день', '2026-01-02', kind='day')
    permanent = database.get_notes(uid, kind='permanent')
    assert [n['text'] for n in permanent] == ['постоянная']
    today = database.get_notes(uid, '2026-01-02', kind='day')
    assert [n['text'] for n in today] == ['на день']
    # постоянная не зависит от выбранной даты
    assert database.get_notes(uid, '2026-01-02', kind='permanent') == permanent

    note_id = permanent[0]['id']
    database.set_note_kind(note_id, 'day', '2026-01-03')
    assert database.get_notes(uid, kind='permanent') == []
    moved = database.get_notes(uid, '2026-01-03', kind='day')
    assert [n['text'] for n in moved] == ['постоянная']

    database.set_note_kind(note_id, 'permanent')
    assert [n['text'] for n in database.get_notes(uid, kind='permanent')] == ['постоянная']
    assert database.get_notes(uid, '2026-01-03', kind='day') == []
    with pytest.raises(ValueError):
        database.set_note_kind(note_id, 'unknown')


def test_notes_kind_migration_from_old_schema():
    import sqlite3
    tmp = tempfile.mkdtemp()
    database.DB_PATH = os.path.join(tmp, 'old.db')
    conn = sqlite3.connect(database.DB_PATH)
    conn.execute("""CREATE TABLE notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        text TEXT NOT NULL,
        date TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("INSERT INTO notes (user_id, text, date) VALUES (1, 'старая', '2026-01-01')")
    conn.commit()
    conn.close()
    database.init_db()
    cols = [r['name'] for r in database.get_db().execute("PRAGMA table_info(notes)").fetchall()]
    assert 'kind' in cols
    # заметки, созданные до появления категорий, попадают в постоянные
    old = database.get_notes(1, kind='permanent')
    assert [n['text'] for n in old] == ['старая']
    assert database.get_notes(1, '2026-01-01', kind='day') == []


def test_notes_day_from_130_migrated_once():
    """После 1.3.0 старые day-заметки один раз переносятся в постоянные."""
    import sqlite3
    tmp = tempfile.mkdtemp()
    database.DB_PATH = os.path.join(tmp, 'v130.db')
    conn = sqlite3.connect(database.DB_PATH)
    conn.execute("""CREATE TABLE notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        text TEXT NOT NULL,
        date TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'day',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("INSERT INTO notes (user_id, text, date, kind) VALUES (1, 'старая', '2026-01-01', 'day')")
    conn.commit()
    conn.close()
    database.init_db()
    assert [n['text'] for n in database.get_notes(1, kind='permanent')] == ['старая']
    assert database.get_notes(1, '2026-01-01', kind='day') == []
    # новая заметка на день после миграции остаётся на день
    database.add_note(1, 'новая на день', '2026-01-02', kind='day')
    database.init_db()
    assert [n['text'] for n in database.get_notes(1, '2026-01-02', kind='day')] == ['новая на день']


def test_update_food_entry_moves_date():
    uid = database.add_user('move', 'p')
    database.add_food_entry(uid, 'Продукт', 100, 100, '2026-01-01')
    entry = database.get_daily_food(uid, '2026-01-01')[0]
    database.update_food_entry(entry['id'], 'Продукт', 100, 100, '2026-01-02')
    assert database.get_daily_food(uid, '2026-01-01') == []
    assert [e['product_name'] for e in database.get_daily_food(uid, '2026-01-02')] == ['Продукт']


def test_daily_totals_and_period_stats():
    uid = database.add_user('stats', 'p')
    database.add_food_entry(uid, 'A', 100, 100, '2026-01-01')  # 100
    database.add_food_entry(uid, 'B', 200, 50, '2026-01-01')   # 100
    database.add_food_entry(uid, 'C', 300, 100, '2026-01-02')  # 300
    database.add_food_entry(uid, 'D', 500, 100, '2025-12-20')  # вне периода
    totals = database.get_daily_totals(uid)
    assert totals['2026-01-01'] == 200
    assert totals['2026-01-02'] == 300
    avg, days = database.get_period_stats(uid, '2026-01-02', 7)
    assert avg == 250
    assert days == 2


def test_recent_products_unique_newest_first():
    uid = database.add_user('recent', 'p')
    database.add_food_entry(uid, 'Яблоко', 52, 100, '2026-01-01')
    database.add_food_entry(uid, 'Хлеб', 265, 50, '2026-01-02')
    database.add_food_entry(uid, 'яблоко', 52, 200, '2026-01-03')
    names = [p['product_name'] for p in database.get_recent_products(uid)]
    assert len(names) == 2
    assert names[0].lower() == 'яблоко'
    assert names[1] == 'Хлеб'
