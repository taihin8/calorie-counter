"""Патч фонового будильника: 60-секундный звук в нативном уведомлении.

Зачем: если приложение свёрнуто и система заморозила Python-поток, Flet-плеер
может не успеть зазвучать. Тогда звонок делает системное уведомление:
на канале будильника лежит 60-секундная мелодия, звук идёт по USAGE_ALARM
и не зависит от громкости медиа. Full-screen intent поднимает приложение
поверх экрана блокировки; когда приложение оживает, оно забирает звонок
себе (диалог на минуту) и гасит уведомление.

Скрипт идемпотентный. Запускать после первого прохода flet build apk
(когда появился build/flutter) и до второго прохода.

Запуск: python tools/patch_alarm_background.py
"""
import array
import io
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DURATION_SECONDS = 60
SOUND_COUNT = 5
MARKER = "// alarm-sound patch"

# Патч Dart-части flet_android_notifications: каналы и уведомления будильника
# должны играть по потоку будильника (USAGE_ALARM), а не уведомлений.
CHANNEL_OLD = """              showBadge: a["show_badge"] as bool? ?? true,
              bypassDnd: a["channel_bypass_dnd"] as bool? ?? false,
            ),"""
CHANNEL_NEW = """              showBadge: a["show_badge"] as bool? ?? true,
              bypassDnd: a["channel_bypass_dnd"] as bool? ?? false,
              // alarm-sound patch
              audioAttributesUsage:
                  (a["channel_id"] as String? ?? "").startsWith("alarms")
                      ? AudioAttributesUsage.alarm
                      : AudioAttributesUsage.notification,
            ),"""
DETAILS_OLD = """      category: category,
      fullScreenIntent: fullScreenIntent,
      when: when,
      showWhen: showWhen,"""
DETAILS_NEW = """      // alarm-sound patch
      audioAttributesUsage: channelId.startsWith("alarms")
          ? AudioAttributesUsage.alarm
          : AudioAttributesUsage.notification,
      category: category,
      fullScreenIntent: fullScreenIntent,
      when: when,
      showWhen: showWhen,"""


def make_wav(sound_id: int) -> bytes:
    """Повторяет 8-секундную петлю до 60 секунд без щелчков на стыках."""
    sys.path.insert(0, str(ROOT))
    from services.sounds import sound_bytes

    with wave.open(io.BytesIO(sound_bytes(sound_id))) as w:
        channels = w.getnchannels()
        width = w.getsampwidth()
        rate = w.getframerate()
        frames = w.readframes(w.getnframes())

    if width != 2:
        raise ValueError("ожидался 16-битный звук")
    samples = array.array("h")
    samples.frombytes(frames)
    need = rate * DURATION_SECONDS * channels
    repeats = (need + len(samples) - 1) // len(samples)
    cut = (samples * repeats)[:need]

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(cut.tobytes())
    return buf.getvalue()


def write_raw_sounds(raw_dir: Path) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    for sid in range(SOUND_COUNT):
        path = raw_dir / f"alarm_{sid}.wav"
        path.write_bytes(make_wav(sid))
        print(f"raw      {path.relative_to(ROOT)} ({path.stat().st_size} байт)")


def patch_dart(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if MARKER in text:
        return "already"
    if text.count(CHANNEL_OLD) != 1 or text.count(DETAILS_OLD) < 1:
        return "error: не найдены места для патча"
    text = text.replace(CHANNEL_OLD, CHANNEL_NEW, 1)
    text = text.replace(DETAILS_OLD, DETAILS_NEW)
    path.write_text(text, encoding="utf-8")
    return "patched"


def find_dart_targets() -> list:
    candidates = [
        ROOT / ".venv/Lib/site-packages/flutter/flet_android_notifications/lib/src/notifications_service.dart",
        ROOT / "build/flutter-packages/flet_android_notifications/lib/src/notifications_service.dart",
    ]
    return [p for p in candidates if p.exists()]


def main() -> int:
    res_root = ROOT / "build/flutter/android/app/src/main/res"
    if not res_root.exists():
        print("не найден build/flutter/android — сначала пройдите первый проход сборки")
        return 1
    write_raw_sounds(res_root / "raw")

    targets = find_dart_targets()
    if not targets:
        print("не найдена Dart-часть flet_android_notifications")
        return 1
    failed = False
    for path in targets:
        result = patch_dart(path)
        print(f"{result:8} {path.relative_to(ROOT)}")
        if result.startswith("error"):
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
