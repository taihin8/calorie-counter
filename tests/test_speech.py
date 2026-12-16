import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from services.speech import parse_food_text

def test_parse_with_calories_and_grams():
    name, cal, grams = parse_food_text("яблоко 52 калории на 200 грамм")
    assert name == "яблоко"
    assert cal == 52
    assert grams == 200

def test_parse_with_kcal_word():
    name, cal, grams = parse_food_text("гречка 350 ккал 150 грамм")
    assert name == "гречка"
    assert cal == 350
    assert grams == 150

def test_parse_name_only():
    name, cal, grams = parse_food_text("молоко")
    assert name == "молоко"
    assert cal is None
    assert grams is None

def test_parse_no_units():
    name, cal, grams = parse_food_text("чай")
    assert name == "чай"

def test_parse_decimal():
    name, cal, grams = parse_food_text("творог 121,5 калорий на 100 грамм")
    assert cal == 121.5
    assert grams == 100

def test_parse_number_without_unit_after_name():
    name, cal, grams = parse_food_text("яблоко 52")
    assert name == "яблоко"
    assert cal == 52
    assert grams is None

def test_parse_attached_unit():
    assert parse_food_text("яблоко 100г") == ("яблоко", None, 100)
    assert parse_food_text("яблоко 52ккал") == ("яблоко", 52, None)

def test_parse_zero_calories():
    assert parse_food_text("вода 0 ккал")[1] == 0

def test_parse_percent_stays_in_name():
    name, cal, grams = parse_food_text("творог 5% 121 ккал")
    assert name == "творог 5%"
    assert cal == 121
    assert grams is None

def test_parse_quantity_before_name():
    assert parse_food_text("2 яблока") == ("яблока", None, None)

def test_parse_only_calories_has_no_name():
    assert parse_food_text("100 калорий") == ("", 100, None)
