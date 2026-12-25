# itempmt-python
PsoGC ItemPMT editor in Python

```
python itempmt_editor.py ItemPMT.prs
```

## Item names
Item names aren't stored in the ItemPMT. Put one of these next to the file you open:

| File | What it is |
| --- | --- |
| `TextEnglish.pr2` | The game's text, from the disc. `TextFrench`, `TextGerman`, `TextSpanish` and `TextJapanese` work too. |
| `item_names.txt` | Your own list, one name per line, line 1 = item ID 0 (the old ItemPMT editor's format). Used ahead of any `.pr2`. |

A file somewhere else can be loaded with **File > Load item names**.

Names you type into the editor are saved in `<file>.names.json` and override the game's names. Clear a name to get the game's back. The game files are only read, never changed.

## Standalone program
To build a double-clickable program that doesn't need Python installed:

```
pip install pyinstaller pillow
python build.py
```

The result is `dist/ItemPMT Editor.exe` on Windows. Double-click it, or drag an ItemPMT onto it to open that file. It reads item names from next to the file you open, not from next to the program.
