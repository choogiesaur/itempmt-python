"""The ItemPMT table: layouts, the REL file model, growing counted arrays,
and item-code parsing. Moved out of the editor so tools share one model.
"""
import struct

from .prs import prs_decompress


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
