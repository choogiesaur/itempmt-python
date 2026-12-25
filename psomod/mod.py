"""Apply a mod to a set of PSO files and rebuild the disc.

A mod is plain data (readable from JSON) describing new items and tweaks:

    {
      "items": [
        {
          "code": "00A300",
          "name": "Choogie's Blade",
          "names": {"French": "Lame de Choogie"},
          "fields": {"ATP min": 500, "ATP max": 600, "Max grind": 30}
        }
      ]
    }

``code`` is the 6-hex item code and places the entry in its class. ``name`` is
used for every language unless ``names`` overrides one. ``id`` is optional; by
default the item takes the next free ID, and its name is added to the text table
at that index. ``fields`` are set on the new entry by their editor column names.

The suite applies a mod to a folder of extracted disc files (a "root"), then
rebuilds an .iso/.gcm from an original image plus the patched files.
"""
import json
import os
import struct

from .itempmt import ItemPMT, parse_code
from .pr2 import Pr2Text
from .prs import prs_compress

LANGUAGES = ("English", "French", "German", "Spanish", "Japanese")


def load_mod(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _find_row(pmt, code):
    for table in pmt.tables():
        for row in table.rows:
            if row.code == code:
                return table, row
    return None, None


def _apply_fields(pmt, code, fields):
    """Set named editor columns on the item with ``code``."""
    table, row = _find_row(pmt, code)
    if not row:
        raise ValueError("Item %s is not in the table after insertion" % code)
    for name, value in fields.items():
        match = next(((off, kind) for n, off, kind in row.fields if n == name), None)
        if match is None:
            raise ValueError("Item %s has no field %r" % (code, name))
        offset, kind = match
        pmt.write(row.offset + offset, kind, value)


def _max_item_id(pmt):
    """The highest ID in the named item tables (Weapon/Armor/.../Tool)."""
    ids = [
        pmt.u32(row.offset)
        for table in pmt.tables()
        for row in table.rows
        if row.fields and row.fields[0][0] == "ID"
    ]
    return max(ids) if ids else -1


def apply_to_pmt(pmt, mod):
    """Insert the mod's items into an open ItemPMT. Returns {code: id}.

    An item with no ``id`` is given the next free one so it does not collide with
    an existing item's name; copying the class's last entry would reuse its ID.
    """
    next_id = _max_item_id(pmt) + 1
    ids = {}
    for item in mod.get("items", []):
        code = parse_code(item["code"]).hex().upper()
        new_id = item.get("id")
        if new_id is None:
            new_id = next_id
            next_id += 1
        pmt.add_item(_table_for(pmt, code), code, str(new_id))
        _, row = _find_row(pmt, code)
        ids[code] = pmt.u32(row.offset)
        if item.get("fields"):
            _apply_fields(pmt, code, item["fields"])
    return ids


def _table_for(pmt, code):
    """The editor table whose Add-item rule accepts ``code``."""
    want = parse_code(code)
    for table in pmt.tables():
        for _, ref_at, make_code in table.grow:
            if make_code:
                for index in range(256):
                    if bytes.fromhex(make_code(index)) == want:
                        return table
    raise ValueError("No class on any tab accepts item %s" % code.upper())


def _set_name_at(text, item_id, name, encoding):
    """Make text[item_id] == name, growing the table (blank-filled) if needed."""
    while text.name_count <= item_id:
        text.add_name("", encoding)
    text.set_name(item_id, name, encoding)


def apply_to_text(pr2_path, pr3_path, out_pr2, out_pr3, names_by_id, encoding):
    """Write names_by_id into a Text*.pr2/.pr3 pair."""
    text = Pr2Text.load(open(pr2_path, "rb").read(), open(pr3_path, "rb").read())
    for item_id, name in names_by_id.items():
        _set_name_at(text, item_id, name, encoding)
    pr2_bytes, pr3_bytes = text.save()
    with open(out_pr2, "wb") as f:
        f.write(pr2_bytes)
    with open(out_pr3, "wb") as f:
        f.write(pr3_bytes)


def apply_to_root(root_dir, mod, out_dir=None, languages=LANGUAGES):
    """Apply a mod to a folder of extracted disc files.

    Patches ItemPMT.prs and each Text<Language>.pr2/.pr3 present. Writes to
    ``out_dir`` (default: in place). Returns the list of files that changed.
    """
    out_dir = out_dir or root_dir
    os.makedirs(out_dir, exist_ok=True)

    def path(name):
        return os.path.join(root_dir, name)

    pmt = ItemPMT(open(path("ItemPMT.prs"), "rb").read())
    ids = apply_to_pmt(pmt, mod)
    out_pmt = os.path.join(out_dir, "ItemPMT.prs")
    with open(out_pmt, "wb") as f:
        f.write(prs_compress(bytes(pmt.data)))
    changed = [out_pmt]

    for language in languages:
        pr2, pr3 = path("Text%s.pr2" % language), path("Text%s.pr3" % language)
        if not (os.path.exists(pr2) and os.path.exists(pr3)):
            continue
        encoding = "cp932" if language == "Japanese" else "cp1252"
        names_by_id = {}
        for item in mod.get("items", []):
            code = parse_code(item["code"]).hex().upper()
            name = item.get("names", {}).get(language, item.get("name"))
            if name:
                names_by_id[ids[code]] = name
        if not names_by_id:
            continue
        o2 = os.path.join(out_dir, "Text%s.pr2" % language)
        o3 = os.path.join(out_dir, "Text%s.pr3" % language)
        apply_to_text(pr2, pr3, o2, o3, names_by_id, encoding)
        changed += [o2, o3]
    return changed


def rebuild_iso(src_iso, out_iso, patched, progress=None):
    """Rebuild an image from ``src_iso`` with ``patched`` = {disc_name: path}.

    ``disc_name`` is matched against each disc file's base name (e.g.
    "ItemPMT.prs"). Files may grow; the whole image is relaid out.
    """
    from .disc import GameCubeImage

    image = GameCubeImage(src_iso)
    by_name = {}
    for entry in image.files():
        by_name.setdefault(os.path.basename(entry.path), entry.index)
    replacements = {}
    for name, local in patched.items():
        if name not in by_name:
            raise ValueError("%s is not a file on this disc" % name)
        replacements[by_name[name]] = local
    image.repack(out_iso, replacements=replacements, progress=progress)
    return replacements
