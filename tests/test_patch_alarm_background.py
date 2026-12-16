import io
import sys
import os
import wave
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from tools.patch_alarm_background import DURATION_SECONDS, make_wav


def test_make_wav_is_one_minute():
    """Нативное уведомление должно звучать ровно минуту."""
    data = make_wav(0)
    with wave.open(io.BytesIO(data)) as w:
        assert w.getnframes() == w.getframerate() * DURATION_SECONDS
        assert w.getnframes() > 0
