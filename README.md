# itempmt-python

A PSO Episode I&II (GameCube) item-modding suite in Python: edit the ItemPMT item
table, read and write the game's item names and descriptions, and rebuild the disc
— all with the standard library (plus PyInstaller/Pillow only to build the editor).

- **Editor** — `itempmt_editor.py`, a Tk window for the ItemPMT table.
- **`psomod`** — the library and command line: PRS, the `.pr2`/`.pr3` text files,
  the ItemPMT model, GameCube disc images, and applying a whole mod.

The disc logic is vendored from [gcrpy](https://github.com/choogiesaur/pso-utils)
(MIT, same author).

## The editor

```
python itempmt_editor.py ItemPMT.prs
```

Double-click a value to edit it; **Add item**, **Add row**, **Name item**,
**Describe item** and **Edit raw hex** cover the rest. Layouts follow newserv's
`ItemParameterTable.cc`.

### Item names and descriptions
Names and descriptions aren't stored in the ItemPMT — an item's ID indexes the
game's text (names are text table 0, descriptions table 1). Put one of these next
to the file you open:

| File | What it is |
| --- | --- |
| `TextEnglish.pr2` | The game's text, from the disc. `TextFrench`, `TextGerman`, `TextSpanish`, `TextJapanese` work too. |
| `item_names.txt` | Your own name list, one per line, line 1 = item ID 0 (the old editor's format). Used ahead of any `.pr2` for names. Descriptions always come from a `.pr2`. |

A file elsewhere loads with **File > Load item names**. Each item row shows a
**Description** column; double-click it (or use **Describe item**) for a
multi-line editor. Names and descriptions you type are saved beside the file in
`<file>.names.json` and `<file>.desc.json` and override the game's; clear one to
get the game's back.

### Build a modded disc from the editor
**File > Build modded disc…** writes the ItemPMT you're editing, plus your name
and description overrides, into a copy of a game ISO — pick the source disc and an
output path and it does the rest. The source disc is never changed.

### Standalone program
```
pip install pyinstaller pillow
python build.py
```
`dist/ItemPMT Editor.exe` runs without Python. Double-click it, or drag an
ItemPMT onto it. It reads names and descriptions from the `.pr2` files next to the
file you open, and can build a modded disc from **File > Build modded disc…**.

## Modding a disc

Add an original item and get a ready-to-play disc in one step:

```
python -m psomod mod  game.iso  examples/sample_mod.json  game-modded.iso
```

This reads `ItemPMT.prs` and every `Text<Language>.pr2`/`.pr3` straight from the
disc, inserts the item, adds its name and description to each language, and writes
a new image. The original disc is never touched.

### Mod files
A mod is JSON (see `examples/sample_mod.json`):

```json
{
  "items": [
    {
      "code": "000108",
      "name": "Choogie Blade",
      "names": {"French": "Lame de Choogie"},
      "description": "Choogie's signature\nblade. Attacks 1 enemy.",
      "descriptions": {"French": "La lame fétiche de\nChoogie."},
      "fields": {"ATP min": 500, "ATP max": 600, "Max grind": 30}
    }
  ]
}
```

- `code` — the 6-hex item code (`CCSSII`: class, subclass, index). It must extend
  a class that already exists, filling any gap with copies of that class's last
  entry (as the editor's **Add item** does).
- `name` — used for every language; `names` overrides a single language.
- `description` — used for every language; `descriptions` overrides a single one.
  Use `\n` for line breaks (the game wraps long lines on its own).
- `id` — optional. By default the item gets the next free ID and its name and
  description are added to the text tables at that index, so it never collides
  with an existing item.
- `fields` — set on the new entry by their editor column names (e.g. `ATP min`,
  `Max grind`, `DFP`, `Special`).

### Other commands
```
python -m psomod names         TextEnglish.pr2     # list every item name
python -m psomod descriptions  TextEnglish.pr2     # list every item description
python -m psomod extract   game.iso  root/         # extract the whole disc
python -m psomod apply     root/  mymod.json       # patch files in a folder
python -m psomod build-iso game.iso root/  out.iso # rebuild from patched files
```

`apply` writes patched `ItemPMT.prs` and `Text*.pr2`/`.pr3`; `build-iso` puts them
back into a fresh image. Use these when you want to inspect the patched files, or
change other assets, before rebuilding.

## Library

```python
from psomod import ItemPMT, Pr2Text
from psomod.disc import GameCubeImage

text = Pr2Text.load(open("TextEnglish.pr2", "rb").read(),
                    open("TextEnglish.pr3", "rb").read())
text.set_name(148, "My Saber")                    # rename an existing item
text.set_description(148, "A blade of mine.")     # re-describe it
new_id = text.add_name("Brand New")               # add a name for a new item
pr2, pr3 = text.save()
```

| Module | What it does |
| --- | --- |
| `psomod.prs` | PRS compress / decompress |
| `psomod.crypto` | the `.pr2`/`.pr3` cipher |
| `psomod.itempmt` | the ItemPMT table: layouts, model, add-item |
| `psomod.pr2` | read/write `Text<Language>.pr2` + `.pr3` (names and descriptions) |
| `psomod.names` | item names and descriptions for display, with user overrides |
| `psomod.disc` | GameCube `.iso`/`.gcm` read and rebuild |
| `psomod.mod` | apply a mod and rebuild the disc |

## Tests
```
python -m unittest discover tests
```
Format tests always run. Tests that need the game's own files (not in this repo)
skip unless they're found — set `PSO_ROOT` to a folder of extracted disc files.
```
PSO_ROOT=/path/to/root  python -m unittest discover tests
```
