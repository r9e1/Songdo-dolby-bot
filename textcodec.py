#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Opaque text: every string this program carries lives here as a sealed blob.

Two layers. The text is packed first (zlib), then sealed with a key (HMAC
keystream in counter mode plus a truncated tag), so the bytes in this
repository say nothing about the strings they hold. The key comes from the
``PACK_KEY`` environment variable, or from a local ``.env`` next to this file
that is not part of the repository. Without that key every blob decodes to an
empty string, which is the whole point: the repository is only half the
program, the key is the other half.

Making a blob (prints the call to paste into the source)::

    PACK_KEY=... python3 textcodec.py pack "some text"
    >> _t("ZzJa...")

Reading one back, for a quick look at a value::

    PACK_KEY=... python3 textcodec.py show ZzJa...

"""

import base64
import hashlib
import hmac
import os
import struct
import sys
import zlib

MARK = b"g2"
CONTEXT = b"grid"
NONCE = 8
TAG = 16


def _key_from_env_file():
    """The key written in a local .env beside this file (never in the repo)."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, ".env"), "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line.startswith("PACK_KEY"):
                    value = line.split("=", 1)[-1].strip()
                    return value.strip('"').strip("'")
    except OSError:
        pass
    return ""


def _raw_key():
    return os.environ.get("PACK_KEY", "").strip() or _key_from_env_file()


def key_bytes(raw=None):
    """The 32-byte key a blob is sealed with (empty when there is no key)."""
    raw = _raw_key() if raw is None else str(raw)
    raw = raw.strip()
    if not raw:
        return b""
    if len(raw) == 64:
        try:
            return bytes.fromhex(raw)
        except ValueError:
            pass
    return hashlib.sha256(raw.encode("utf-8")).digest()


def has_key():
    return bool(key_bytes())


def _stream(key, nonce, size):
    out = bytearray()
    counter = 0
    while len(out) < size:
        out += hmac.new(key, nonce + struct.pack(">Q", counter),
                        hashlib.sha256).digest()
        counter += 1
    return bytes(out[:size])


def _xor(data, stream):
    return bytes(a ^ b for a, b in zip(data, stream))


def seal(text, raw_key=None):
    """The sealed blob for one string."""
    key = key_bytes(raw_key)
    if not key:
        raise RuntimeError("PACK_KEY is not set: no blob can be made")
    nonce = os.urandom(NONCE)
    body = zlib.compress(str(text).encode("utf-8"), 9)
    body = _xor(body, _stream(key, nonce, len(body)))
    tag = hmac.new(key, CONTEXT + MARK + nonce + body,
                   hashlib.sha256).digest()[:TAG]
    return base64.b64encode(MARK + nonce + tag + body).decode("ascii")


def decode(blob):
    """The string a blob was sealed from (empty when it cannot be opened)."""
    key = key_bytes()
    if not key:
        return ""
    try:
        data = base64.b64decode(str(blob).encode("ascii"), validate=True)
    except Exception:
        return ""
    if not data.startswith(MARK) or len(data) < len(MARK) + NONCE + TAG:
        return ""
    nonce = data[len(MARK):len(MARK) + NONCE]
    tag = data[len(MARK) + NONCE:len(MARK) + NONCE + TAG]
    body = data[len(MARK) + NONCE + TAG:]
    want = hmac.new(key, CONTEXT + MARK + nonce + body,
                    hashlib.sha256).digest()[:TAG]
    if not hmac.compare_digest(tag, want):
        return ""
    try:
        raw = zlib.decompress(_xor(body, _stream(key, nonce, len(body))))
    except Exception:
        return ""
    try:
        value = raw.decode("utf-8")
    except Exception:
        return ""
    OPENED.append(value)
    return value


# Everything that was opened this run, so a log line can be scrubbed of it.
OPENED = []


# The short name the program uses everywhere.
_t = decode


def _main(argv):
    if len(argv) < 2 or argv[0] not in ("pack", "show"):
        print(__doc__)
        return 2
    if argv[0] == "pack":
        print('_t("{0}")'.format(seal(" ".join(argv[1:]))))
        return 0
    for blob in argv[1:]:
        print(decode(blob))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
