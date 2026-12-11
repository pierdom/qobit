from qobit.formatting import clock


def test_clock_writes_minutes_then_hours():
    assert clock(0) == "0:00"
    assert clock(65) == "1:05"
    assert clock(3599) == "59:59"
    assert clock(3600) == "1:00:00"
    assert clock(4505) == "1:15:05"


def test_clock_takes_a_position_in_float_seconds_and_never_goes_negative():
    assert clock(65.9) == "1:05"
    assert clock(-3) == "0:00"
