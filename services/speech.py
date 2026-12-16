"""Распознавание речи через микрофон. Запускается в фоне, результат — в колбэк."""
import re

# «52 ккал», «52калории» — число перед словом-единицей
CALORIES_RE = re.compile(r"(\d+[.,]?\d*)\s*(?:ккал|кал(?:ори\w*)?)\b", re.IGNORECASE)
GRAMS_RE = re.compile(r"(\d+[.,]?\d*)\s*(?:грамм\w*|гр|г)\b", re.IGNORECASE)
NUMBER_RE = re.compile(r"\d+[.,]?\d*")
# слова, которые не являются названием продукта
NOISE_WORDS = {
    "на", "по", "в", "с", "со", "и", "около", "примерно", "это", "там",
    "съел", "съела", "ем", "кушал", "кушала",
    "кал", "ккал", "калории", "калорий", "калорию", "калория",
    "грамм", "грамма", "граммов", "гр", "г",
}

def recognize_async(run_in_thread, on_result, on_start=None):
    """Слушает микрофон и вызывает on_result(текст) в потоке Flet.

    run_in_thread — page.run_thread, чтобы обновлять UI.
    on_result    — функция(текст), вызывается после распознавания.
    on_start     — необязательный колбэк, вызывается когда запись началась.
    """
    import threading
    import speech_recognition as sr

    if on_start:
        run_in_thread(on_start)

    def listen():
        r = sr.Recognizer()
        text = ""
        try:
            with sr.Microphone() as source:
                r.adjust_for_ambient_noise(source, duration=0.5)
                audio = r.listen(source, timeout=5, phrase_time_limit=15)
            text = r.recognize_google(audio, language="ru-RU")
        except Exception:
            text = ""
        run_in_thread(lambda: on_result(text))

    threading.Thread(target=listen, daemon=True).start()

def _to_number(text):
    return float(text.replace(',', '.'))

def parse_food_text(text):
    """Разбирает голосовую фразу продукта: 'яблоко 52 калории на 200 грамм'.

    Число без единицы после названия считается калориями (первое) или
    граммами (второе). Возвращает (название, калории, граммы); отсутствующие
    значения — None.
    """
    rest = (text or "").strip()
    calories = None
    grams = None

    # Сначала вынимаем числа с единицами, чтобы они не попали в название
    match = CALORIES_RE.search(rest)
    if match:
        calories = _to_number(match.group(1))
        rest = rest[:match.start()] + " " + rest[match.end():]
    match = GRAMS_RE.search(rest)
    if match:
        grams = _to_number(match.group(1))
        rest = rest[:match.start()] + " " + rest[match.end():]

    name_parts = []
    for raw in rest.split():
        token = raw.strip(".,!?;:()[]{}\"«»")
        if not token:
            continue
        low = token.lower()
        if low in NOISE_WORDS or low.startswith("калори") or low.startswith("грамм"):
            continue
        if NUMBER_RE.fullmatch(token):
            # число в начале фразы — это количество («2 яблока»), не порция
            if name_parts:
                value = _to_number(token)
                if calories is None:
                    calories = value
                elif grams is None:
                    grams = value
            continue
        name_parts.append(token)

    return " ".join(name_parts).strip(), calories, grams
