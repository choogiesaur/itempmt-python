#!/usr/bin/env python3
"""ItemPMT editor for PSO Episode I&II on GameCube (big-endian).

Python 3.8+, standard library only.   python itempmt_editor.py [ItemPMT.prs]

Item names are read from TextEnglish.pr2 (from the game disc) or item_names.txt
placed next to the file being edited.

The file formats live in the psomod package; this module is only the Tk window.
Structure layouts follow newserv's ItemParameterTable.cc by fuzziqersoftware.
"""
import os
import sys

from psomod import (
    ItemDescriptions,
    ItemNames,
    ItemPMT,
    parse_code,
    prs_compress,
    prs_decompress,
)
from psomod.itempmt import HELP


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
            self.descs = ItemDescriptions()
            self.editor = None

            menu = tk.Menu(self)
            file_menu = tk.Menu(menu, tearoff=False)
            file_menu.add_command(label="Open…", command=self.open_dialog, accelerator="Ctrl+O")
            file_menu.add_command(label="Save", command=self.save, accelerator="Ctrl+S")
            file_menu.add_command(label="Save as…", command=self.save_as)
            file_menu.add_command(label="Load item names…", command=self.load_names)
            file_menu.add_command(label="Import name list…", command=self.import_names)
            file_menu.add_separator()
            file_menu.add_command(label="Build modded disc…", command=self.build_disc)
            file_menu.add_separator()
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
                ("Describe item", self.describe_item),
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
                descs = ItemDescriptions(name)
            except Exception as error:
                messagebox.showerror("Could not open", str(error))
                return
            self.pmt, self.path, self.dirty, self.undo_stack = pmt, name, False, []
            self.names, self.descs = names, descs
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
                self.save_descs()

        # ── names ──
        def save_names(self):
            if self.path:
                self.names.save(self.path)

        def save_descs(self):
            if self.path:
                self.descs.save(self.path)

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

        def describe_item(self):
            table, row = self.selected()
            if row and row.code:
                self.edit_description(row)
            else:
                self.status["text"] = "Select a named item first, then Describe item."

        def edit_description(self, row):
            """Pop up a multi-line editor for the item's description."""
            item_id = self.pmt.u32(row.offset)
            current = self.item_desc(row)
            top = tk.Toplevel(self)
            top.title("Description for %s" % row.code)
            top.transient(self)
            set_icon(top)
            ttk.Label(
                top,
                justify="left",
                padding=(10, 8, 10, 4),
                text="Item %s (id %d). Press Enter for a line break; the game wraps\n"
                "long lines on its own, so keep each line short." % (row.code, item_id),
            ).pack(anchor="w")
            text = tk.Text(top, width=46, height=8, wrap="word")
            text.insert("1.0", current)
            text.pack(fill="both", expand=True, padx=10)
            text.focus_set()
            bar = ttk.Frame(top, padding=8)
            bar.pack(fill="x")

            def apply_desc():
                new = text.get("1.0", "end-1c")
                if new != current:
                    self.names_dirty_note()
                    self.descs.set(row.code, new)
                    self.save_descs()
                    self.refresh()
                top.destroy()

            ttk.Button(bar, text="Save", command=apply_desc).pack(side="right")
            ttk.Button(bar, text="Cancel", command=top.destroy).pack(side="right", padx=4)
            ttk.Button(
                bar, text="Reset to game text",
                command=lambda: (text.delete("1.0", "end"),
                                 text.insert("1.0", self.descs.by_id[item_id]
                                             if item_id < len(self.descs.by_id) else "")),
            ).pack(side="left")
            top.bind("<Escape>", lambda e: top.destroy())
            top.bind("<Control-Return>", lambda e: apply_desc())
            top.grab_set()

        def names_dirty_note(self):
            self.status["text"] = (
                "Name/description overrides are saved beside the file; "
                "use File ▸ Build modded disc to write them into a game ISO."
            )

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
                names = ["Name"] + names + ["Stars", "Description"]
            return names

        def item_name(self, row):
            # Every table with named items starts with the item's ID.
            return self.names.get(row.code, self.pmt.u32(row.offset))

        def item_desc(self, row):
            return self.descs.get(row.code, self.pmt.u32(row.offset))

        def desc_preview(self, row):
            text = " ".join(self.item_desc(row).split())
            return (text[:60] + "…") if len(text) > 60 else text

        def values(self, table, row):
            out = [self.pmt.read(row.offset + off, kind) for _, off, kind in row.fields]
            if row.code and row.fields[0][0] == "ID":
                star = self.pmt.star_offset(row.offset)
                out = (
                    [self.item_name(row)]
                    + out
                    + ["-" if star is None else self.pmt.read(star, "u8")]
                    + [self.desc_preview(row)]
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
                    width={"Name": 160, "Description": 320}.get(name, max(70, len(name) * 9)),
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
            if name == "Description":
                if row.code:
                    self.edit_description(row)
                return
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

        # ── build a modded disc ──
        def overrides_by_id(self):
            """The name/description overrides the user set, keyed by item id."""
            names, descs = {}, {}
            for table in self.tables:
                for row in table.rows:
                    if not row.code or not row.fields or row.fields[0][0] != "ID":
                        continue
                    item_id = self.pmt.u32(row.offset)
                    if row.code in self.names.custom:
                        names[item_id] = self.names.custom[row.code]
                    if row.code in self.descs.custom:
                        descs[item_id] = self.descs.custom[row.code]
            return names, descs

        def build_disc(self):
            """Write the edited ItemPMT + text overrides into a copy of a game ISO."""
            self.commit()
            if not self.pmt:
                self.status["text"] = "Open an ItemPMT first."
                return
            src = filedialog.askopenfilename(
                title="Source game disc (will not be changed)",
                filetypes=[("GameCube image", "*.iso *.gcm"), ("All files", "*.*")],
            )
            if not src:
                return
            out = filedialog.asksaveasfilename(
                title="Save modded disc as",
                defaultextension=".iso",
                filetypes=[("GameCube image", "*.iso *.gcm"), ("All files", "*.*")],
            )
            if not out:
                return
            if os.path.abspath(out) == os.path.abspath(src):
                messagebox.showerror(
                    "Choose another file", "The output must differ from the source disc."
                )
                return
            names, descs = self.overrides_by_id()
            pmt_bytes = bytes(self.pmt.data)

            win = tk.Toplevel(self)
            win.title("Building modded disc")
            win.transient(self)
            win.resizable(False, False)
            set_icon(win)
            ttk.Label(win, padding=(14, 12, 14, 6), text="Writing %s …" % os.path.basename(out)).pack(
                anchor="w"
            )
            bar = ttk.Progressbar(win, length=360, mode="determinate", maximum=100)
            bar.pack(padx=14, pady=(0, 14))
            win.grab_set()
            win.update()

            def progress(_path, done, total):
                bar["value"] = done * 100 // total if total else 0
                win.update()

            try:
                from psomod import mod as modlib

                modlib.build_modded_disc(src, out, pmt_bytes, names, descs, progress=progress)
            except Exception as error:
                win.destroy()
                messagebox.showerror("Could not build disc", str(error))
                return
            win.destroy()
            self.status["text"] = "Built modded disc: %s" % out
            messagebox.showinfo(
                "Modded disc ready",
                "Wrote %s\n\n%d name and %d description change(s) baked in."
                % (out, len(names), len(descs)),
            )

    app = Editor()
    if path:
        app.load(path)
    app.mainloop()


if __name__ == "__main__":
    run_gui(sys.argv[1] if len(sys.argv) > 1 else None)
