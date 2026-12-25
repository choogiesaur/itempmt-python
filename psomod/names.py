"""Item names: the game's names read by ID, with the user's overrides on top.

An item's ID is its position in the game's name list (Text<Language>.pr2). Names
the user types are kept by item code in ``<file>.names.json`` and win over the
game's. The first readable file in :data:`NAME_FILES` beside the ItemPMT is used.
"""
import json
import os

from .pr2 import Pr2Text

NAME_FILES = (
    "item_names.txt",  # one name per line, line 1 = ID 0 (the old editor's format)
    "TextEnglish.pr2",
    "TextFrench.pr2",
    "TextGerman.pr2",
    "TextSpanish.pr2",
    "TextJapanese.pr2",
)


def pr2_item_names(raw, encoding="cp1252"):
    """The item names in a GameCube Text<Language>.pr2, indexed by item ID."""
    return Pr2Text.load(raw).names(encoding)


class ItemNames:
    """What to call each item, for display in the editor."""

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
            names = Pr2Text.load(raw).names("cp932" if japanese else "cp1252")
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
