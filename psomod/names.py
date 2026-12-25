"""Item text for the editor: the game's names and descriptions read by item ID,
with the user's per-item overrides on top.

An item's ID is its position in the game's text tables (Text<Language>.pr2):
table 0 is names, table 1 descriptions. Overrides the user types are kept by item
code in a sidecar JSON (``<file>.names.json`` / ``<file>.desc.json``) and win over
the game's text. The first readable file in :data:`NAME_FILES` beside the ItemPMT
supplies the game text.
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


def _encoding_for(path):
    return "cp932" if "japanese" in os.path.basename(path).lower() else "cp1252"


def pr2_item_names(raw, encoding="cp1252"):
    """The item names in a GameCube Text<Language>.pr2, indexed by item ID."""
    return Pr2Text.load(raw).names(encoding)


def pr2_item_descriptions(raw, encoding="cp1252"):
    """The item descriptions in a GameCube Text<Language>.pr2, indexed by item ID."""
    return Pr2Text.load(raw).descriptions(encoding)


class _TextOverrides:
    """Base: game text read by item ID, plus per-code overrides in a sidecar.

    Subclasses set :attr:`SIDECAR` and :attr:`SOURCES` and implement :meth:`load`
    and :meth:`describe`.
    """

    SIDECAR = ""
    SOURCES = ()

    def __init__(self, pmt_path=None):
        self.by_id, self.source, self.custom, self.problem = [], None, {}, None
        if not pmt_path:
            return
        if os.path.exists(pmt_path + self.SIDECAR):
            with open(pmt_path + self.SIDECAR, encoding="utf-8") as f:
                self.custom = json.load(f)
        folder = os.path.dirname(os.path.abspath(pmt_path))
        present = {name.lower(): name for name in os.listdir(folder)}
        for name in self.SOURCES:
            if name.lower() in present:
                try:
                    self.load(os.path.join(folder, present[name.lower()]))
                    return
                except Exception as error:  # text is optional; try the next file
                    self.problem = "Could not read %s: %s" % (name, error)

    def load(self, path):
        raise NotImplementedError

    def get(self, code, item_id):
        if code in self.custom:
            return self.custom[code]
        return self.by_id[item_id] if item_id < len(self.by_id) else ""

    def set(self, code, value):
        """Override text for an item. A blank value reverts to the game's text."""
        if value:
            self.custom[code] = value
        else:
            self.custom.pop(code, None)

    def save(self, pmt_path):
        target = pmt_path + self.SIDECAR
        if self.custom or os.path.exists(target):
            with open(target, "w", encoding="utf-8") as f:
                json.dump(self.custom, f, indent=1, sort_keys=True)

    def describe(self):
        raise NotImplementedError


class ItemNames(_TextOverrides):
    """What to call each item, for display in the editor."""

    SIDECAR = ".names.json"
    SOURCES = NAME_FILES

    def load(self, path):
        """Take the game names from a .pr2 file or a one-name-per-line text file."""
        with open(path, "rb") as f:
            raw = f.read()
        if path.lower().endswith(".pr2"):
            names = Pr2Text.load(raw).names(_encoding_for(path))
        else:
            names = raw.decode("utf-8-sig", "replace").splitlines()
        if not names:
            raise ValueError("No item names in this file")
        self.by_id, self.source = names, os.path.basename(path)

    def describe(self):
        if self.source:
            text = "%d item names from %s" % (len(self.by_id), self.source)
        else:
            text = "No item names: put TextEnglish.pr2 or item_names.txt next to the file"
        return text + (". " + self.problem if self.problem else "")


class ItemDescriptions(_TextOverrides):
    """Each item's description, for display and editing in the editor."""

    SIDECAR = ".desc.json"
    # Only the .pr2 files carry descriptions; item_names.txt has names only.
    SOURCES = tuple(n for n in NAME_FILES if n.lower().endswith(".pr2"))

    def load(self, path):
        with open(path, "rb") as f:
            raw = f.read()
        descs = Pr2Text.load(raw).descriptions(_encoding_for(path))
        if not descs:
            raise ValueError("No item descriptions in this file")
        self.by_id, self.source = descs, os.path.basename(path)

    def describe(self):
        if self.source:
            text = "%d descriptions from %s" % (len(self.by_id), self.source)
        else:
            text = "No descriptions: put a Text<Language>.pr2 next to the file to edit them"
        return text + (". " + self.problem if self.problem else "")
