import sys
import os
from datetime import date
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

def test_database_imports():
    """Проверяем, что модули импортируются"""
    import database
    assert database is not None

def test_shift_month():
    """Переключение месяца календаря назад/вперёд, включая переход через год."""
    from datetime import datetime
    from screens.diary import _shift_month

    d = datetime(2026, 11, 1)
    assert _shift_month(d, -1).strftime('%Y-%m') == '2026-10'
    assert _shift_month(d, 1).strftime('%Y-%m') == '2026-12'
    assert _shift_month(datetime(2026, 1, 1), -1).strftime('%Y-%m') == '2025-12'
    assert _shift_month(datetime(2026, 12, 1), 1).strftime('%Y-%m') == '2027-01'

def test_open_themes_shows_dialog():
    """Диалог темы должен реально показываться (регрессия: блок висел в open_alarms)."""
    import inspect
    from screens import diary
    src = inspect.getsource(diary.diary_screen)
    head, sep, tail = src.partition("def open_themes(e):")
    body = tail.partition("def open_alarms(e):")[0]
    assert "page.show_dialog(dialog)" in body

def test_init_db():
    """Проверяем создание базы"""
    import database
    import tempfile
    tmp = tempfile.mkdtemp()
    database.DB_PATH = os.path.join(tmp, 'test.db')
    database.init_db()
    assert os.path.exists(database.DB_PATH)


def test_format_date():
    from screens.diary import _format_date
    assert _format_date(date.today().isoformat()).startswith("Сегодня, ")
    assert _format_date("2026-12-15") == "15.12.2026, вт"


def test_parse_goal():
    from screens.diary import _parse_goal
    assert _parse_goal("2000") == 2000
    assert _parse_goal(" 1500,5 ") == 1500.5
    for bad in ("", "abc", "0", "-10", "999999", "nan"):
        with pytest.raises(ValueError):
            _parse_goal(bad)


def test_parse_food_input():
    from screens.diary import _parse_food_input
    assert _parse_food_input("  Яблоко ", "52,5", "150") == ("Яблоко", 52.5, 150)
    # калории не указаны — берём из базы, 0 ккал тоже допустимый ответ
    assert _parse_food_input("вода", "", "") == ("вода", 0, 100)
    with pytest.raises(ValueError):
        _parse_food_input("", "100", "100")
    with pytest.raises(ValueError):
        _parse_food_input("Продукт", "abc", "100")
    with pytest.raises(ValueError):
        _parse_food_input("Продукт", "-1", "100")
    with pytest.raises(ValueError):
        _parse_food_input("Продукт", "100", "0")
    with pytest.raises(ValueError):
        _parse_food_input("Продукт", "100", "abc")
