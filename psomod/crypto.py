"""The cipher wrapping PSO's GameCube text files (Text<Language>.pr2 / .pr3).

Each file is ``>II`` (decompressed size, seed) followed by the PRS-compressed
body XORed, one big-endian word at a time, with PSO's subtractive keystream (the
"PC" generator). XOR is its own inverse, so :func:`encrypt` and the decrypt step
share one keystream; only the seed in the header differs between files.
"""
import struct


def _keystream(seed):
    """PSO's subtractive random generator, seeded from the file header."""
    state = [0] * 57
    state[55] = state[56] = seed
    a, b = 1, seed
    for i in range(0x15, 0x46F, 0x15):
        b = (b - a) & 0xFFFFFFFF
        state[i % 55] = a
        a, b = b, state[i % 55]

    def mix():
        for i in range(1, 56):
            state[i] = (state[i] - state[i + 31 if i < 25 else i - 24]) & 0xFFFFFFFF

    for _ in range(4):
        mix()
    position = 56
    while True:
        if position == 56:
            mix()
            position = 1
        yield state[position]
        position += 1


def decrypt(raw):
    """Text*.pr2/.pr3 bytes -> (decompressed size, PRS-compressed body)."""
    if len(raw) < 12:
        raise ValueError("Too short to be a PSO text file")
    size, seed = struct.unpack_from(">II", raw)
    keys = _keystream(seed)
    body = raw[8:] + bytes(-len(raw) % 4)
    out = b"".join(struct.pack(">I", word ^ next(keys)) for (word,) in struct.iter_unpack(">I", body))
    return size, out


def encrypt(decompressed_size, compressed_body, seed=0x00010000):
    """Wrap a PRS-compressed body back into an encrypted .pr2/.pr3 file.

    ``decompressed_size`` is what the body expands to (the header stores it, not
    the compressed length). Any seed round-trips; the default is a plain one.
    """
    keys = _keystream(seed)
    body = bytes(compressed_body) + bytes(-len(compressed_body) % 4)
    out = b"".join(struct.pack(">I", word ^ next(keys)) for (word,) in struct.iter_unpack(">I", body))
    return struct.pack(">II", decompressed_size, seed) + out
