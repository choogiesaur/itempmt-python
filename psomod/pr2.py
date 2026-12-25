"""Read and write PSO GameCube text files (Text<Language>.pr2 + .pr3).

A ``.pr2`` is a PRS-compressed, encrypted REL blob: a pool of null-terminated
strings followed by arrays of big-endian pointers into that pool, and a trailing
directory that lists where each array starts. The matching ``.pr3`` is the
relocation table — the sorted list of every word in the ``.pr2`` that holds a
pointer, stored as cumulative ``/4`` deltas behind a small header.

Item names are the first array (table 0) and item descriptions the second (table
1); the game reads both by the item's PMT ``id`` field. This module edits either
by index and can grow either; every other table (menus, …) is carried through
untouched by relocating it, so the file stays valid whatever its contents are.

    text = Pr2Text.load(open("TextEnglish.pr2", "rb").read(),
                        open("TextEnglish.pr3", "rb").read())
    text.set_name(0x100, "My Saber")
    text.set_description(0x100, "A blade that is mine.\nAttacks 1 enemy.")
    new_id = text.add_name("Brand New Item")
    pr2_bytes, pr3_bytes = text.save()
"""
import struct

from . import crypto
from .prs import prs_compress, prs_decompress

_RELOC_HEADER = 0x20  # bytes before the u16 delta list in a .pr3


def _decode_relocs(d3):
    """A decompressed .pr3 -> the sorted pointer locations it encodes."""
    count = struct.unpack_from(">I", d3, 4)[0]
    locations, position = [], 0
    for i in range(count):
        position += struct.unpack_from(">H", d3, _RELOC_HEADER + i * 2)[0] * 4
        locations.append(position)
    return locations


def _encode_relocs(locations, pr2_length):
    """Pointer locations + the new .pr2 length -> a decompressed .pr3."""
    locations = sorted(locations)
    out = bytearray(struct.pack(">IIIIIIII", 0x20000000, len(locations), 1, 0, pr2_length - 8, 0, 0, 0))
    last = 0
    for location in locations:
        step = (location - last) // 4
        if step > 0xFFFF:
            raise ValueError("Relocation gap too large to encode")
        out += struct.pack(">H", step)
        last = location
    return bytes(out)


class Pr2Text:
    def __init__(self, data, locations):
        self.data = bytearray(data)
        self.locations = sorted(locations)

    # ── loading / saving ──
    @classmethod
    def load(cls, pr2_bytes, pr3_bytes=None):
        """Read a .pr2. The .pr3 relocation file is only needed to write back;
        reading names works from the .pr2 alone."""
        _, body2 = crypto.decrypt(pr2_bytes)
        locations = []
        if pr3_bytes is not None:
            _, body3 = crypto.decrypt(pr3_bytes)
            locations = _decode_relocs(prs_decompress(body3))
        return cls(prs_decompress(body2), locations)

    def save(self, pr2_seed=0x00010000, pr3_seed=0x00010000):
        if not self.locations:
            raise ValueError("Cannot write a .pr2 that was loaded without its .pr3")
        return self._save(pr2_seed, pr3_seed)

    def _save(self, pr2_seed=0x00010000, pr3_seed=0x00010000):
        """Return (pr2_bytes, pr3_bytes), ready to write to disc."""
        d3 = _encode_relocs(self.locations, len(self.data))
        pr2 = crypto.encrypt(len(self.data), prs_compress(bytes(self.data)), pr2_seed)
        pr3 = crypto.encrypt(len(d3), prs_compress(d3), pr3_seed)
        return pr2, pr3

    # ── tables ──
    # The game reads both of these by the item's PMT ``id`` field: table 0 is the
    # item names (get_text_collection), table 1 the descriptions
    # (get_item_description_text). They are parallel arrays indexed by the same id.
    NAMES = 0
    DESCRIPTIONS = 1

    def _u32(self, offset):
        return struct.unpack_from(">I", self.data, offset)[0]

    @property
    def _directory(self):
        return self._u32(len(self.data) - 4)

    def _table_starts(self):
        """Every table-start pointer the directory lists, in directory order."""
        directory = self._directory
        count = (len(self.data) - 4 - directory) // 4
        return [self._u32(directory + k * 4) for k in range(count)]

    def table_start(self, table):
        return self._u32(self._directory + table * 4)

    def _table_end(self, table):
        """A table runs from its start up to wherever the next table begins."""
        start = self.table_start(table)
        later = [s for s in self._table_starts() if s > start] + [self._directory]
        return min(later)

    def table_len(self, table):
        return (self._table_end(table) - self.table_start(table)) // 4

    def _string_at(self, offset, encoding):
        end = self.data.index(b"\0", offset)
        return self.data[offset:end].decode(encoding, "replace")

    def get_entry(self, table, index, encoding="cp1252"):
        count = self.table_len(table)
        if not 0 <= index < count:
            raise IndexError("Entry %d is outside table %d (0..%d)" % (index, table, count - 1))
        return self._string_at(self._u32(self.table_start(table) + index * 4), encoding)

    def entries(self, table, encoding="cp1252"):
        start, count = self.table_start(table), self.table_len(table)
        return [self._string_at(self._u32(start + i * 4), encoding) for i in range(count)]

    # ── editing ──
    def _pool_end(self):
        """Where the string pool stops and the pointer arrays begin."""
        return min(self.locations)

    def _insert(self, at, blob, new_pointer_locations=()):
        """Splice ``blob`` into the file at ``at`` and relocate everything after.

        Pointer *values* that referenced ``>= at`` move with their target;
        pointer *locations* ``>= at`` shift to their new home. ``blob`` must be a
        multiple of 4 bytes long. Any ``new_pointer_locations`` (given in the
        post-insert coordinate space) are added to the relocation set.
        """
        delta = len(blob)
        for location in self.locations:
            value = self._u32(location)
            if value >= at:
                struct.pack_into(">I", self.data, location, value + delta)
        self.data[at:at] = blob
        self.locations = sorted(
            [loc + delta if loc >= at else loc for loc in self.locations] + list(new_pointer_locations)
        )

    def _string_blob(self, text, encoding):
        blob = text.encode(encoding) + b"\0"
        return blob + bytes(-len(blob) % 4)

    def _add_string(self, text, encoding):
        """Append a string to the pool and return the offset it landed at."""
        at = self._pool_end()
        self._insert(at, self._string_blob(text, encoding))
        return at

    def set_entry(self, table, index, text, encoding="cp1252"):
        """Point entry ``index`` of ``table`` at a fresh copy of ``text``."""
        count = self.table_len(table)
        if not 0 <= index < count:
            raise IndexError("Entry %d is outside table %d (0..%d)" % (index, table, count - 1))
        slot = self.table_start(table) + index * 4  # read before the pool grows under us
        shift = len(self._string_blob(text, encoding))
        offset = self._add_string(text, encoding)
        struct.pack_into(">I", self.data, slot + shift, offset)

    def append_entry(self, table, text, encoding="cp1252"):
        """Grow ``table`` by one entry for ``text``; return its new index."""
        index = self.table_len(table)
        offset = self._add_string(text, encoding)
        slot = self._table_end(table)  # the table's new last slot, after the string insert
        self._insert(slot, struct.pack(">I", offset), new_pointer_locations=[slot])
        return index

    # ── names (table 0) and descriptions (table 1), by item id ──
    @property
    def names_start(self):
        return self.table_start(self.NAMES)

    @property
    def names_end(self):
        return self._table_end(self.NAMES)

    @property
    def name_count(self):
        return self.table_len(self.NAMES)

    def get_name(self, index, encoding="cp1252"):
        return self.get_entry(self.NAMES, index, encoding)

    def names(self, encoding="cp1252"):
        return self.entries(self.NAMES, encoding)

    def set_name(self, index, text, encoding="cp1252"):
        self.set_entry(self.NAMES, index, text, encoding)

    def add_name(self, text, encoding="cp1252"):
        return self.append_entry(self.NAMES, text, encoding)

    @property
    def description_count(self):
        return self.table_len(self.DESCRIPTIONS)

    def get_description(self, index, encoding="cp1252"):
        return self.get_entry(self.DESCRIPTIONS, index, encoding)

    def descriptions(self, encoding="cp1252"):
        return self.entries(self.DESCRIPTIONS, encoding)

    def set_description(self, index, text, encoding="cp1252"):
        self.set_entry(self.DESCRIPTIONS, index, text, encoding)

    def add_description(self, text, encoding="cp1252"):
        return self.append_entry(self.DESCRIPTIONS, text, encoding)
