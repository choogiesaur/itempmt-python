"""PRS compression for PSO GameCube files (LZ77-style, big-endian container).

Lifted verbatim from the ItemPMT editor so the whole suite shares one
implementation. ``prs_compress`` is conservative but always round-trips.
"""
import struct


def prs_decompress(src):
    out = bytearray()
    pos, ctrl, bits = 0, 0, 0

    def byte():
        nonlocal pos
        if pos >= len(src):
            raise ValueError("Truncated or invalid PRS data")
        pos += 1
        return src[pos - 1]

    def bit():
        nonlocal ctrl, bits
        if not bits:
            ctrl, bits = byte(), 8
        value = ctrl & 1
        ctrl >>= 1
        bits -= 1
        return value

    while pos < len(src):
        if bit():
            out.append(byte())
            continue
        if bit():
            word = byte()
            word |= byte() << 8
            if word >> 3 == 0:
                return bytes(out)
            offset = (word >> 3) - 0x2000
            size = (word & 7) + 2 if word & 7 else byte() + 1
        else:
            size = bit() << 1
            size = (size | bit()) + 2
            offset = byte() - 0x100
        if len(out) + offset < 0 or len(out) > 0x1000000:
            raise ValueError("Invalid PRS data")
        for _ in range(size):
            out.append(out[offset])
    return bytes(out)


def prs_compress(data):
    out = bytearray()
    ctrl_at, used = 0, 8

    def bit(value):
        nonlocal ctrl_at, used
        if used == 8:
            ctrl_at, used = len(out), 0
            out.append(0)
        out[ctrl_at] |= value << used
        used += 1

    seen = {}
    i, n = 0, len(data)
    while i < n:
        best, dist = 0, 0
        limit = min(256, n - i)
        for j in reversed(seen.get(data[i : i + 2], [])[-200:]):
            if i - j > 0x1FFF:
                break
            length = 0
            while length < limit and data[j + length] == data[i + length]:
                length += 1
            if length > best:
                best, dist = length, i - j
                if length == limit:
                    break
        if 2 <= best <= 5 and dist <= 0x100:
            bit(0)
            bit(0)
            bit((best - 2) >> 1)
            bit((best - 2) & 1)
            out.append(0x100 - dist)
        elif best >= 3:
            bit(0)
            bit(1)
            word = ((0x2000 - dist) << 3) | (best - 2 if best <= 9 else 0)
            out += struct.pack("<H", word)
            if best > 9:
                out.append(best - 1)
        else:
            best = 1
            bit(1)
            out.append(data[i])
        for k in range(i, i + best):
            seen.setdefault(data[k : k + 2], []).append(k)
        i += best
    bit(0)
    bit(1)
    out += b"\0\0"
    return bytes(out)
