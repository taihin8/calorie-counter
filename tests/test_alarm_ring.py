import sys, os
from datetime import datetime
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from screens.alarm_ring import _claim_ring


def test_claim_ring_deduplicates_same_point():
    alarm = {"id": 424242}
    point = datetime(2026, 1, 2, 7, 30)
    assert _claim_ring(alarm, point) is True
    assert _claim_ring(alarm, point) is False
    assert _claim_ring({"id": 424243}, point) is True
