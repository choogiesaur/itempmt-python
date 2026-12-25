#!/usr/bin/env python3
"""ItemPMT editor for PSO Episode I&II on GameCube (big-endian).

Python 3.8+, standard library only.   python itempmt_editor.py [ItemPMT.prs]

Item names are read from TextEnglish.pr2 (from the game disc) or item_names.txt
placed next to the file being edited.

Structure layouts follow newserv's ItemParameterTable.cc by fuzziqersoftware.
"""
import json
import os
import struct
import sys

# ───────────────────────── PRS compression ─────────────────────────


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


# ───────────────────────── Item names ─────────────────────────
# An item's ID is its position in the game's list of item names. The list is read
# from a file next to the ItemPMT; the first of these that loads is used.

NAME_FILES = (
    "item_names.txt",  # one name per line, line 1 = ID 0 (the old editor's format)
    "TextEnglish.pr2",
    "TextFrench.pr2",
    "TextGerman.pr2",
    "TextSpanish.pr2",
    "TextJapanese.pr2",
)


def pr2_decrypt(raw):
    """Text*.pr2 -> (decompressed size, PRS data).

    A size and a key precede the body, which is XORed with PSO's subtractive
    generator (the "PC" cipher), one big-endian word at a time.
    """
    if len(raw) < 12:
        raise ValueError("Too short to be a .pr2 file")
    size, seed = struct.unpack_from(">II", raw)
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
    body = raw[8:] + bytes(-len(raw) % 4)
    out, position = bytearray(), 56
    for (word,) in struct.iter_unpack(">I", body):
        if position == 56:
            mix()
            position = 1
        out += struct.pack(">I", word ^ state[position])
        position += 1
    return size, bytes(out)


def pr2_item_names(raw, encoding="cp1252"):
    """The item names in a GameCube Text<Language>.pr2, indexed by item ID."""
    size, packed = pr2_decrypt(raw)
    data = prs_decompress(packed)
    if len(data) != size:
        raise ValueError("This is not a GameCube .pr2 text file")

    def u32(offset):
        return struct.unpack_from(">I", data, offset)[0]

    # The last word points to the list of string tables. Item names are the
    # first table, and run up to where the second one starts.
    tables = u32(len(data) - 4)
    names = []
    for ref in range(u32(tables), u32(tables + 4), 4):
        start = u32(ref)
        names.append(data[start : data.index(b"\0", start)].decode(encoding, "replace"))
    return names


class ItemNames:
    """What to call each item.

    A name the user typed (kept by item code in <file>.names.json) wins over the
    game's name, which is looked up by item ID.
    """

    def __init__(self, pmt_path=None):
        self.by_id, self.source, self.custom, self.problem = [], None, {}, None
        if not pmt_path:
            return
        if os.path.exists(pmt_path + ".names.json"):
            with open(pmt_path + ".names.json", encoding="utf-8") as f:
                self.custom = json.load(f)
        folder = os.path.dirname(os.path.abspath(pmt_path))
        present = {name.lower(): name for name in os.listdir(folder)}
        for name in NAME_FILES:
            if name.lower() in present:
                try:
                    self.load(os.path.join(folder, present[name.lower()]))
                    return
                except Exception as error:  # names are optional; try the next file
                    self.problem = "Could not read %s: %s" % (name, error)

    def load(self, path):
        """Take the game names from a .pr2 file or a one-name-per-line text file."""
        with open(path, "rb") as f:
            raw = f.read()
        if path.lower().endswith(".pr2"):
            japanese = "japanese" in os.path.basename(path).lower()
            names = pr2_item_names(raw, "cp932" if japanese else "cp1252")
        else:
            names = raw.decode("utf-8-sig", "replace").splitlines()
        if not names:
            raise ValueError("No item names in this file")
        self.by_id, self.source = names, os.path.basename(path)

    def get(self, code, item_id):
        if code in self.custom:
            return self.custom[code]
        return self.by_id[item_id] if item_id < len(self.by_id) else ""

    def set(self, code, name):
        """Override a name. A blank one goes back to the game's name."""
        if name:
            self.custom[code] = name
        else:
            self.custom.pop(code, None)

    def save(self, pmt_path):
        target = pmt_path + ".names.json"
        if self.custom or os.path.exists(target):
            with open(target, "w", encoding="utf-8") as f:
                json.dump(self.custom, f, indent=1, sort_keys=True)

    def describe(self):
        if self.source:
            text = "%d item names from %s" % (len(self.by_id), self.source)
        else:
            text = "No item names: put TextEnglish.pr2 or item_names.txt next to the file"
        return text + (". " + self.problem if self.problem else "")


# ───────────────────────── Field layouts ─────────────────────────
# (name, offset, type).  Types: u8 s8 u16 s16 u32 s32 f32, x8/x16/x32 (shown in
# hex), code (3-byte item code).


def seq(start, kind, *names):
    step = {
        "u8": 1,
        "s8": 1,
        "x8": 1,
        "u16": 2,
        "s16": 2,
        "x16": 2,
        "u32": 4,
        "s32": 4,
        "f32": 4,
        "x32": 4,
        "code": 3,
    }[kind]
    return [(name, start + i * step, kind) for i, name in enumerate(names)]


BASE = [("ID", 0, "u32"), ("Model", 4, "u16"), ("Texture", 6, "u16")]

WEAPON = (
    BASE
    + seq(0x08, "x16", "Class flags")
    + seq(0x0A, "u16", "ATP min", "ATP max", "ATP req", "MST req", "ATA req", "MST")
    + seq(0x16, "u8", "Max grind", "Photon", "Special", "ATA", "Stat boost", "Projectile")
    + seq(0x1C, "s8", "Trail1 X", "Trail1 Y", "Trail2 X", "Trail2 Y", "Photon color")
    + seq(
        0x21,
        "u8",
        "No-fog node 1",
        "No-fog node 2",
        "No-fog node 3",
        "Unknown a4",
        "Unknown a5",
        "Tech boost",
    )
    + [("Behavior flags", 0x27, "x8")]
)

ARMOR = (
    BASE
    + seq(0x08, "u16", "DFP", "EVP")
    + seq(0x0C, "u8", "Block particle", "Block effect")
    + [("Class flags", 0x0E, "x16")]
    + seq(
        0x10,
        "u8",
        "Req level",
        "EFR",
        "ETH",
        "EIC",
        "EDK",
        "ELT",
        "DFP range",
        "EVP range",
        "Stat boost",
        "Tech boost",
    )
    + [("Flags type", 0x1A, "u8"), ("Unknown a4", 0x1B, "u8")]
)

UNIT = BASE + [("Stat", 8, "x16"), ("Amount", 10, "u16"), ("Modifier amount", 12, "s16")]

MAG = (
    BASE
    + [("Feed table", 8, "u16")]
    + seq(
        0x0A,
        "u8",
        "Photon blast",
        "Activation",
        "On PB full",
        "On low HP",
        "On death",
        "On boss",
        "PB full flag",
        "Low HP flag",
        "Death flag",
        "Boss flag",
    )
    + [("Class flags", 0x14, "x16")]
)

TOOL = BASE + [
    ("Amount", 8, "u16"),
    ("Tech", 10, "u16"),
    ("Cost", 12, "s32"),
    ("Item flags", 16, "x32"),
]

HELP = {
    "Class flags": "Bits: 01 HU, 02 RA, 04 FO, 08 human, 10 android, 20 newman, 40 male, 80 female",
    "Behavior flags": "Bits: 01 no combos, 02 rumble on attack, 04 rumble on special, 08 no attributes",
    "Flags type": "01 dynamic bonuses, 02 particles (armor), 03 models on both feet (shield)",
    "Stat": "0 ATP 1 MST 2 ATA 3 EVP 4 HP 5 TP 6 DFP 7 LCK 8 all, 9-D resists, F/10/11 HP/TP/PB regen, 12 tech level, 13 speed",
    "Item flags": "01 usable, 02 droppable, 04 mag food, 08 android, 10 Pioneer 2, 20 boss, 40 challenge, 80 rare",
    "Stars": "Stored in the shared star table and looked up by ID",
}

# ───────────────────────── File model ─────────────────────────

ROOT_NAMES = (
    "weapon armor unit tool mag weapon_kind photon_color weapon_range weapon_sale "
    "other_sale mag_feed stars special weapon_effect stat_boost shield_effect "
    "tech_level combination sound_remap tech_boost unwrap unsealable ranged_special"
).split()

FIRST_STAR_ID = 0x94


class Row:
    def __init__(self, label, offset, fields, code=None):
        self.label, self.offset, self.fields, self.code = label, offset, fields, code


class Table:
    def __init__(self, name, rows, stride, grow=None):
        self.name, self.rows, self.stride = name, rows, stride
        self.grow = grow or []  # [(group label, ArrayRef position, code function)]


class ItemPMT:
    def __init__(self, raw, compressed=None):
        if compressed is None:
            compressed = not self._looks_like_rel(raw)
        self.data = bytearray(prs_decompress(raw) if compressed else raw)
        if not self._looks_like_rel(self.data):
            raise ValueError("This is not a GameCube (big-endian) ItemPMT for Episode I&II")
        self._parse_footer()
        for name in ("weapon", "armor", "unit", "tool", "mag"):
            if not 0 < self.root[name] < len(self.data):
                raise ValueError("Bad %s table pointer; unsupported PSO version?" % name)

    @staticmethod
    def _looks_like_rel(d):
        if len(d) < 0x100 or len(d) % 4:
            return False
        rel, count = struct.unpack_from(">II", d, len(d) - 0x20)
        root = struct.unpack_from(">I", d, len(d) - 0x10)[0]
        return 0 < root <= rel - 0x5C and rel + count * 2 <= len(d) - 0x20

    def _parse_footer(self):
        d = self.data
        self.reloc_at, count = struct.unpack_from(">II", d, len(d) - 0x20)
        root_at = struct.unpack_from(">I", d, len(d) - 0x10)[0]
        self.root_at = root_at
        self.root = dict(zip(ROOT_NAMES, struct.unpack_from(">23I", d, root_at)))
        self.relocs, position = [], 0
        for word in struct.unpack_from(">%dH" % count, d, self.reloc_at):
            position += word * 4
            self.relocs.append(position)
        self.bounds = sorted(
            {self.u32(p) for p in self.relocs} | {root_at, self.reloc_at, len(d) - 0x20}
        )

    def u32(self, offset):
        return struct.unpack_from(">I", self.data, offset)[0]

    def gap(self, start, stride):
        """Entries in an uncounted array: the space up to the next pointed-to data."""
        end = next((b for b in self.bounds if b > start), start)
        return (end - start) // stride

    # ── values ──
    def read(self, offset, kind):
        if kind == "code":
            return bytes(self.data[offset : offset + 3]).hex().upper()
        fmt = {
            "u8": "B",
            "x8": "B",
            "s8": "b",
            "u16": "H",
            "x16": "H",
            "s16": "h",
            "u32": "I",
            "x32": "I",
            "s32": "i",
            "f32": "f",
        }[kind]
        value = struct.unpack_from(">" + fmt, self.data, offset)[0]
        if kind[0] == "x":
            return "0x%0*X" % (int(kind[1:]) // 4, value)
        return "%.9g" % value if kind == "f32" else str(value)

    def write(self, offset, kind, text):
        text = str(text).strip()
        if kind == "code":
            new = parse_code(text)
        elif kind == "f32":
            new = struct.pack(">f", float(text))
        else:
            fmt = {
                "u8": "B",
                "x8": "B",
                "s8": "b",
                "u16": "H",
                "x16": "H",
                "s16": "h",
                "u32": "I",
                "x32": "I",
                "s32": "i",
            }[kind]
            base = 16 if text.lower().lstrip("-").startswith("0x") else 10
            try:
                new = struct.pack(">" + fmt, int(text, base))
            except struct.error:
                raise ValueError("%s is out of range for %s" % (text, kind))
        self.data[offset : offset + len(new)] = new

    def star_offset(self, item_offset):
        index = self.u32(item_offset) - FIRST_STAR_ID
        start = self.root["stars"]
        return start + index if 0 <= index < self.gap(start, 1) else None

    # ── growing counted arrays ──
    def grow(self, ref_at, stride, new_count, template):
        """Extend the array described by the (count, offset) pair at ref_at.

        The array moves to the end of the data area and the REL relocation
        table is rebuilt after it. Nothing else changes position.
        """
        count, start = self.u32(ref_at), self.u32(ref_at + 4)
        if new_count <= count:
            raise ValueError("That entry already exists")
        old = bytes(self.data[start : start + count * stride])
        end = start + len(old)
        body = self.data[: self.reloc_at]
        # Reuse the space if this array is one we already moved to the end.
        if (
            start > self.root_at + 0x5C
            and 0 <= self.reloc_at - end < 0x20
            and not any(start < b < self.reloc_at for b in self.bounds)
        ):
            del body[start:]
        body += bytes(-len(body) % 4)
        new_start = len(body)
        body += old + template * (new_count - count)
        struct.pack_into(">II", body, ref_at, new_count, new_start)

        relocs = sorted(set(self.relocs) | {ref_at + 4})
        words, last = [], 0
        for position in relocs:
            words.append((position - last) // 4)
            last = position
        if max(words) > 0xFFFF:
            raise ValueError("Relocation gap is too large")
        body += bytes(-len(body) % 0x20)
        footer = bytearray(self.data[-0x20:])
        struct.pack_into(">II", footer, 0, len(body), len(relocs))
        body += struct.pack(">%dH" % len(words), *words)
        body += bytes(-len(body) % 0x20)
        self.data = body + footer
        self._parse_footer()

    def add_item(self, table, code_text, new_id=""):
        """Create entry `code_text`, copying the class's last entry."""
        code = parse_code(code_text)
        for _, ref_at, make_code in table.grow:
            for index in range(256):
                if bytes.fromhex(make_code(index)) == code:
                    count, start = self.u32(ref_at), self.u32(ref_at + 4)
                    if not count:
                        raise ValueError("That class is empty, so there is no entry to copy")
                    template = bytearray(
                        self.data[start + (count - 1) * table.stride : start + count * table.stride]
                    )
                    if new_id:
                        struct.pack_into(">I", template, 0, int(new_id, 0))
                    self.grow(ref_at, table.stride, index + 1, bytes(template))
                    return
        raise ValueError("%s does not belong to an existing class on this tab" % code.hex().upper())

    # ── table descriptions (rebuilt after any change in size) ──
    def tables(self):
        r, result = self.root, []

        def counted(name, groups, stride, fields, code=None, label="#%d"):
            rows, grow = [], []
            for group, ref_at, make_code in groups:
                for i in range(self.u32(ref_at)):
                    item = make_code(i) if make_code else None
                    rows.append(
                        Row(
                            item or group + label % i,
                            self.u32(ref_at + 4) + i * stride,
                            fields,
                            item,
                        )
                    )
                grow.append((group, ref_at, make_code))
            result.append(Table(name, rows, stride, grow))

        def flat(name, start, count, stride, fields, label=lambda i: "%02X" % i):
            result.append(
                Table(
                    name, [Row(label(i), start + i * stride, fields) for i in range(count)], stride
                )
            )

        def gapped(name, key, stride, fields):
            flat(name, r[key], self.gap(r[key], stride), stride, fields)

        weapon_classes = self.gap(r["weapon"], 8)
        counted(
            "Weapon",
            [
                ("", r["weapon"] + c * 8, lambda i, c=c: "00%02X%02X" % (c, i))
                for c in range(weapon_classes)
            ],
            0x28,
            WEAPON,
        )
        counted("Armor", [("", r["armor"], lambda i: "0101%02X" % i)], 0x1C, ARMOR)
        counted("Shield", [("", r["armor"] + 8, lambda i: "0102%02X" % i)], 0x1C, ARMOR)
        counted("Unit", [("", r["unit"], lambda i: "0103%02X" % i)], 0x10, UNIT)
        counted("Mag", [("", r["mag"], lambda i: "02%02X00" % i)], 0x18, MAG)
        counted(
            "Tool",
            [
                ("", r["tool"] + c * 8, lambda i, c=c: "03%02X%02X" % (c, i))
                for c in range(self.gap(r["tool"], 8))
            ],
            0x14,
            TOOL,
        )

        flat(
            "Attack animation",
            r["weapon_kind"],
            weapon_classes,
            1,
            [("Animation", 0, "u8")],
            lambda i: "00%02X" % i,
        )
        gapped(
            "Photon color",
            "photon_color",
            0x24,
            [("Blendable", 0, "u32")]
            + seq(4, "f32", "Light A", "Light R", "Light G", "Light B")
            + seq(20, "f32", "Dark A", "Dark R", "Dark G", "Dark B"),
        )
        gapped(
            "Weapon range",
            "weapon_range",
            0x14,
            seq(0, "f32", "Horizontal", "Vertical")
            + seq(8, "u32", "H half angle", "V half angle", "Max targets"),
        )
        flat(
            "Weapon sale",
            r["weapon_sale"],
            weapon_classes,
            4,
            [("Divisor", 0, "f32")],
            lambda i: "00%02X" % i,
        )
        flat(
            "Other sale",
            r["other_sale"],
            1,
            16,
            seq(0, "f32", "Armor", "Shield", "Unit", "Mag"),
            lambda i: "Divisors",
        )

        feed = []
        for t in range(8):
            start = self.u32(r["mag_feed"] + t * 4)
            feed += [
                Row(
                    "Table %d item %d" % (t, i),
                    start + i * 8,
                    seq(0, "s8", "DEF", "POW", "DEX", "MIND", "IQ", "Synchro"),
                )
                for i in range(11)
            ]
        result.append(Table("Mag feed", feed, 8))

        gapped("Special", "special", 4, seq(0, "u16", "Type", "Amount"))
        flat(
            "Star values",
            r["stars"],
            self.gap(r["stars"], 1),
            1,
            [("Stars", 0, "u8")],
            lambda i: "ID %04X" % (i + FIRST_STAR_ID),
        )
        gapped(
            "Stat boost",
            "stat_boost",
            6,
            seq(0, "u8", "Stat 1", "Stat 2") + seq(2, "u16", "Amount 1", "Amount 2"),
        )
        gapped(
            "Tech boost",
            "tech_boost",
            0x18,
            [
                f
                for n, o in ((1, 0), (2, 8), (3, 16))
                for f in (
                    ("Tech %d" % n, o, "u8"),
                    ("Flags %d" % n, o + 1, "x8"),
                    ("Amount %d" % n, o + 4, "f32"),
                )
            ],
        )
        classes = (
            "HUmar HUnewearl HUcast RAmar RAcast RAcaseal FOmarl FOnewm "
            "FOnewearl HUcaseal FOmar RAmarl"
        ).split()
        techs = (
            "Foie Gifoie Rafoie Barta Gibarta Rabarta Zonde Gizonde Razonde Grants "
            "Deband Jellen Zalure Shifta Ryuker Resta Anti Reverser Megid"
        ).split()
        flat(
            "Tech levels",
            r["tech_level"],
            19,
            12,
            [(c, i, "u8") for i, c in enumerate(classes)],
            lambda i: techs[i],
        )
        counted(
            "Combination",
            [("", r["combination"], None)],
            0x10,
            seq(0, "code", "Used item", "Equipped item", "Result item")
            + seq(9, "u8", "Mag level", "Grind", "Level", "Class"),
        )
        gapped(
            "SFX weapon",
            "weapon_effect",
            0x20,
            seq(0, "x32", *["%s %d" % (k, n) for n in range(1, 5) for k in ("Sound", "Effect")]),
        )
        gapped("SFX shield", "shield_effect", 8, seq(0, "x32", "Sound", "Pitch"))

        # SFX hit: each entry is a sound ID plus two pointed-to remap lists.
        hits = []
        count, start = self.u32(r["sound_remap"]), self.u32(r["sound_remap"] + 4)
        for i in range(count):
            entry = start + i * 12
            by_enemy, by_class = self.u32(entry + 4), self.u32(entry + 8)
            fields = [("Sound ID", 0, "x32")]
            fields += [(c, by_class + j * 4 - entry, "x32") for j, c in enumerate(classes)]
            fields += [("Enemy %02X" % j, by_enemy + j * 4 - entry, "x32") for j in range(0x58)]
            hits.append(Row("#%d" % i, entry, fields))
        result.append(Table("SFX hit", hits, 12))

        events = r["unwrap"]
        counted(
            "Event item",
            [
                ("Event %d " % e, self.u32(events + 4) + e * 8, None)
                for e in range(self.u32(events))
            ],
            4,
            [("Item", 0, "code"), ("Probability", 3, "u8")],
        )
        counted("Unsealable", [("", r["unsealable"], None)], 4, [("Item", 0, "code")])
        counted(
            "Ranged special",
            [("", r["ranged_special"], None)],
            4,
            seq(0, "x8", "Data1[1]", "Data1[2]") + seq(2, "u8", "Weapon range", "All attacks"),
        )
        return result


def parse_code(text):
    """'00AB01', '0x00AB01' or '00 AB 01' -> 3 bytes."""
    cleaned = text.strip().replace(" ", "")
    if cleaned.lower().startswith("0x"):
        cleaned = cleaned[2:]
    try:
        value = bytes.fromhex(cleaned)
    except ValueError:
        value = b""
    if len(value) != 3:
        raise ValueError("Item codes are 6 hex digits, such as 000100")
    return value


# ───────────────────────── Window ─────────────────────────

ICON = "Rare_box_pso.png"


def resource(name):
    """A file shipped with the program, both from source and in the built .exe."""
    folder = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(folder, name)


def set_icon(window):
    """Use ICON for this window, its dialogs and the taskbar."""
    import tkinter as tk

    if sys.platform == "win32" and not getattr(sys, "frozen", False):
        # Run from source, the taskbar would otherwise show Python's icon.
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("itempmt.editor")
    try:
        source = tk.PhotoImage(master=window, file=resource(ICON))
        # Trim the transparent margin, then centre on a square so it isn't stretched.
        solid = [
            (x, y)
            for x in range(source.width())
            for y in range(source.height())
            if not int(source.tk.call(source, "transparency", "get", x, y))
        ]
        left, top = min(x for x, _ in solid), min(y for _, y in solid)
        right, bottom = max(x for x, _ in solid) + 1, max(y for _, y in solid) + 1
        side = max(right - left, bottom - top)
        icon = tk.PhotoImage(master=window, width=side, height=side)
        x, y = (side - right + left) // 2, (side - bottom + top) // 2
        icon.tk.call(icon, "copy", source, "-from", left, top, right, bottom, "-to", x, y)
        window.iconphoto(True, icon)
    except (tk.TclError, ValueError):
        pass  # a missing or unreadable icon shouldn't stop the editor


def run_gui(path=None):
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk

    class Editor(tk.Tk):
        def __init__(self):
            super().__init__()
            set_icon(self)
            self.geometry("1400x800")
            self.pmt, self.path, self.dirty = None, None, False
            self.tables, self.trees, self.undo_stack = [], [], []
            self.names = ItemNames()
            self.editor = None

            menu = tk.Menu(self)
            file_menu = tk.Menu(menu, tearoff=False)
            file_menu.add_command(label="Open…", command=self.open_dialog, accelerator="Ctrl+O")
            file_menu.add_command(label="Save", command=self.save, accelerator="Ctrl+S")
            file_menu.add_command(label="Save as…", command=self.save_as)
            file_menu.add_command(label="Load item names…", command=self.load_names)
            file_menu.add_command(label="Import name list…", command=self.import_names)
            file_menu.add_command(label="Exit", command=self.quit_checked)
            menu.add_cascade(label="File", menu=file_menu)
            self.config(menu=menu)

            bar = ttk.Frame(self, padding=4)
            bar.pack(fill="x")
            ttk.Label(bar, text="Item code").pack(side="left")
            self.code = ttk.Entry(bar, width=10)
            self.code.pack(side="left", padx=4)
            self.code.bind("<Return>", lambda e: self.go_to())
            for text, command in (
                ("Go to", self.go_to),
                ("Add item", self.add_item),
                ("Add row", self.add_row),
                ("Name item", self.name_item),
                ("Edit raw hex", self.raw_hex),
                ("Undo", self.undo),
            ):
                ttk.Button(bar, text=text, command=command).pack(side="left", padx=2)

            self.status = ttk.Label(
                self,
                anchor="w",
                padding=4,
                text="Open ItemPMT.prs to begin. Double-click a value to edit it.",
            )
            self.status.pack(side="bottom", fill="x")
            self.book = ttk.Notebook(self)
            # Two rows of tab names would not fit, so a list on the left picks the table.
            ttk.Style().layout("Plain.TNotebook.Tab", [])
            self.book.configure(style="Plain.TNotebook")
            self.picker = tk.Listbox(self, width=18, exportselection=False)
            self.picker.pack(side="left", fill="y")
            self.picker.bind("<<ListboxSelect>>", lambda e: self.show(self.picker.curselection()))
            self.book.pack(fill="both", expand=True)

            self.bind("<Control-o>", lambda e: self.open_dialog())
            self.bind("<Control-s>", lambda e: self.save())
            self.bind("<Control-z>", lambda e: self.undo())
            self.protocol("WM_DELETE_WINDOW", self.quit_checked)
            self.retitle()

        # ── files ──
        def retitle(self):
            name = os.path.basename(self.path) if self.path else "no file"
            self.title("ItemPMT editor (GameCube) - %s%s" % (name, " *" if self.dirty else ""))

        def confirm_discard(self):
            return not self.dirty or messagebox.askyesno(
                "Unsaved changes", "Discard unsaved changes?"
            )

        def quit_checked(self):
            self.commit()
            if self.confirm_discard():
                self.destroy()

        def open_dialog(self):
            self.commit()
            if self.confirm_discard():
                name = filedialog.askopenfilename(
                    filetypes=[("ItemPMT", "*.prs *.bin *.rel"), ("All files", "*.*")]
                )
                if name:
                    self.load(name)

        def load(self, name):
            try:
                with open(name, "rb") as f:
                    pmt = ItemPMT(f.read())
                pmt.tables()  # fail now, not halfway through building the window
                names = ItemNames(name)
            except Exception as error:
                messagebox.showerror("Could not open", str(error))
                return
            self.pmt, self.path, self.dirty, self.undo_stack = pmt, name, False, []
            self.names = names
            self.rebuild()
            self.retitle()
            self.status["text"] = names.describe()

        def save(self):
            self.commit()
            if not self.pmt:
                return
            try:
                data = bytes(self.pmt.data)
                if self.path.lower().endswith(".prs"):
                    self.status["text"] = "Compressing…"
                    self.update_idletasks()
                    data = prs_compress(data)
                    if prs_decompress(data) != bytes(self.pmt.data):
                        raise ValueError("Compression check failed; nothing was written")
                if os.path.exists(self.path) and not os.path.exists(self.path + ".bak"):
                    with open(self.path, "rb") as src, open(self.path + ".bak", "wb") as dst:
                        dst.write(src.read())
                with open(self.path + ".tmp", "wb") as f:
                    f.write(data)
                os.replace(self.path + ".tmp", self.path)
            except Exception as error:
                messagebox.showerror("Could not save", str(error))
                return
            self.dirty = False
            self.retitle()
            self.status["text"] = "Saved %s (%d bytes)" % (self.path, len(data))

        def save_as(self):
            if not self.pmt:
                return
            name = filedialog.asksaveasfilename(
                defaultextension=".prs",
                filetypes=[("Compressed", "*.prs"), ("Decompressed", "*.bin")],
            )
            if name:
                self.path = name
                self.save()
                self.save_names()

        # ── names ──
        def save_names(self):
            if self.path:
                self.names.save(self.path)

        def load_names(self):
            self.commit()
            if not self.pmt:
                return
            source = filedialog.askopenfilename(
                title="Game text or name list",
                filetypes=[("Item names", "*.pr2 *.txt"), ("All files", "*.*")],
            )
            if not source:
                return
            try:
                self.names.load(source)
            except Exception as error:
                messagebox.showerror("Could not load names", str(error))
                return
            self.names.problem = None
            self.refresh()
            self.status["text"] = self.names.describe()

        def import_names(self):
            if not self.pmt:
                return
            source = filedialog.askopenfilename(title="Lines of: CODE Name")
            if not source:
                return
            added = 0
            with open(source, encoding="utf-8-sig", errors="replace") as f:
                for line in f:
                    parts = line.strip().split(None, 1)
                    if len(parts) == 2:
                        try:
                            code = parse_code(parts[0].rstrip(",:=")).hex().upper()
                        except ValueError:
                            continue
                        self.names.set(code, parts[1].lstrip(",:= "))
                        added += 1
            self.save_names()
            self.rebuild()
            self.status["text"] = "Imported %d names" % added

        def name_item(self):
            table, row = self.selected()
            if row and row.code:
                current = self.item_name(row)
                name = simpledialog.askstring(
                    "Name item", "Name for %s" % row.code, initialvalue=current
                )
                if name is not None and name != current:
                    self.names.set(row.code, name)
                    self.save_names()
                    self.refresh()

        # ── grid ──
        def rebuild(self):
            current = self.picker.curselection()
            index = current[0] if current else 0
            for child in self.book.winfo_children():
                child.destroy()
            self.tables = self.pmt.tables()
            self.trees = [None] * len(self.tables)
            self.picker.delete(0, "end")
            for table in self.tables:
                self.book.add(ttk.Frame(self.book), text=table.name)
                self.picker.insert("end", table.name)
            self.show((index,))

        def columns(self, table):
            names = [f[0] for f in table.rows[0].fields] if table.rows else []
            if table.rows and table.rows[0].code and names[0] == "ID":
                names = ["Name"] + names + ["Stars"]
            return names

        def item_name(self, row):
            # Every table with named items starts with the item's ID.
            return self.names.get(row.code, self.pmt.u32(row.offset))

        def values(self, table, row):
            out = [self.pmt.read(row.offset + off, kind) for _, off, kind in row.fields]
            if row.code and row.fields[0][0] == "ID":
                star = self.pmt.star_offset(row.offset)
                out = (
                    [self.item_name(row)]
                    + out
                    + ["-" if star is None else self.pmt.read(star, "u8")]
                )
            return out

        def show(self, selection):
            if not selection or not self.tables:
                return
            self.commit()
            index = selection[0]
            self.picker.selection_clear(0, "end")
            self.picker.selection_set(index)
            self.book.select(index)
            if self.trees[index] is None:
                self.trees[index] = self.make_tree(
                    self.book.winfo_children()[index], self.tables[index]
                )

        def make_tree(self, frame, table):
            columns = self.columns(table)
            tree = ttk.Treeview(frame, columns=columns, selectmode="browse")
            tree.heading("#0", text="Code / entry")
            tree.column("#0", width=130, stretch=False)
            for name in columns:
                tree.heading(
                    name, text=name, command=lambda n=name: self.status.config(text=HELP.get(n, n))
                )
                tree.column(
                    name,
                    width=160 if name == "Name" else max(70, len(name) * 9),
                    stretch=False,
                    anchor="w",
                )
            y = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
            x = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
            tree.configure(yscrollcommand=y.set, xscrollcommand=x.set)
            y.pack(side="right", fill="y")
            x.pack(side="bottom", fill="x")
            tree.pack(fill="both", expand=True)
            for i, row in enumerate(table.rows):
                tree.insert("", "end", iid=str(i), text=row.label, values=self.values(table, row))
            tree.bind("<Double-1>", self.begin_edit)
            for event in ("<MouseWheel>", "<Button-4>", "<Button-5>", "<Button-1>"):
                tree.bind(event, lambda e: self.commit(), add="+")
            return tree

        def refresh(self):
            for table, tree in zip(self.tables, self.trees):
                if tree:
                    for i, row in enumerate(table.rows):
                        tree.item(str(i), values=self.values(table, row))

        def selected(self):
            current = self.picker.curselection()
            if not current or self.trees[current[0]] is None:
                return None, None
            table, tree = self.tables[current[0]], self.trees[current[0]]
            focus = tree.selection()
            return table, table.rows[int(focus[0])] if focus else None

        # ── editing ──
        def change(self, action):
            """Run an edit with undo support. Returns True if it succeeded."""
            before = bytes(self.pmt.data)
            try:
                action()
            except Exception as error:
                messagebox.showerror("Not changed", str(error))
                return False
            if bytes(self.pmt.data) != before:
                self.undo_stack = self.undo_stack[-99:] + [before]
                self.dirty = True
                self.retitle()
            return True

        def begin_edit(self, event):
            self.commit()
            tree = event.widget
            item, column = tree.identify_row(event.y), tree.identify_column(event.x)
            if not item or column == "#0":
                return
            table, _ = self.selected()
            row, name = table.rows[int(item)], tree["columns"][int(column[1:]) - 1]
            box = tree.bbox(item, column)
            if not box:
                return
            entry = ttk.Entry(tree)
            entry.insert(0, tree.set(item, name))
            entry.select_range(0, "end")
            entry.place(x=box[0], y=box[1], width=max(box[2], 90), height=box[3])
            entry.focus_set()
            self.status["text"] = HELP.get(name, name)
            self.editor = (entry, tree, row, name, entry.get())
            entry.bind("<Return>", lambda e: self.commit())
            entry.bind("<FocusOut>", lambda e: self.commit())
            entry.bind("<Escape>", lambda e: self.commit(cancel=True))

        def commit(self, cancel=False):
            if not self.editor:
                return
            entry, tree, row, name, original = self.editor
            self.editor = None
            if not entry.winfo_exists():
                return
            text = entry.get()
            entry.destroy()
            if cancel or text == original:
                return
            if name == "Name":
                self.names.set(row.code, text)
                self.save_names()
            elif name == "Stars":
                star = self.pmt.star_offset(row.offset)
                if star is None:
                    messagebox.showinfo("No star entry", "This ID is outside the star table.")
                else:
                    self.change(lambda: self.pmt.write(star, "u8", text))
            else:
                offset, kind = next((o, k) for n, o, k in row.fields if n == name)
                self.change(lambda: self.pmt.write(row.offset + offset, kind, text))
            self.refresh()

        def undo(self):
            self.commit(cancel=True)
            if self.undo_stack:
                self.pmt.data = bytearray(self.undo_stack.pop())
                self.pmt._parse_footer()
                self.dirty = True
                self.rebuild()
                self.retitle()

        def reveal(self, index, row_number):
            self.show((index,))
            tree = self.trees[index]
            tree.selection_set(str(row_number))
            tree.focus(str(row_number))
            tree.see(str(row_number))

        def go_to(self):
            if not self.pmt:
                return
            try:
                code = parse_code(self.code.get()).hex().upper()
            except ValueError as error:
                messagebox.showerror("Item code", str(error))
                return
            for t, table in enumerate(self.tables):
                for i, row in enumerate(table.rows):
                    if row.code == code:
                        return self.reveal(t, i)
            self.status["text"] = "%s is not in this file. Choose its table, then Add item." % code

        def add_item(self):
            self.commit()
            table, _ = self.selected()
            if not table or not table.grow or not table.grow[0][2]:
                self.status["text"] = "Add item works on Weapon, Armor, Shield, Unit, Mag and Tool."
                return
            code = simpledialog.askstring(
                "Add item",
                "New item code. Any gap before it is filled with copies\n"
                "of the last entry in that class.",
                initialvalue=self.code.get(),
            )
            if not code:
                return
            new_id = simpledialog.askstring(
                "Item ID",
                "ID for the new entries (sets name and stars).\n"
                "Leave blank to copy the last entry's ID.",
            )
            if new_id is None:
                return
            if self.change(lambda: self.pmt.add_item(table, code, new_id.strip())):
                self.rebuild()
                self.code.delete(0, "end")
                self.code.insert(0, code)
                self.go_to()

        def add_row(self):
            self.commit()
            table, row = self.selected()
            if not table or not table.grow or table.grow[0][2]:
                self.status["text"] = (
                    "Add row works on Combination, Event item, " "Unsealable and Ranged special."
                )
                return
            group = table.grow[0]
            if len(table.grow) > 1:
                number = simpledialog.askinteger(
                    "Add row", "Event number", minvalue=0, maxvalue=len(table.grow) - 1
                )
                if number is None:
                    return
                group = table.grow[number]
            ref_at = group[1]
            count, start = self.pmt.u32(ref_at), self.pmt.u32(ref_at + 4)
            template = (
                bytes(
                    self.pmt.data[start + (count - 1) * table.stride : start + count * table.stride]
                )
                if count
                else bytes(table.stride)
            )
            if self.change(lambda: self.pmt.grow(ref_at, table.stride, count + 1, template)):
                self.rebuild()

        def raw_hex(self):
            self.commit()
            table, row = self.selected()
            if not row:
                return
            old = self.pmt.data[row.offset : row.offset + table.stride].hex().upper()
            text = simpledialog.askstring(
                "Raw hex",
                "%s: %d bytes, big-endian" % (row.label, table.stride),
                initialvalue=" ".join(old[i : i + 8] for i in range(0, len(old), 8)),
            )
            if text is None:
                return

            def apply():
                new = bytes.fromhex(text.replace(" ", ""))
                if len(new) != table.stride:
                    raise ValueError("Enter exactly %d bytes" % table.stride)
                if table.name == "SFX hit" and new[4:] != bytes.fromhex(old)[4:]:
                    raise ValueError("The last 8 bytes are pointers and cannot be changed")
                self.pmt.data[row.offset : row.offset + table.stride] = new

            if self.change(apply):
                self.refresh()

    app = Editor()
    if path:
        app.load(path)
    app.mainloop()


if __name__ == "__main__":
    run_gui(sys.argv[1] if len(sys.argv) > 1 else None)
