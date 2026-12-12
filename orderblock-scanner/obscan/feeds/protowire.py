"""A tiny protobuf wire-format reader (and writer, for tests).

Upstox streams market data as protobuf. Decoding the handful of fields we need by field
number avoids shipping the protobuf runtime, which matters inside the Android app.
"""

from __future__ import annotations

import struct

Fields = dict[int, list[int | bytes]]

VARINT, FIXED64, LENGTH, FIXED32 = 0, 1, 2, 5


def _varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if pos >= len(buf):
            raise ValueError("truncated varint")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")


def parse(buf: bytes) -> Fields:
    """Split a message into {field_number: [raw values]} (ints for varints, bytes otherwise)."""
    fields: Fields = {}
    pos = 0
    while pos < len(buf):
        key, pos = _varint(buf, pos)
        number, wire = key >> 3, key & 7
        if wire == VARINT:
            value, pos = _varint(buf, pos)
        elif wire == FIXED64:
            value, pos = buf[pos:pos + 8], pos + 8
        elif wire == LENGTH:
            length, pos = _varint(buf, pos)
            value, pos = buf[pos:pos + length], pos + length
        elif wire == FIXED32:
            value, pos = buf[pos:pos + 4], pos + 4
        else:
            raise ValueError(f"unsupported wire type {wire}")
        if pos > len(buf):
            raise ValueError("truncated message")
        fields.setdefault(number, []).append(value)
    return fields


def first(fields: Fields, number: int) -> int | bytes | None:
    values = fields.get(number)
    return values[0] if values else None


def double(fields: Fields, number: int) -> float | None:
    raw = first(fields, number)
    return struct.unpack("<d", raw)[0] if isinstance(raw, bytes) and len(raw) == 8 else None


def int64(fields: Fields, number: int) -> int | None:
    raw = first(fields, number)
    if not isinstance(raw, int):
        return None
    return raw - (1 << 64) if raw >= 1 << 63 else raw


def message(fields: Fields, number: int) -> Fields | None:
    raw = first(fields, number)
    return parse(raw) if isinstance(raw, bytes) else None


def string(fields: Fields, number: int) -> str | None:
    raw = first(fields, number)
    return raw.decode("utf-8") if isinstance(raw, bytes) else None


# ----- writer (used to build test frames) ---------------------------------------------------
def _encode_varint(value: int) -> bytes:
    if value < 0:
        value += 1 << 64
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def enc_varint(number: int, value: int) -> bytes:
    return _encode_varint(number << 3 | VARINT) + _encode_varint(value)


def enc_double(number: int, value: float) -> bytes:
    return _encode_varint(number << 3 | FIXED64) + struct.pack("<d", value)


def enc_bytes(number: int, value: bytes | str) -> bytes:
    data = value.encode() if isinstance(value, str) else value
    return _encode_varint(number << 3 | LENGTH) + _encode_varint(len(data)) + data
