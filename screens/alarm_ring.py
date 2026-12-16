"""Экран звонка: играет мелодию, ждёт «Стоп» или гасит звук через минуту.

Диалог показываем ПЕРВЫМ, а плеер создаём следом: на Android создание
audio-сервиса может занять время или не удаться, но звонок пользователь
обязан увидеть в любом случае.

Звук идёт по каналу будильника (USAGE_ALARM, патч tools/patch_flet_audio.py),
поэтому слышен даже при выключенном или минимальном медиа-звуке.

Если приложение было свёрнуто, мелодию уже играет системное уведомление
(60-секундный raw-звук). Тогда диалог показывается без второго плеера, а при
возврате в приложение его звук подхватывается (start_audio).
"""
import threading

import flet as ft

from services.alarm_service import SOUNDS, format_schedule
from services.sounds import sound_bytes

RING_SECONDS = 60      # сколько играет мелодия (по спецификации)
RAMP_SECONDS = 8       # нарастание громкости от тихого к полному
START_VOLUME = 0.25    # слышно сразу, но не пугает

# держим плееры живыми, пока играют: без ссылки сервис выгружается сборщиком
_active = []
# показанные (будильник, точка) — уведомление и планировщик не звонят дважды
_shown = []
# активные диалоги: можно включить звук, если приложение вернулось в foreground
_active_rings = {}


def _ring_key(alarm, point):
    try:
        point_key = point.isoformat(timespec="minutes")
    except Exception:
        point_key = str(point)
    return (alarm.get("id"), point_key)


def _claim_ring(alarm, point) -> bool:
    """Первый вызов для этой точки звонка — True, повторный — False."""
    key = _ring_key(alarm, point)
    if key in _shown:
        return False
    _shown.append(key)
    del _shown[:-20]
    return True


def show_ring(page: ft.Page, alarm: dict, point, play_audio=True, on_done=None):
    """Показывает диалог звонка и запускает звук. Возвращает управление сразу.

    play_audio=False — мелодию уже играет нативное уведомление (приложение
    было свёрнуто); диалог покажем без второго звука.
    """
    key = _ring_key(alarm, point)
    existing = _active_rings.get(key)
    if existing is not None:
        if play_audio and not existing["audio"]:
            existing["audio"] = True
            existing["start_audio"]()
        return
    if not _claim_ring(alarm, point):
        return

    stopped = threading.Event()
    state = {"player": None, "wake": None, "audio": bool(play_audio)}
    note = ft.Text("", size=11, color=ft.Colors.ORANGE)

    def finish(e=None):
        if stopped.is_set():
            return
        stopped.set()
        _active_rings.pop(key, None)
        player = state["player"]
        if player is not None:
            page.run_task(_pause, player)
            if player in _active:
                _active.remove(player)
        wake = state["wake"]
        if wake is not None:
            page.run_task(_release_wake, wake)
        if on_done is not None:
            try:
                on_done()
            except Exception:
                pass
        page.pop_dialog()

    def create_player():
        try:
            import flet_audio as fa
            data = sound_bytes(alarm.get("sound_id", 0))
            player = fa.Audio(src=data, autoplay=True, volume=START_VOLUME,
                              release_mode=fa.ReleaseMode.LOOP)
            state["player"] = player
            _active.append(player)
            threading.Thread(target=ramp, daemon=True).start()
        except Exception as ex:
            note.value = f"Звук недоступен: {type(ex).__name__}"
            try:
                page.update()
            except Exception:
                pass

    def init_audio():
        """Плеер и удержание экрана — после показа диалога: сбой звука не скроет звонок."""
        if state["audio"]:
            create_player()
        # экран не должен погаснуть, пока звенит
        try:
            wake = ft.Wakelock()
            state["wake"] = wake
            page.run_task(_hold_wake, wake)
        except Exception:
            pass

    def start_audio():
        if stopped.is_set() or state["player"] is not None:
            return
        state["audio"] = True
        create_player()

    def ramp():
        """Плавно поднимаем громкость, пока не остановили."""
        for step in range(RAMP_SECONDS):
            if stopped.wait(1):
                return
            player = state["player"]
            if player is None:
                continue
            volume = min(1.0, START_VOLUME + (1 - START_VOLUME) * (step + 1) / RAMP_SECONDS)
            try:
                page.run_thread(_set_volume, player, volume)
            except Exception:
                return

    def bring_to_front():
        """Выводим окно поверх других: будильник должен быть виден."""
        try:
            page.run_task(_to_front, page)
        except Exception:
            pass

    dialog = ft.AlertDialog(
        modal=True,
        title=ft.Text(f"⏰ Будильник · {point.strftime('%H:%M')}"),
        content=ft.Column([
            ft.Text(format_schedule(alarm), size=13),
            ft.Text(f"Звук: {_sound_name(alarm.get('sound_id', 0))}", size=12,
                    color=ft.Colors.GREY),
            note,
        ], spacing=4, tight=True),
        actions=[ft.ElevatedButton("Стоп", on_click=finish)],
    )
    _active_rings[key] = {"audio": state["audio"], "start_audio": start_audio}
    page.run_thread(init_audio)
    page.show_dialog(dialog)
    bring_to_front()
    timer = threading.Timer(RING_SECONDS, finish)
    timer.daemon = True
    timer.start()


async def _to_front(page):
    try:
        await page.window.to_front()
    except Exception:
        pass  # на мобильных вызов может быть не поддержан


async def _hold_wake(wake):
    try:
        await wake.enable()
    except Exception:
        pass


async def _release_wake(wake):
    try:
        await wake.disable()
    except Exception:
        pass


def _sound_name(sound_id):
    """Имя трека по id; SOUNDS — список, id может выйти за границы."""
    return SOUNDS[sound_id] if 0 <= sound_id < len(SOUNDS) else ""


def _set_volume(player, volume):
    try:
        player.volume = volume
        player.update()
    except Exception:
        pass


async def _pause(player):
    try:
        await player.pause()
    except Exception:
        pass
