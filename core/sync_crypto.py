"""Pure-Python libhydrogen secretbox, matching Ren'Py's renpy.encryption.

Ren'Py Sync encrypts the save zip with libhydrogen's Gimli-based secretbox
(`hydro_secretbox_encrypt`, context b"shirocat", message id 0). Implementing the
primitive here avoids a native build while staying byte-compatible with the
engine, which is what lets a desktop tool read and write the official sync
endpoint without the game running.
"""
from __future__ import annotations

import os
import struct
import hmac

BLOCKBYTES = 48
CAPACITY = 32
RATE = 16

TAG_HEADER = 0x01
TAG_PAYLOAD = 0x02
TAG_FINAL = 0x08
TAG_FINAL0 = 0xF8
TAG_KEY0 = 0xFE
TAG_KEY = 0xFF

DOMAIN_AEAD = 0x0
DOMAIN_XOF = 0xF

IVBYTES = 20
SIVBYTES = 20
MACBYTES = 16
HEADERBYTES = SIVBYTES + MACBYTES
KEYBYTES = 32
CONTEXTBYTES = 8


def _rotl32(value: int, bits: int) -> int:
    return ((value << bits) | (value >> (32 - bits))) & 0xFFFFFFFF


def _gimli(state: list[int]) -> None:
    for round_number in range(24, 0, -1):
        for column in range(4):
            x = _rotl32(state[column], 24)
            y = _rotl32(state[4 + column], 9)
            z = state[8 + column]
            state[8 + column] = (x ^ ((z << 1) & 0xFFFFFFFF) ^ (((y & z) << 2) & 0xFFFFFFFF)) & 0xFFFFFFFF
            state[4 + column] = (y ^ x ^ (((x | z) << 1) & 0xFFFFFFFF)) & 0xFFFFFFFF
            state[column] = (z ^ y ^ (((x & y) << 3) & 0xFFFFFFFF)) & 0xFFFFFFFF
        if round_number & 3 == 0:
            state[0], state[1] = state[1], state[0]
            state[2], state[3] = state[3], state[2]
            state[0] ^= 0x9E377900 | round_number
        elif round_number & 3 == 2:
            state[0], state[2] = state[2], state[0]
            state[1], state[3] = state[3], state[1]


def _core(buf: bytearray, tag: int) -> None:
    buf[BLOCKBYTES - 1] ^= tag
    state = list(struct.unpack("<12I", bytes(buf)))
    _gimli(state)
    buf[:] = struct.pack("<12I", *state)


def _pad(buf: bytearray, position: int, domain: int) -> None:
    buf[position] ^= (domain << 1) | 1
    buf[RATE - 1] ^= 0x80


def _xor_into(buf: bytearray, key: bytes, offset: int, length: int, target: int = 0) -> None:
    for index in range(length):
        buf[target + index] ^= key[offset + index]


def _setup(msg_id: int, context: bytes, key: bytes, iv: bytes, key_tag: int) -> bytearray:
    if len(context) != CONTEXTBYTES:
        raise ValueError("context must be 8 bytes")
    if len(key) != KEYBYTES:
        raise ValueError("key must be 32 bytes")
    if len(iv) != IVBYTES:
        raise ValueError("iv must be 20 bytes")
    buf = bytearray(BLOCKBYTES)
    buf[0:8] = b"\x06sbx256\x08"
    buf[8:16] = context
    _core(buf, TAG_HEADER)
    _xor_into(buf, key, 0, RATE)
    _core(buf, key_tag)
    _xor_into(buf, key, RATE, RATE)
    _core(buf, key_tag)
    buf[0] ^= IVBYTES
    _xor_into(buf, iv, 0, RATE - 1, target=1)
    _core(buf, TAG_HEADER)
    _xor_into(buf, iv, RATE - 1, IVBYTES - (RATE - 1))
    _xor_into(buf, struct.pack("<Q", msg_id), 0, 8, target=IVBYTES - RATE)
    _core(buf, TAG_HEADER)
    return buf


def _final(buf: bytearray, key: bytes, tag: int) -> None:
    _xor_into(buf, key, 0, CAPACITY, target=RATE)
    _core(buf, tag)
    _xor_into(buf, key, 0, CAPACITY, target=RATE)
    _core(buf, tag)


def _xor_encrypt(buf: bytearray, message: bytes, n: int, progress=lambda *a: None) -> bytes:
    out = bytearray(n)
    full = n // RATE
    for index in range(full):
        if index % 1024 == 0:
            progress("encrypt", 50 + index / max(1, full) * 50)
        base = index * RATE
        for offset in range(RATE):
            out[base + offset] = message[base + offset] ^ buf[offset]
        buf[0:RATE] = out[base:base + RATE]
        _core(buf, TAG_PAYLOAD)
    leftover = n % RATE
    if leftover:
        base = full * RATE
        for offset in range(leftover):
            out[base + offset] = message[base + offset] ^ buf[offset]
        buf[0:leftover] = out[base:base + leftover]
    _pad(buf, leftover, DOMAIN_AEAD)
    _core(buf, TAG_PAYLOAD)
    return bytes(out)


def _xor_decrypt(buf: bytearray, ciphertext: bytes, n: int, progress=lambda *a: None) -> bytes:
    out = bytearray(n)
    full = n // RATE
    for index in range(full):
        if index % 1024 == 0:
            progress("decrypt", index / max(1, full) * 100)
        base = index * RATE
        for offset in range(RATE):
            out[base + offset] = ciphertext[base + offset] ^ buf[offset]
        buf[0:RATE] = ciphertext[base:base + RATE]
        _core(buf, TAG_PAYLOAD)
    leftover = n % RATE
    if leftover:
        base = full * RATE
        for offset in range(leftover):
            out[base + offset] = ciphertext[base + offset] ^ buf[offset]
        buf[0:leftover] = ciphertext[base:base + leftover]
    _pad(buf, leftover, DOMAIN_AEAD)
    _core(buf, TAG_PAYLOAD)
    return bytes(out)


def encrypt(message: bytes, key: bytes, context: bytes = b"shirocat", msg_id: int = 0, iv: bytes | None = None, progress=lambda *a: None) -> bytes:
    iv = os.urandom(IVBYTES) if iv is None else iv
    buf = _setup(msg_id, context, key, iv, TAG_KEY0)
    full = len(message) // RATE
    for index in range(full):
        if index % 1024 == 0:
            progress("authenticate", index / max(1, full) * 50)
        _xor_into(buf, message, index * RATE, RATE)
        _core(buf, TAG_PAYLOAD)
    leftover = len(message) % RATE
    if leftover:
        _xor_into(buf, message, full * RATE, leftover)
    _pad(buf, leftover, DOMAIN_XOF)
    _core(buf, TAG_PAYLOAD)
    _final(buf, key, TAG_FINAL0)
    siv = bytes(buf[RATE:RATE + SIVBYTES])
    buf = _setup(msg_id, context, key, siv, TAG_KEY)
    ciphertext = _xor_encrypt(buf, message, len(message), progress)
    _final(buf, key, TAG_FINAL)
    mac = bytes(buf[RATE:RATE + MACBYTES])
    return siv + mac + ciphertext


def decrypt(ciphertext: bytes, key: bytes, context: bytes = b"shirocat", msg_id: int = 0, progress=lambda *a: None) -> bytes:
    if len(ciphertext) < HEADERBYTES:
        raise ValueError("ciphertext is shorter than the secretbox header")
    siv = ciphertext[0:SIVBYTES]
    mac = ciphertext[SIVBYTES:HEADERBYTES]
    body = ciphertext[HEADERBYTES:]
    buf = _setup(msg_id, context, key, siv, TAG_KEY)
    message = _xor_decrypt(buf, body, len(body), progress)
    _final(buf, key, TAG_FINAL)
    if not hmac.compare_digest(bytes(buf[RATE:RATE + MACBYTES]), mac):
        raise ValueError("message authentication failed")
    return message
