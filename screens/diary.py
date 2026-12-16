import flet as ft
from datetime import date, datetime, timedelta
from calendar import monthrange
import math
import time
from database import (add_food_entry, get_daily_food, get_daily_calories,
                      add_note, get_notes, delete_note, update_note, set_note_kind,
                      delete_food_entry, update_food_entry,
                      get_daily_totals, get_period_stats, get_recent_products,
                      get_calorie_goal, set_calorie_goal, get_goal_progress,
                      get_theme, set_theme, get_note_font_size, set_note_font_size,
                      get_reminder_font_size, set_reminder_font_size,
                      NOTE_FONT_SIZES)
from services.speech import recognize_async, parse_food_text
from services.food_db import guess_calories, search_food
from services.themes import THEMES, apply_theme
from services.ui_style import (card, row_card, section_title, hint, empty,
                                ok_color, warn_color, badge)

GREEN = ft.Colors.GREEN_400
# Приглушённый текст. ON_SURFACE_VARIANT тема подбирает сама, поэтому
# подписи читаются и на светлой, и на тёмной теме. GREY_300 на светлом фоне
# давал контраст 1.1:1 — текст был практически не виден.
GREY = ft.Colors.ON_SURFACE_VARIANT

MONTHS_RU = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
             "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь")
WEEKDAYS_SHORT = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
GOAL_MIN, GOAL_MAX = 500, 10000

def _shift_month(month_first, delta):
    """Первый день месяца ±delta месяцев (delta = -1 или +1)."""
    # −1: день назад от 1-го = 1-е прошлого месяца; +1: 1-е + 32 дня = 1-е следующего
    shifted = month_first - timedelta(days=1) if delta < 0 else month_first + timedelta(days=32)
    return shifted.replace(day=1)

def _format_date(iso_date):
    """Дата для шапки: «Сегодня, 16.12.2026, ср» или «15.12.2026, вт»."""
    d = date.fromisoformat(iso_date)
    prefix = "Сегодня, " if d == date.today() else ""
    return f"{prefix}{d.strftime('%d.%m.%Y')}, {WEEKDAYS_SHORT[d.weekday()]}"

def _parse_goal(value):
    """Проверяет цель из поля ввода; возвращает float или бросает ValueError."""
    text = str(value or "").strip().replace(",", ".")
    try:
        goal = float(text)
    except ValueError:
        raise ValueError("Введите число") from None
    if not math.isfinite(goal) or not GOAL_MIN <= goal <= GOAL_MAX:
        raise ValueError(f"Цель от {GOAL_MIN} до {GOAL_MAX} ккал")
    return goal

def _parse_food_input(name, calories_text, grams_text):
    """Проверяет поля продукта. Возвращает (название, ккал/100г, граммы)."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Введите название")
    cal_text = str(calories_text or "").strip().replace(",", ".")
    if not cal_text:
        cal = guess_calories(name)
        if cal is None:
            raise ValueError("Укажите калории")
    else:
        try:
            cal = float(cal_text)
        except ValueError:
            raise ValueError("Калории должны быть числом") from None
    if not math.isfinite(cal) or cal < 0:
        raise ValueError("Калории не могут быть отрицательными")
    grams_text = str(grams_text or "").strip().replace(",", ".")
    try:
        grams = float(grams_text) if grams_text else 100.0
    except ValueError:
        raise ValueError("Граммы должны быть числом") from None
    if not math.isfinite(grams) or grams <= 0:
        raise ValueError("Граммы должны быть больше нуля")
    return name, cal, grams

def _log_error(context, ex):
    """Пишет ошибку в stdout и, если можно, в instance/crash.log.

    На Android каталог instance/ недоступен — раньше запись падала и причина
    терялась целиком, поэтому сначала всегда печатаем в stdout.
    """
    import os, sys, traceback
    text = f"[{context}] {ex}\n{traceback.format_exc()}"
    try:
        print(text, file=sys.stderr, flush=True)
    except Exception:
        pass
    try:
        path = os.path.join(os.path.dirname(__file__), '..', 'instance', 'crash.log')
        with open(path, 'a', encoding='utf-8') as f:
            f.write(text + "\n")
    except OSError:
        pass  # на Android писать некуда — уже вывели в stdout

def diary_screen(page: ft.Page):
    user = page.session.store.get("user")
    if not user:
        from screens.login import login_screen
        login_screen(page)
        return

    page.clean()
    page.window.width = 480
    page.window.height = 800
    apply_theme(page, get_theme(user['id']))
    selected_date = str(date.today())
    total = ft.Text("0 ккал", size=22, weight=ft.FontWeight.BOLD)
    date_text = ft.Text(_format_date(selected_date), size=14, weight=ft.FontWeight.BOLD)
    stats_text = ft.Text("", size=11, color=GREY)
    food_list = ft.Column(spacing=6)
    note_input = ft.TextField(label="Новая заметка на день", expand=True, multiline=True)
    notes_list = ft.Column(spacing=6)
    notes_mode = ["day"]
    notes_switch = ft.SegmentedButton(
        segments=[
            ft.Segment(value="permanent", label=ft.Text("Постоянные")),
            ft.Segment(value="day", label=ft.Text("На день")),
        ],
        selected=["day"],
        allow_empty_selection=False,
        on_change=lambda e: on_notes_mode_change(e),
    )
    reminders_list = ft.Column(spacing=6)

    # скрытая кнопка-«приёмник» фокуса: перевод фокуса на неё снимает
    # клавиатуру (поле теряет фокус), а сама кнопка невидима (1×1, opacity=0)
    focus_sink = ft.IconButton(ft.Icons.CLOSE, opacity=0, width=1, height=1, padding=0,
                               on_click=lambda e: None)

    def dismiss_keyboard():
        page.run_task(focus_sink.focus)

    def confirm_delete(message, action):
        """Спрашивает перед удалением: случайное касание не должно терять данные."""
        def do_delete(e):
            page.pop_dialog()
            action()
        page.show_dialog(ft.AlertDialog(
            modal=True,
            title=ft.Text("Удалить?"),
            content=ft.Text(message),
            actions=[
                ft.TextButton("Отмена", on_click=lambda e: page.pop_dialog()),
                ft.TextButton("Удалить", on_click=do_delete),
            ],
        ))

    # ---------- Цель калорий ----------
    goal_text = ft.Text("", size=14, weight=ft.FontWeight.BOLD)
    goal_left = ft.Text("", size=13)
    goal_bar = ft.ProgressBar(value=0, bar_height=10, border_radius=5)

    def refresh_goal():
        goal, eaten, left = get_goal_progress(user['id'], selected_date)
        goal_text.value = f"🎯 Цель: {goal:.0f} ккал"
        # прогресс: не выше 1.0, но при переборе показываем полный + красный
        ratio = min(eaten / goal, 1.0) if goal else 0
        goal_bar.value = ratio
        if left >= 0:
            goal_left.value = f"Осталось {left:.0f} ккал"
            goal_left.color = ok_color(page)
            goal_bar.color = ft.Colors.GREEN
        else:
            goal_left.value = f"Перебор на {-left:.0f} ккал! 🚨"
            goal_left.color = warn_color(page)
            goal_bar.color = ft.Colors.RED
        page.update()

    def edit_goal(e):
        error = ft.Text("", size=11, color=ft.Colors.RED)
        field = ft.TextField(label="Цель, ккал в день",
                             value=str(int(get_calorie_goal(user['id']))),
                             keyboard_type=ft.KeyboardType.NUMBER, autofocus=True)

        def save(e):
            try:
                goal = _parse_goal(field.value)
            except ValueError as ex:
                error.value = str(ex)
                page.update()
                return
            try:
                set_calorie_goal(user['id'], goal)
            except Exception as ex:
                _log_error("goal", ex)
                error.value = "Не удалось сохранить цель"
                page.update()
                return
            page.pop_dialog()
            refresh_goal()

        dialog = ft.AlertDialog(
            title=ft.Text("Дневная цель калорий"),
            content=ft.Column([field, error], spacing=4, tight=True),
            actions=[
                ft.TextButton("Отмена", on_click=lambda e: page.pop_dialog()),
                ft.ElevatedButton("Сохранить", on_click=save),
            ]
        )
        page.show_dialog(dialog)

    # ---------- Календарь с подсветкой ----------
    def build_calendar_dialog():
        """Месячный календарь: зелёный = в пределах цели, красный = перебор."""
        cal_month = datetime.strptime(selected_date, "%Y-%m-%d").replace(day=1)
        totals = get_daily_totals(user['id'])
        goal = get_calorie_goal(user['id'])

        def on_pick(d):
            nonlocal selected_date
            selected_date = d.strftime("%Y-%m-%d")
            refresh()
            refresh_notes()
            page.pop_dialog()

        def render():
            header = ft.Row([
                ft.IconButton(ft.Icons.CHEVRON_LEFT, on_click=lambda e: change_month(-1)),
                ft.Text(f"{MONTHS_RU[cal_month.month - 1]} {cal_month.year}", size=16,
                        weight=ft.FontWeight.BOLD, expand=True, text_align=ft.TextAlign.CENTER),
                ft.IconButton(ft.Icons.CHEVRON_RIGHT, on_click=lambda e: change_month(1)),
            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN)

            weekdays = ft.Row([ft.Text(w, size=12, color=GREY, expand=True, text_align=ft.TextAlign.CENTER)
                               for w in ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]])

            first = cal_month.weekday()  # 0 = понедельник
            days_in_month = monthrange(cal_month.year, cal_month.month)[1]
            today = date.today()

            cells = []
            # пустые ячейки до первого дня
            cells += [ft.Container(width=34, height=34) for _ in range(first)]
            for day in range(1, days_in_month + 1):
                d = date(cal_month.year, cal_month.month, day)
                day_iso = d.strftime("%Y-%m-%d")
                is_marked = day_iso in totals
                is_over = totals.get(day_iso, 0) > goal
                is_today = d == today
                is_selected = day_iso == selected_date
                if is_marked:
                    bg = ft.Colors.RED_300 if is_over else GREEN
                elif is_today:
                    bg = ft.Colors.with_opacity(0.15, ft.Colors.PRIMARY)
                else:
                    bg = None
                cells.append(
                    ft.Container(
                        width=34, height=34, bgcolor=bg, border_radius=17,
                        border=ft.Border.all(2, ft.Colors.PRIMARY) if is_selected else None,
                        alignment=ft.Alignment(0, 0),
                        content=ft.Text(str(day), size=11,
                                        color=ft.Colors.BLACK if is_marked else None,
                                        weight=ft.FontWeight.BOLD if is_today else ft.FontWeight.NORMAL),
                        on_click=lambda e, dd=d: on_pick(dd),
                    )
                )

            weeks = [cells[i:i+7] for i in range(0, len(cells), 7)]
            body = ft.Column([ft.Row(week, spacing=2) for week in weeks], spacing=3)
            legend = ft.Row([
                ft.Container(width=10, height=10, bgcolor=GREEN, border_radius=5),
                ft.Text("в норме", size=11, color=GREY),
                ft.Container(width=10, height=10, bgcolor=ft.Colors.RED_300, border_radius=5),
                ft.Text("перебор", size=11, color=GREY),
            ], spacing=4, alignment=ft.MainAxisAlignment.CENTER)

            return ft.Column([header, ft.Divider(height=10), weekdays, body, legend])

        def change_month(delta):
            nonlocal cal_month
            cal_month = _shift_month(cal_month, delta)
            dialog.content = render()
            page.update()

        dialog = ft.AlertDialog(title=ft.Text("Календарь"), content=render(),
                                actions=[
                                    ft.TextButton("Сегодня",
                                                  on_click=lambda e: on_pick(date.today())),
                                    ft.TextButton("Закрыть", on_click=lambda e: page.pop_dialog()),
                                ])
        return dialog

    def open_calendar(e):
        page.show_dialog(build_calendar_dialog())

    # ---------- Темы ----------
    def open_themes(e):
        current = get_theme(user['id'])
        chips = ft.Row(wrap=True, spacing=4, run_spacing=4)

        def choose(name):
            try:
                set_theme(user['id'], name)
                page.pop_dialog()
                apply_theme(page, name)
            except Exception as ex:
                # не даём приложению упасть на смене темы
                _log_error("theme", ex)

        for name, (label, _, _) in THEMES.items():
            chips.controls.append(
                ft.Chip(label=ft.Text(label), selected=(name == current),
                        on_click=lambda e, n=name: choose(n))
            )

        dialog = ft.AlertDialog(
            title=ft.Text("Тема оформления"),
            content=chips,
            actions=[ft.TextButton("Закрыть", on_click=lambda e: page.pop_dialog())],
        )
        page.show_dialog(dialog)

    # ---------- Будильники ----------
    def open_alarms(e):
        """Список будильников: тумблер, расписание, кнопка добавить."""
        from database import get_alarms, set_alarm_enabled, delete_alarm
        from services.alarm_service import format_schedule, SOUNDS

        container = ft.Column(spacing=6, scroll=ft.ScrollMode.AUTO)

        def render():
            container.controls.clear()
            alarms = get_alarms(user['id'])
            if not alarms:
                container.controls.append(ft.Text("Нет будильников", color=GREY))
            for a in alarms:
                def remove(ev, aid=a['id']):
                    delete_alarm(aid)
                    render()
                    refresh_notifications()

                row_info = [ft.Text(format_schedule(a), size=14)]
                if a.get('last_fired'):
                    row_info.append(ft.Text(f"Последний звонок: {a['last_fired'][11:16]}",
                                            size=11, color=GREY))
                container.controls.append(
                    ft.Row([
                        ft.Switch(value=bool(a['enabled']),
                                  on_change=lambda ev, aid=a['id'], cur=a['enabled']:
                                      _toggle_alarm(aid, cur)),
                        ft.Column([
                            *row_info,
                            ft.Text(f"Звук: {SOUNDS[a['sound_id']]}", size=12, color=GREY),
                        ], expand=True, spacing=0),
                        ft.IconButton(ft.Icons.DELETE_OUTLINE, icon_size=18,
                                      tooltip="Удалить", on_click=remove),
                    ], vertical_alignment=ft.CrossAxisAlignment.CENTER)
                )
            page.update()

        def _saved():
            """После правки будильника список и сервис надо обновить."""
            render()
            refresh_notifications()

        def _toggle_alarm(aid, was_enabled):
            set_alarm_enabled(aid, 0 if was_enabled else 1)
            refresh_notifications()

        def add(e):
            page.pop_dialog()
            from screens.alarm_editor import alarm_editor_dialog
            alarm_editor_dialog(page, user['id'], None, on_saved=_saved)

        def ask_permissions(e):
            svc = notifications_ref[0]
            if svc is not None:
                page.run_task(svc.request_background_permissions)

        dialog = ft.AlertDialog(
            title=ft.Text("Будильник"),
            content=container,
            actions=[
                ft.TextButton("Разрешения", tooltip="Уведомления и полноэкранный звонок",
                              on_click=ask_permissions),
                ft.TextButton("Закрыть", on_click=lambda e: page.pop_dialog()),
                ft.ElevatedButton("＋ Добавить", on_click=add),
            ],
        )
        page.show_dialog(dialog)
        render()
        alarms_refresh[0] = render

    # ---------- Обновления ----------
    def check_updates(e):
        from services.updater import check_for_update

        def do_check():
            info = check_for_update()
            # результат в поток Flet
            page.run_thread(lambda: show_result(info))

        def show_result(info):
            if info.get("error"):
                content = ft.Text(f"Не удалось проверить: {info['error']}")
                actions = [ft.TextButton("ОК", on_click=lambda e: page.pop_dialog())]
            elif info.get("has_update"):
                content = ft.Column([
                    ft.Text(f"Доступна новая версия {info['latest']}!"),
                    ft.Text("Скачаем APK внутри приложения и покажем, куда сохранили.",
                            size=12),
                    ft.Text("Если установка не запустится — скачайте через браузер.",
                            size=11, color=GREY),
                    ft.Text("Ссылка для скачивания:", size=11, color=GREY),
                    ft.Text(info.get("download_url") or "", size=11, selectable=True),
                ])
                actions = [
                    ft.TextButton("Позже", on_click=lambda e: page.pop_dialog()),
                    ft.TextButton("Через браузер",
                                  on_click=lambda e: open_in_browser(info)),
                    ft.ElevatedButton("Скачать", on_click=lambda e: download_in_app(info)),
                ]
            else:
                from services.version import VERSION
                content = ft.Text(f"У вас последняя версия ({VERSION}).")
                actions = [ft.TextButton("ОК", on_click=lambda e: page.pop_dialog())]

            dialog = ft.AlertDialog(title=ft.Text("Обновление"), content=content,
                                    actions=actions)
            page.show_dialog(dialog)

        def open_downloaded(path):
            """Открывает скачанный APK. На Android нужен content:// через FileProvider
            (file:// запрещён с API 24). launch_url не ставит MIME/разрешение URI,
            поэтому открытие APK может не сработать — путь всегда виден в диалоге."""
            import os
            from pathlib import Path

            if page.platform != ft.PagePlatform.ANDROID:
                page.run_task(ft.UrlLauncher().launch_url, Path(path).as_uri())
                return
            # applicationId совпадает с AndroidManifest
            from services.version import ANDROID_APP_ID as pkg
            ext_root = "/storage/emulated/0"
            data_root = f"/data/data/{pkg}"
            if path.startswith(ext_root + "/"):
                prefix, root = "external_files", ext_root
            elif path.startswith(data_root + "/cache/"):
                prefix, root = "cache", data_root + "/cache"
            elif path.startswith(data_root + "/files/"):
                prefix, root = "files", data_root + "/files"
            else:
                page.show_dialog(ft.SnackBar(ft.Text("Файл сохранён:\n" + path)))
                return
            rel = path[len(root) + 1:].replace(os.sep, "/")
            page.run_task(ft.UrlLauncher().launch_url,
                          f"content://{pkg}.provider/{prefix}/{rel}")

        def open_in_browser(info):
            page.pop_dialog()
            url = info.get("download_url")
            if url:
                page.run_task(ft.UrlLauncher().launch_url, url)

        def download_in_app(info):
            page.pop_dialog()
            # launch_url — это async def; вызываем через run_task (иначе корутина теряется)
            page.run_task(run_download, info)

        async def run_download(info):
            import os
            from services.updater import download_apk

            url = info.get("download_url")
            if not url:
                from services.version import GITHUB_REPO
                await ft.UrlLauncher().launch_url(
                    f"https://github.com/{GITHUB_REPO}/releases")
                return

            # папка для сохранения: пробуем по очереди, последний вариант — домашняя
            paths = ft.StoragePaths()
            save_dir = None
            for getter in (paths.get_downloads_directory,
                           paths.get_application_documents_directory,
                           paths.get_external_storage_directory):
                try:
                    save_dir = await getter()
                except Exception:
                    save_dir = None
                if save_dir:
                    break
            if not save_dir:
                save_dir = os.path.expanduser("~")
            try:
                os.makedirs(save_dir, exist_ok=True)
            except Exception:
                pass

            dest = os.path.join(save_dir, f"calorie-counter-{info['latest'].lstrip('v')}.apk")

            bar = ft.ProgressBar(value=0)
            status = ft.Text("Подготовка…", size=12)
            path_text = ft.Text("Сохраняем в: " + dest, size=11, selectable=True, color=GREY)
            hint = ft.Text("", size=11)
            open_btn = ft.TextButton(
                "Открыть файл", icon=ft.Icons.OPEN_IN_NEW,
                disabled=True,
                on_click=lambda e: open_downloaded(dest),
            )

            dialog = ft.AlertDialog(
                title=ft.Text("Скачивание обновления"),
                content=ft.Column([bar, status, path_text, hint, open_btn],
                                  spacing=6, tight=True),
                actions=[ft.TextButton("Закрыть", on_click=lambda e: page.pop_dialog())],
            )
            page.show_dialog(dialog)

            # троттлинг обновлений шкалы: не чаще раза в 300 мс
            last_tick = [0.0]

            def on_progress(done, total):
                now = time.time()
                if now - last_tick[0] < 0.3 and done < total:
                    return
                last_tick[0] = now
                bar.value = (done / total) if total else None
                status.value = (f"{done / 1048576:.1f} МБ из {total / 1048576:.1f} МБ"
                                if total else f"{done / 1048576:.1f} МБ")
                page.update()

            def worker():
                try:
                    download_apk(url, dest, on_progress)
                    bar.value = 1
                    status.value = "Готово"
                    open_btn.disabled = False
                    # Флет/Android не может сам показать инсталлятор с нужным MIME —
                    # подсказываем, что делать дальше.
                    hint.value = ("Если установка не открылась сама — нажмите «Открыть файл»\n"
                                  "и следуйте подсказкам системы.")
                    page.update()
                except Exception as ex:
                    status.value = f"Ошибка: {ex}"
                    page.update()

            page.run_thread(worker)

        page.run_thread(do_check)

    # ---------- Продукты ----------
    def refresh():
        entries = get_daily_food(user['id'], selected_date)
        food_list.controls.clear()
        for en in entries:
            def confirm_food(e, eid=en['id'], n=en['product_name']):
                confirm_delete(f"Удалить «{n}»?", lambda: delete_food(eid))

            food_list.controls.append(
                # карточка: название сверху, граммы и калории ниже,
                # калории порции — справа крупно
                row_card(ft.Row([
                    ft.Column([
                        ft.Text(en["product_name"], size=14),
                        ft.Text(f"{en['grams']:.0f} г · {en['calories']:.0f} ккал/100г",
                                size=11, color=ft.Colors.ON_SURFACE_VARIANT),
                    ], expand=True, spacing=1),
                    ft.Text(f"{en['calories'] * en['grams'] / 100:.0f}",
                            size=15, weight=ft.FontWeight.W_600,
                            color=ft.Colors.PRIMARY),
                    ft.IconButton(ft.Icons.EDIT_OUTLINED, icon_size=14, width=26, height=26, padding=0,
                                  tooltip="Изменить",
                                  on_click=lambda _, eid=en['id'], n=en['product_name'],
                                  c=en['calories'], g=en['grams'], d=en['date']:
                                      edit_food_dialog(eid, n, c, g, d)),
                    ft.IconButton(ft.Icons.DELETE_OUTLINE, icon_size=14, width=26, height=26, padding=0,
                                  tooltip="Удалить",
                                  on_click=confirm_food),
                ], spacing=2, vertical_alignment=ft.CrossAxisAlignment.CENTER))
            )
        cal = get_daily_calories(user['id'], selected_date)
        total.value = f"{cal:.0f} ккал"
        date_text.value = _format_date(selected_date)
        avg, logged = get_period_stats(user['id'], selected_date, 7)
        if logged:
            stats_text.value = f"Ср. за 7 дней: {avg:.0f} ккал · дней с записями: {logged}"
        else:
            stats_text.value = "За последние 7 дней записей нет"
        refresh_goal()
        page.update()

    def delete_food(eid):
        delete_food_entry(eid)
        refresh()

    def repeat_yesterday(e):
        """Копирует продукты за предыдущий день в выбранный."""
        yesterday = (date.fromisoformat(selected_date) - timedelta(days=1)).isoformat()
        entries = get_daily_food(user['id'], yesterday)
        if not entries:
            page.show_dialog(ft.SnackBar(ft.Text("За вчера нет записей")))
            return
        for en in entries:
            add_food_entry(user['id'], en['product_name'], en['calories'],
                           en['grams'], selected_date)
        refresh()
        page.show_dialog(ft.SnackBar(ft.Text(f"Добавлено за вчера: {len(entries)}")))

    def go_today(e=None):
        nonlocal selected_date
        selected_date = date.today().isoformat()
        refresh()
        refresh_notes()

    def food_dialog(entry_id=None, name_val="", cal_val="", grams_val="100", date_val=None):
        name = ft.TextField(label="Название", value=name_val, autofocus=entry_id is None)
        cal_field = ft.TextField(label="Калорий на 100г", value=str(cal_val) if cal_val != "" else "",
                                 keyboard_type=ft.KeyboardType.NUMBER)
        grams_field = ft.TextField(label="Грамм", value=str(grams_val) if grams_val != "" else "100",
                                   keyboard_type=ft.KeyboardType.NUMBER)
        date_field = None
        if entry_id is not None:
            date_field = ft.TextField(label="Дата (ГГГГ-ММ-ДД)", value=date_val or selected_date,
                                      keyboard_type=ft.KeyboardType.DATETIME)
        status = ft.Text("", size=11, color=GREEN)
        suggestions = ft.Row(wrap=True, spacing=4, run_spacing=4, visible=False)

        def fmt(value):
            return f"{value:g}".replace(".", ",")

        def pick_suggestion(n, c):
            name.value = n
            cal_field.value = fmt(c)
            suggestions.visible = False
            status.value = f"Найдено: {c:g} ккал/100г"
            status.color = GREEN
            page.update()

        def pick_recent(product):
            name.value = product["product_name"]
            cal_field.value = fmt(product["calories"])
            grams_field.value = fmt(product["grams"])
            suggestions.visible = False
            status.value = "Из недавних"
            status.color = GREEN
            page.update()

        def show_suggestions(e):
            """Подсказки из базы при вводе названия."""
            suggestions.controls.clear()
            query = (name.value or "").strip()
            if query:
                for n, c in search_food(query):
                    suggestions.controls.append(ft.Chip(
                        label=ft.Text(f"{n} · {c:g}"),
                        on_click=lambda ev, n=n, c=c: pick_suggestion(n, c)))
            else:
                for product in get_recent_products(user['id']):
                    suggestions.controls.append(ft.Chip(
                        label=ft.Text(f"{product['product_name']} · {product['calories']:g}"),
                        on_click=lambda ev, p=product: pick_recent(p)))
            suggestions.visible = bool(suggestions.controls)
            page.update()

        name.on_change = show_suggestions
        name.on_focus = show_suggestions

        # подсветка при записи
        def set_recording(active):
            name.fill_color = ft.Colors.GREEN_50 if active else None
            name.label = "🎙 Говорите..." if active else "Название"

        def do_search(e):
            """Ищет калории по названию в базе"""
            cal = guess_calories(name.value or "")
            if cal is not None:
                cal_field.value = fmt(cal)
                status.value = f"Найдено: {cal:.0f} ккал/100г"
                status.color = GREEN
            else:
                status.value = "Не нашёл в базе, впишите вручную"
                status.color = ft.Colors.ORANGE
            page.update()

        def voice(e):
            def on_result(text):
                set_recording(False)
                if not text:
                    status.value = "Не расслышал, попробуйте ещё раз"
                    status.color = ft.Colors.ORANGE
                    page.update()
                    return
                n, c, g = parse_food_text(text)
                if n:
                    name.value = n
                if c is not None:
                    cal_field.value = fmt(c)
                if g is not None:
                    grams_field.value = fmt(g)
                # если калорий не назвали голосом — попробуем угадать по названию
                if n and c is None:
                    cal = guess_calories(n)
                    if cal is not None:
                        cal_field.value = fmt(cal)
                        status.value = f"Калории из базы: {cal:.0f}/100г"
                        status.color = GREEN
                # обновляем подсказки под введённое название
                show_suggestions(None)
                page.update()

            set_recording(True)
            status.value = ""
            page.update()
            # слушаем микрофон
            recognize_async(page.run_thread, on_result)

        mic_btn = ft.IconButton(ft.Icons.MIC, tooltip="Надиктовать продукт", on_click=voice)
        find_btn = ft.TextButton("Найти калории", on_click=do_search,
                                 style=ft.ButtonStyle(visual_density=ft.VisualDensity.COMPACT))
        def save(e):
            nonlocal selected_date
            date_value = selected_date
            if entry_id is not None:
                date_value = (date_field.value or "").strip()
                try:
                    date_value = date.fromisoformat(date_value).isoformat()
                except ValueError:
                    status.value = "Дата в формате ГГГГ-ММ-ДД"
                    status.color = ft.Colors.RED
                    page.update()
                    return
            try:
                clean_name, cal, gr = _parse_food_input(
                    name.value, cal_field.value, grams_field.value)
            except ValueError as ex:
                status.value = str(ex)
                status.color = ft.Colors.RED
                page.update()
                return
            old_date = selected_date
            try:
                if entry_id is None:
                    add_food_entry(user['id'], clean_name, cal, gr, date_value)
                else:
                    update_food_entry(entry_id, clean_name, cal, gr, date_value)
            except Exception as ex:
                _log_error("food_save", ex)
                status.value = "Не удалось сохранить"
                status.color = ft.Colors.RED
                page.update()
                return
            page.pop_dialog()
            if date_value != old_date:
                selected_date = date_value
                refresh()
                refresh_notes()
            else:
                refresh()

        content = [
            name,
            suggestions,
            ft.Row([find_btn, mic_btn], spacing=2),
            ft.Row([
                ft.Container(cal_field, expand=True),
                ft.Container(grams_field, expand=True),
            ], spacing=4),
        ]
        if date_field is not None:
            content.append(date_field)
        content.append(status)
        dialog = ft.AlertDialog(
            title=ft.Text("Изменить продукт" if entry_id is not None else "Продукт"),
            content=ft.Column(content, spacing=6, tight=True),
            actions=[
                ft.TextButton("Отмена", on_click=lambda e: page.pop_dialog()),
                ft.ElevatedButton("Сохранить", on_click=save),
            ]
        )
        page.show_dialog(dialog)

    def add_food(e):
        food_dialog()

    def edit_food_dialog(eid, n, c, g, d):
        food_dialog(entry_id=eid, name_val=n, cal_val=c, grams_val=g, date_val=d)

    # ---------- Заметки ----------
    note_font = [get_note_font_size(user['id'])]   # текущий размер шрифта

    def _note_input_label():
        return "Новая постоянная заметка" if notes_mode[0] == "permanent" \
            else "Новая заметка на день"

    def _set_notes_mode(mode):
        notes_mode[0] = mode
        notes_switch.selected = [mode]
        note_input.label = _note_input_label()
        refresh_notes()

    def on_notes_mode_change(e):
        selected = getattr(e.control, "selected", None) or ["day"]
        _set_notes_mode(selected[0])

    def move_note(nid, to_kind):
        """Переносит заметку между постоянными и заметками на день."""
        if to_kind == "day":
            set_note_kind(nid, "day", selected_date)
            msg = f"Заметка перенесена на {selected_date}"
        else:
            set_note_kind(nid, "permanent")
            msg = "Заметка стала постоянной"
        _set_notes_mode(to_kind)
        page.show_dialog(ft.SnackBar(ft.Text(msg)))

    def refresh_notes():
        mode = notes_mode[0]
        notes = get_notes(user['id'],
                          entry_date=selected_date if mode == "day" else None,
                          kind=mode)
        notes_list.controls.clear()
        if not notes:
            notes_list.controls.append(empty(
                "Постоянных заметок пока нет" if mode == "permanent"
                else "На выбранный день заметок нет"))
        size = note_font[0]
        target = "day" if mode == "permanent" else "permanent"
        move_tip = "Перенести на выбранный день" if target == "day" \
            else "Сделать постоянной"
        for n in notes:
            # текст переносится целиком: раньше обрезался на 45 символах
            # и прочитать заметку можно было только открыв её на изменение
            notes_list.controls.append(
                row_card(ft.Row([
                    ft.Column([
                        ft.Text(n["text"], size=size, no_wrap=False, selectable=True),
                        ft.Text("постоянная" if mode == "permanent" else n["date"],
                                size=10,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                    ], expand=True, spacing=2),
                    ft.Row([
                        ft.IconButton(ft.Icons.EDIT_OUTLINED, icon_size=14, width=26, height=26, padding=0,
                                      tooltip="Изменить",
                                      on_click=lambda _, nid=n['id'], txt=n['text']: edit_note(nid, txt)),
                        ft.IconButton(ft.Icons.PUSH_PIN, icon_size=14, width=26, height=26, padding=0,
                                      tooltip=move_tip,
                                      on_click=lambda _, nid=n['id'], to=target:
                                          move_note(nid, to)),
                        ft.IconButton(ft.Icons.DELETE_OUTLINE, icon_size=14, width=26, height=26, padding=0,
                                      tooltip="Удалить",
                                      on_click=lambda _, nid=n['id']:
                                          confirm_delete("Удалить заметку?",
                                                         lambda: delete_and_refresh(nid))),
                    ], spacing=0),
                ], spacing=2, vertical_alignment=ft.CrossAxisAlignment.START))
            )
        page.update()

    def set_font(size):
        """Меняет размер шрифта заметок и запоминает выбор."""
        note_font[0] = size
        try:
            set_note_font_size(user['id'], size)
        except Exception as ex:
            _log_error("note_font", ex)
        refresh_notes()

    def choose_font(e):
        chips = ft.Row(wrap=True, spacing=4, run_spacing=4)
        for size in NOTE_FONT_SIZES:
            chips.controls.append(
                ft.Chip(label=ft.Text(f"{size}"),
                        selected=(size == note_font[0]),
                        on_click=lambda ev, s=size: (set_font(s), page.pop_dialog()))
            )
        page.show_dialog(ft.AlertDialog(
            title=ft.Text("Размер шрифта заметок"),
            content=chips,
            actions=[ft.TextButton("Закрыть", on_click=lambda e: page.pop_dialog())],
        ))

    def edit_note(nid, old_text):
        field = ft.TextField(label="Заметка", value=old_text, multiline=True, autofocus=True)

        def save(dlg):
            text = (field.value or "").strip()
            if not text:
                return
            update_note(nid, text)
            page.pop_dialog()
            refresh_notes()

        dialog = ft.AlertDialog(
            title=ft.Text("Редактировать заметку"),
            content=field,
            actions=[
                ft.TextButton("Отмена", on_click=lambda e: page.pop_dialog()),
                ft.ElevatedButton("Сохранить", on_click=lambda e: save(dialog)),
            ]
        )
        page.show_dialog(dialog)

    def delete_and_refresh(nid):
        delete_note(nid)
        refresh_notes()

    # ---------- Напоминания о памятных днях ----------
    # ссылка на сервис уведомлений: заполняется при старте, нужна для перепланирования
    notifications_ref = [None]

    # размер шрифта напоминаний — свой, независимый от заметок
    reminder_font = [get_reminder_font_size(user['id'])]

    def choose_reminder_font(e):
        """Выбор размера шрифта напоминаний (10 / 12 / 14)."""
        chips = ft.Row(wrap=True, spacing=4, run_spacing=4)
        for size in NOTE_FONT_SIZES:
            chips.controls.append(
                ft.Chip(label=ft.Text(f"{size}"),
                        selected=(size == reminder_font[0]),
                        on_click=lambda ev, s=size: (_set_reminder_font(s),
                                                     page.pop_dialog()))
            )
        page.show_dialog(ft.AlertDialog(
            title=ft.Text("Размер шрифта напоминаний"),
            content=chips,
            actions=[ft.TextButton("Закрыть", on_click=lambda ev: page.pop_dialog())],
        ))

    def _set_reminder_font(size):
        reminder_font[0] = size
        try:
            set_reminder_font_size(user['id'], size)
        except Exception as ex:
            _log_error("reminder_font", ex)
        refresh_reminders()

    def refresh_notifications():
        """Пересоздаёт уведомления и сервис будильника после правок."""
        svc = notifications_ref[0]
        if svc is not None:
            try:
                svc.refresh()
            except Exception as ex:
                _log_error("notifications", ex)

    def refresh_reminders():
        from database import get_reminders, delete_reminder
        from services.reminder_service import days_until, next_occurrence
        reminders_list.controls.clear()
        items = get_reminders(user['id'])
        if not items:
            reminders_list.controls.append(empty("Нет напоминаний"))
        today = date.today()
        for r in sorted(items, key=lambda x: days_until(x["remind_date"],
                                                        bool(x["annual"]), today)):
            days = days_until(r["remind_date"], bool(r["annual"]), today)
            if days == 0:
                when = "сегодня"
            elif days == 1:
                when = "завтра"
            else:
                when = f"через {days} дн."
            try:
                shown_date = next_occurrence(r["remind_date"], bool(r["annual"]), today)
                date_txt = shown_date.strftime("%d.%m.%Y")
            except Exception:
                date_txt = r["remind_date"]
            repeat = " · каждый год" if r["annual"] else ""

            def remove(ev, rid=r['id']):
                def do_delete():
                    delete_reminder(rid)
                    refresh_reminders()
                    refresh_notifications()
                confirm_delete("Удалить напоминание?", do_delete)

            # близкие даты показываем бейджем на залитом фоне: цветной ТЕКСТ
            # на светлой теме давал контраст 1.7:1 и почти не читался,
            # а белый на тёмно-зелёном/оранжевом читается всегда
            when_row = [ft.Text(f"{date_txt}{repeat}", size=11,
                                color=ft.Colors.ON_SURFACE_VARIANT)]
            if days <= 1:
                when_row.append(badge(page, when,
                                      kind="today" if days == 0 else "tomorrow"))
            reminders_list.controls.append(
                row_card(ft.Row([
                    ft.Column([
                        # цвет задаём явно: по умолчанию текст сливался с фоном
                        ft.Text(r["text"], size=reminder_font[0], no_wrap=False,
                                color=ft.Colors.ON_SURFACE),
                        ft.Row(when_row, spacing=6,
                               vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    ], expand=True, spacing=1),
                    ft.Column([
                        ft.IconButton(ft.Icons.EDIT_OUTLINED, icon_size=14, width=26,
                                      height=26, padding=0, tooltip="Изменить",
                                      on_click=lambda _, rid=r['id']: reminder_dialog(rid)),
                        ft.IconButton(ft.Icons.DELETE_OUTLINE, icon_size=14, width=26,
                                      height=26, padding=0, tooltip="Удалить",
                                      on_click=remove),
                    ], spacing=0),
                ], spacing=2, vertical_alignment=ft.CrossAxisAlignment.START))
            )
        page.update()

    def reminder_dialog(reminder_id=None):
        """Добавление (id=None) или правка напоминания."""
        from database import get_reminder, add_reminder, update_reminder, delete_reminder
        from services.reminder_service import validate_reminder, shift_date

        existing = get_reminder(reminder_id) if reminder_id else None
        start_date = existing["remind_date"] if existing else date.today().isoformat()
        start_text = existing["text"] if existing else ""
        start_annual = bool(existing["annual"]) if existing else True

        def shift(days=0, months=0, years=0):
            """Сдвигает дату в поле на заданный срок.

            Свои кнопки вместо ft.DatePicker: тот открывается во вложенном
            навигаторе (useRootNavigator: false) и на телефоне уходит под
            AlertDialog, поэтому не виден.
            """
            try:
                cur = datetime.strptime(date_field.value, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                cur = date.today()
            date_field.value = shift_date(cur, days, months, years).isoformat()
            page.update()

        def set_today(e):
            """Возвращает сегодняшнюю дату: shift(0) её не вернёт, если поле
            уже ушло в другой месяц."""
            date_field.value = date.today().isoformat()
            page.update()

        # Поле — во всю ширину диалога, как поле описания: в Row с отдельной
        # иконкой оно не помещалось и вылезало за границы экрана на телефоне.
        date_field = ft.TextField(
            label="Дата (ГГГГ-ММ-ДД)", value=start_date,
            keyboard_type=ft.KeyboardType.DATETIME)
        # Быстрые кнопки вместо календаря: обычные кнопки в этом же диалоге
        # нажатие получают (проверено), а ft.DatePicker — нет.
        quick = ft.Row(wrap=True, spacing=4, run_spacing=4, controls=[
            ft.OutlinedButton("Сегодня", on_click=set_today),
            ft.OutlinedButton("+1 день", on_click=lambda e: shift(days=1)),
            ft.OutlinedButton("+1 нед.", on_click=lambda e: shift(days=7)),
            ft.OutlinedButton("+1 мес.", on_click=lambda e: shift(months=1)),
            ft.OutlinedButton("+1 год", on_click=lambda e: shift(years=1)),
        ])
        # autofocus не ставим: клавиатура сразу перекрывала диалог
        text_field = ft.TextField(label="Описание", value=start_text)
        annual_sw = ft.Switch(label="Каждый год", value=start_annual)
        error = ft.Text("", size=11, color=ft.Colors.RED)

        def save(e):
            try:
                validate_reminder(date_field.value, text_field.value)
            except ValueError as ex:
                error.value = str(ex)
                page.update()
                return
            page.pop_dialog()
            if reminder_id:
                update_reminder(reminder_id, date_field.value, text_field.value.strip(),
                                int(annual_sw.value))
            else:
                add_reminder(user['id'], date_field.value, text_field.value.strip(),
                             int(annual_sw.value))
            refresh_reminders()
            refresh_notifications()

        def remove(e):
            page.pop_dialog()
            if reminder_id:
                delete_reminder(reminder_id)
            refresh_reminders()

        actions = [ft.TextButton("Отмена", on_click=lambda e: page.pop_dialog())]
        if reminder_id:
            actions.append(ft.TextButton("Удалить", on_click=remove))
        actions.append(ft.ElevatedButton("Сохранить", on_click=save))

        page.show_dialog(ft.AlertDialog(
            title=ft.Text("Напоминание" if not reminder_id else "Изменить напоминание"),
            content=ft.Column([
                date_field,
                quick,
                text_field,
                annual_sw,
                ft.Text("Окно появится за день до даты и в саму дату.", size=10,
                        color=GREY),
                error,
            ], spacing=6, tight=True),
            actions=actions,
        ))

    def save_note(e):
        mode = notes_mode[0]
        text = (note_input.value or "").strip()
        if not text:
            return
        entry_date = selected_date if mode == "day" else date.today().isoformat()
        add_note(user['id'], text, entry_date, kind=mode)
        note_input.value = ""
        note_input.label = _note_input_label()
        refresh_notes()

    # ---------- Голосовой ввод заметок ----------
    def voice_input(e):
        def on_result(text):
            note_input.fill_color = None
            if text:
                note_input.label = _note_input_label()
                note_input.value = (note_input.value or "") + (" " + text if note_input.value else text)
            else:
                note_input.label = "Не расслышал, попробуйте ещё раз"
            page.update()

        note_input.fill_color = ft.Colors.GREEN_50
        note_input.label = "🎙 Слушаю, говорите..."
        page.update()
        recognize_async(page.run_thread, on_result)

    refresh()
    refresh_notes()
    refresh_goal()
    refresh_reminders()

    # ---------- Будильник: фоновый опрос расписания ----------
    app_state = ["RESUMED"]

    def _ring(alarm, point, from_notification=False):
        """Вызывается из потока планировщика — звонок показываем в UI-потоке."""
        def show():
            try:
                from screens.alarm_ring import show_ring
                svc = notifications_ref[0]
                foreground = from_notification or app_state[0] == "RESUMED"
                if foreground and svc is not None:
                    # приложение активно — забираем звонок себе,
                    # нативное уведомление гасим и перепланируем
                    svc.refresh()

                def ring_done():
                    if svc is not None:
                        svc.refresh()

                show_ring(page, alarm, point, play_audio=foreground,
                          on_done=ring_done)
                refresh_alarms_if_open()
            except Exception as ex:
                _log_error("alarm_ring", ex)
                # на Android stderr не виден, поэтому причину показываем в UI
                try:
                    page.show_dialog(ft.AlertDialog(
                        title=ft.Text("Ошибка будильника"),
                        content=ft.Text(f"{type(ex).__name__}: {ex}"),
                        actions=[ft.TextButton("ОК", on_click=lambda e: page.pop_dialog())],
                    ))
                except Exception:
                    pass
        page.run_thread(show)

    def refresh_alarms_if_open():
        """Обновляет открытый список будильников, если он показан."""
        try:
            if alarms_refresh[0]:
                alarms_refresh[0]()
        except Exception:
            pass

    alarms_refresh = [None]
    from services.alarm_runner import AlarmRunner
    _runner = AlarmRunner(user['id'], _ring)
    _runner.start()

    # ---------- Напоминания: проверка дат ----------
    def _remind(reminder, stage):
        """Вызывается из потока планировщика — окно показываем в UI-потоке."""
        def show():
            try:
                from services.reminder_service import reminder_text
                text = reminder_text(reminder, stage)
                title = "🎂 Напоминание" if stage == "day" else "🎂 Скоро"
                page.show_dialog(ft.AlertDialog(
                    modal=True,
                    title=ft.Text(title),
                    content=ft.Text(text, size=15),
                    actions=[ft.ElevatedButton("Понятно",
                                               on_click=lambda e: page.pop_dialog())],
                ))
                refresh_reminders()
            except Exception as ex:
                _log_error("reminder", ex)
        page.run_thread(show)

    from services.reminder_runner import ReminderRunner
    _reminder_runner = ReminderRunner(user['id'], _remind)
    _reminder_runner.start()

    # нативные уведомления и сервис: напоминания приходят при закрытом
    # приложении, а уведомление будильника поднимает приложение и звонит
    from services.notifications import NativeNotifications
    _notifications = NativeNotifications(page, user['id'], on_alarm_tap=_ring)
    notifications_ref[0] = _notifications

    # выход/смена пользователя: старые потоки не должны продолжать работать
    _threads_stopped = [False]

    def stop_threads():
        if _threads_stopped[0]:
            return
        _threads_stopped[0] = True
        for stopper in (_runner.stop, _reminder_runner.stop):
            try:
                stopper()
            except Exception:
                pass

    def cleanup():
        """Останавливает всё, что экран запустил сам, при уходе с него."""
        stop_threads()
        try:
            page.on_app_lifecycle_state_change = None
        except Exception:
            pass
        try:
            _notifications.stop()
        except Exception:
            pass

    def _leave(action):
        cleanup()
        action(page)

    def _start_notifications():
        """Поднимает сервис и звонит, если запуск был по уведомлению."""
        if _notifications.start():
            page.run_task(_notifications.check_launch)

    page.run_thread(_start_notifications)

    def _on_lifecycle(e):
        """Вернулись в приложение — проверяем, не нажали ли уведомление.

        Событие нажатия при холодном старте может опередить подписку, поэтому
        при возобновлении перечитываем данные запуска.
        """
        try:
            state = str(getattr(e, "state", "") or "").upper()
        except Exception:
            return
        if "RESUME" in state or "SHOW" in state:
            app_state[0] = "RESUMED"
            page.run_task(_notifications.check_launch)
            page.run_thread(lambda: (refresh(), refresh_notes()))
        elif any(word in state for word in ("PAUSE", "HIDE", "STOP", "INACTIVE", "DETACH")):
            app_state[0] = "BACKGROUND"

    page.on_app_lifecycle_state_change = _on_lifecycle

    page.add(
        ft.GestureDetector(
            expand=True,
            on_tap_down=lambda e: dismiss_keyboard(),
            content=ft.SafeArea(
                expand=True,
                content=ft.Column([
                focus_sink,
                ft.Row([
                    ft.Container(
                        content=ft.Text(f"👤 {user['username']}", size=13,
                                        color=ft.Colors.ON_SURFACE_VARIANT),
                        padding=ft.Padding.symmetric(horizontal=10, vertical=5),
                        border_radius=20,
                        bgcolor=ft.Colors.SURFACE_CONTAINER_HIGH,
                    ),
                    ft.Row([
                        ft.IconButton(ft.Icons.SYSTEM_UPDATE, icon_size=18, width=32, height=32, padding=0,
                                      tooltip="Проверить обновления",
                                      on_click=check_updates),
                        ft.TextButton("Сменить", tooltip="Сменить пользователя",
                                      on_click=lambda e: _leave(switch_user)),
                        ft.TextButton("Выйти", on_click=lambda e: _leave(logout)),
                    ], spacing=0),
                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                ft.Row([
                    date_text,
                    ft.IconButton(ft.Icons.TODAY, tooltip="Сегодня", icon_size=18,
                                  width=32, height=32, padding=0, on_click=go_today),
                    ft.IconButton(ft.Icons.CALENDAR_MONTH,
                                  tooltip="Календарь: зелёный — в норме, красный — перебор",
                                  icon_size=18, width=32, height=32, padding=0,
                                  on_click=open_calendar),
                    ft.IconButton(ft.Icons.NOTIFICATIONS_ACTIVE, tooltip="Будильник",
                                  icon_size=18, width=32, height=32, padding=0,
                                  on_click=open_alarms),
                    ft.IconButton(ft.Icons.PALETTE, tooltip="Тема оформления",
                                  icon_size=18, width=32, height=32, padding=0,
                                  on_click=open_themes),
                ]),
                # Вкладки: калькулятор калорий и заметки
                ft.Tabs(
                    length=3,
                    expand=True,
                    content=ft.Column([
                        ft.TabBar(
                            tabs=[
                                ft.Tab(label="Калькулятор", icon=ft.Icons.RESTAURANT_MENU),
                                ft.Tab(label="Заметки", icon=ft.Icons.EDIT_NOTE),
                                ft.Tab(label="Напоминания", icon=ft.Icons.CAKE),
                            ],
                            indicator_color=ft.Colors.PRIMARY,
                            label_color=ft.Colors.PRIMARY,
                            unselected_label_color=ft.Colors.ON_SURFACE_VARIANT,
                            divider_color=ft.Colors.TRANSPARENT,
                            label_padding=ft.Padding.symmetric(horizontal=6, vertical=4),
                        ),
                        ft.TabBarView(expand=True, controls=[
                            # --- вкладка 1: цель и продукты ---
                            ft.Column([
                                # bgcolor из темы, а не GREY_100: на тёмной
                                # теме серый фон сливался с белым текстом
                                card(ft.Column([
                                    ft.Row([
                                        goal_text,
                                        ft.IconButton(ft.Icons.SETTINGS, icon_size=18,
                                                      tooltip="Изменить цель",
                                                      on_click=edit_goal),
                                    ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                                    goal_bar,
                                    goal_left,
                                ], spacing=8)),
                                row_card(ft.Row([
                                    ft.Column([
                                        hint("Съедено за день"),
                                        total,
                                        stats_text,
                                    ], spacing=0, expand=True),
                                    ft.Row([
                                        ft.IconButton(ft.Icons.REPLAY,
                                                      tooltip="Повторить вчерашний день",
                                                      icon_size=20,
                                                      on_click=repeat_yesterday),
                                        ft.IconButton(ft.Icons.ADD_CIRCLE,
                                                      tooltip="Добавить продукт",
                                                      icon_size=26,
                                                      on_click=add_food),
                                    ], spacing=0),
                                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN)),
                                food_list,
                            ], spacing=6, scroll=ft.ScrollMode.ADAPTIVE, expand=True),
                            # --- вкладка 2: заметки ---
                            ft.Column([
                                ft.Row([
                                    note_input,
                                    ft.IconButton(ft.Icons.MIC, tooltip="Надиктовать",
                                                  on_click=voice_input),
                                    ft.IconButton(ft.Icons.SEND, tooltip="Сохранить",
                                                  on_click=save_note),
                                ], spacing=2),
                                section_title("📝 Заметки",
                                              ft.IconButton(ft.Icons.FORMAT_SIZE,
                                                            tooltip="Размер шрифта заметок",
                                                            icon_size=18, on_click=choose_font)),
                                notes_switch,
                                notes_list,
                            ], spacing=6, scroll=ft.ScrollMode.ADAPTIVE, expand=True),
                            # --- вкладка 3: напоминания ---
                            ft.Column([
                                section_title("🎂 Памятные дни", ft.Row([
                                    ft.IconButton(ft.Icons.FORMAT_SIZE,
                                                  tooltip="Размер шрифта напоминаний",
                                                  icon_size=18, on_click=choose_reminder_font),
                                    ft.IconButton(ft.Icons.ADD_CIRCLE,
                                                  tooltip="Добавить напоминание",
                                                  on_click=lambda e: reminder_dialog()),
                                ], spacing=0)),
                                hint("Окно появится за день до даты и в саму дату."),
                                reminders_list,
                            ], spacing=6, scroll=ft.ScrollMode.ADAPTIVE, expand=True),
                        ]),
                    ], expand=True, spacing=0),
                ),
            ], expand=True, spacing=6),
            )
        )
    )

def logout(page):
    # полный выход: не запоминаем пользователя для автовхода
    from services.auth_store import clear_last_user
    clear_last_user()
    page.session.store.clear()
    from screens.login import login_screen
    login_screen(page)

def switch_user(page):
    # смена: остаёмся в памяти последним пользователем, но показываем форму входа
    page.session.store.clear()
    from screens.login import login_screen
    login_screen(page)
