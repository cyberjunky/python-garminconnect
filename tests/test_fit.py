"""Regression tests for FIT encoder utilities."""

from io import BytesIO

from garminconnect.fit import FitEncoder  # type: ignore[attr-defined]


def test_str_formats_hex_and_preserves_buffer_position():
    encoder = FitEncoder()
    encoder.buf = BytesIO(bytes(range(16)) + b"\x80\xff")
    encoder.buf.seek(7)

    assert str(encoder) == ("00 01 02 03 04 05 06 07 08 09 0a 0b 0c 0d 0e 0f\n80 ff")
    assert encoder.buf.tell() == 7
