"""Binary live message: 4-byte big-endian header length, LiveFrame JSON, then the JPEG."""

import struct

from schemas.live import LiveFrame


def encode_frame(frame: LiveFrame, jpeg: bytes) -> bytes:
    header = frame.model_dump_json().encode("utf-8")
    return struct.pack(">I", len(header)) + header + jpeg
