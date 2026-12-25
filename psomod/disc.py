"""GameCube disc images (.iso / .gcm): read the file table, extract, and rebuild.

Vendored from gcrpy by Firas S. (pso-utils, MIT) — a faithful port of
GCRebuilder's disc logic. Only the library is kept here; the suite drives it.
``repack(out, replacements={fst_index: path})`` writes a fresh image in which
replaced files may grow, which is what adding modded files needs.

The disc-format logic is faithful to GCRebuilder (TOC.cs / image.cs): magic word
at 0x1C, boot-header fields at 0x420 (DOL), 0x424/0x428 (FST offset/size); the
FST root entry holds the entry count at +0x08, the string table follows at
count*12, and each 12-byte record is [type:1][name_offset:3][arg1:4][arg2:4]
big-endian. Rebuild preserves the system area and relays out user files aligned.
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from typing import Callable, Optional

# On disc the magic word is the four bytes C2 33 9F 3D at offset 0x1C. Read
# big-endian that is 0xC2339F3D. (GCRebuilder reads it little-endian and so
# compares against the byte-swapped 0x3D9F33C2 — same four bytes on disc.)
GC_MAGIC = 0xC2339F3D
MAGIC_OFFSET = 0x1C
BOOT_HEADER_SIZE = 0x440
CHUNK = 0x8000             # 32 KiB I/O block
FILES_MOD = 2048          # GCRebuilder's file/region alignment (filesMod)
MAX_IMAGE_SIZE = 1459978240  # full GameCube disc (GCRebuilder's maxImageSize)


def align_up(value: int, alignment: int = FILES_MOD) -> int:
    rem = value % alignment
    return value if rem == 0 else value + (alignment - rem)


def _copy_stream(src, dst, count: int) -> int:
    """Copy exactly `count` bytes from src to dst in blocks. Returns bytes copied
    (may be short if src ends early, which is then zero-padded by the caller)."""
    copied = 0
    while copied < count:
        chunk = src.read(min(CHUNK, count - copied))
        if not chunk:
            break
        dst.write(chunk)
        copied += len(chunk)
    return copied


# --------------------------------------------------------------------------- #
# Binary helpers
# --------------------------------------------------------------------------- #
def be32(buf: bytes, off: int) -> int:
    return struct.unpack_from(">I", buf, off)[0]


def be24(buf: bytes, off: int) -> int:
    return (buf[off] << 16) | (buf[off + 1] << 8) | buf[off + 2]


def read_cstr(buf: bytes, off: int) -> str:
    end = buf.find(b"\x00", off)
    if end < 0:
        end = len(buf)
    # GCRebuilder reads names with the default (latin-1-ish) encoding.
    return buf[off:end].decode("latin-1")


def human_size(n: int) -> str:
    units = ["B", "KB", "MB", "GB"]
    size = float(n)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


# --------------------------------------------------------------------------- #
# Disc model
# --------------------------------------------------------------------------- #
@dataclass
class FstEntry:
    index: int          # FST record index (0 == root)
    is_dir: bool
    name: str
    offset: int         # file: data offset on disc; dir: 0
    size: int           # file: byte length; dir: 0
    parent: int = 0
    path: str = ""      # POSIX-style path within the disc, e.g. "a/b/file.bin"
    children: list = field(default_factory=list)


class DiscError(Exception):
    pass


class GameCubeImage:
    """Read/parse a GameCube image and support in-place file replacement."""

    def __init__(self, path: str):
        self.path = path
        self.size = os.path.getsize(path)
        self.entries: list[FstEntry] = []
        self.root: Optional[FstEntry] = None
        self._open_and_parse()

    # -- parsing ---------------------------------------------------------- #
    def _open_and_parse(self) -> None:
        if self.size < 0x0438:
            raise DiscError("Image is too short to be a GameCube disc.")
        with open(self.path, "rb") as f:
            header = f.read(BOOT_HEADER_SIZE)
            if be32(header, MAGIC_OFFSET) != GC_MAGIC:
                raise DiscError("Not a GameCube image (magic word missing).")

            self.game_code = read_cstr(header, 0x00)[:6]
            self.maker_code = header[0x04:0x06].decode("latin-1")
            self.disc_number = header[0x06]
            self.version = header[0x07]
            self.title = read_cstr(header, 0x20).strip()

            self.dol_offset = be32(header, 0x420)
            self.fst_offset = be32(header, 0x424)
            self.fst_size = be32(header, 0x428)
            self.max_fst_size = be32(header, 0x42C)
            self.user_position = be32(header, 0x430)
            self.user_length = be32(header, 0x434)

            if self.fst_offset <= 0 or self.fst_size <= 0:
                raise DiscError("Image has no file-system table (FST).")
            if self.fst_offset + self.fst_size > self.size:
                raise DiscError("Image is truncated (FST runs past end of file).")

            f.seek(self.fst_offset)
            fst = f.read(self.fst_size)

        self._parse_fst(fst)

    def _parse_fst(self, fst: bytes) -> None:
        if len(fst) < 12:
            raise DiscError("FST is too small.")
        total = be32(fst, 0x08)
        if total <= 0 or total * 12 > len(fst):
            raise DiscError("FST entry count is invalid.")
        string_table = total * 12

        entries: list[FstEntry] = []
        for i in range(total):
            off = i * 12
            flag = fst[off]
            name_off = be24(fst, off + 1)
            arg1 = be32(fst, off + 4)
            arg2 = be32(fst, off + 8)
            is_dir = flag == 1
            name = "" if i == 0 else read_cstr(fst, string_table + name_off)
            entries.append(
                FstEntry(
                    index=i,
                    is_dir=is_dir,
                    name=name,
                    offset=0 if is_dir else arg1,
                    size=0 if is_dir else arg2,
                )
            )

        # Walk the pre-order FST, tracking the directory stack so each entry
        # gets a parent and a full path. A directory's arg2 is the index of the
        # first entry that is no longer inside it.
        root = entries[0]
        root.path = ""
        stack = [(0, total)]  # (dir_index, end_index)
        for i in range(1, total):
            while len(stack) > 1 and i >= stack[-1][1]:
                stack.pop()
            parent_idx = stack[-1][0]
            e = entries[i]
            e.parent = parent_idx
            parent = entries[parent_idx]
            e.path = f"{parent.path}/{e.name}" if parent.path else e.name
            parent.children.append(i)
            if e.is_dir:
                end = be32(fst, i * 12 + 8)  # arg2 = index past last child
                if end <= i or end > total:
                    end = total
                stack.append((i, end))

        self.entries = entries
        self.root = root

    # -- file operations -------------------------------------------------- #
    def files(self) -> list[FstEntry]:
        return [e for e in self.entries if not e.is_dir]

    def slot_size(self, entry: FstEntry) -> int:
        """Bytes available for a file in place: distance to the next file on
        disc (GCRebuilder's Import constraint), or to end of image for the last.
        """
        nxt = min(
            (e.offset for e in self.files() if e.offset > entry.offset),
            default=self.size,
        )
        return nxt - entry.offset

    def extract(self, entry: FstEntry, out_path: str,
                progress: Optional[Callable[[int, int], None]] = None) -> None:
        if entry.is_dir:
            raise DiscError("Cannot extract a directory as a file.")
        with open(self.path, "rb") as src, open(out_path, "wb") as dst:
            src.seek(entry.offset)
            remaining = entry.size
            done = 0
            while remaining > 0:
                chunk = src.read(min(CHUNK, remaining))
                if not chunk:
                    break
                dst.write(chunk)
                remaining -= len(chunk)
                done += len(chunk)
                if progress:
                    progress(done, entry.size)

    def extract_dir(self, entry: FstEntry, out_root: str,
                    progress: Optional[Callable[[str], None]] = None) -> int:
        """Recursively extract a directory (or the whole root). Returns count."""
        base = out_root
        count = 0
        for idx in self._descendants(entry.index):
            e = self.entries[idx]
            rel = e.path if entry.index == 0 else e.path[len(entry.path) + 1:]
            target = os.path.join(base, *rel.split("/"))
            if e.is_dir:
                os.makedirs(target, exist_ok=True)
            else:
                os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
                self.extract(e, target)
                count += 1
                if progress:
                    progress(e.path)
        return count

    def _descendants(self, index: int):
        for child in self.entries[index].children:
            yield child
            if self.entries[child].is_dir:
                yield from self._descendants(child)

    def replace(self, entry: FstEntry, data: bytes) -> None:
        """Replace a file in place, matching GCRebuilder.Import semantics.

        The new data must fit in the file's on-disc slot. The FST size field is
        rewritten so the disc stays consistent; bytes freed by shrinking are
        zeroed so no stale content lingers in the old footprint.
        """
        if entry.is_dir:
            raise DiscError("Cannot replace a directory.")
        slot = self.slot_size(entry)
        if len(data) > slot:
            raise DiscError(
                f"File is too large for its slot: {human_size(len(data))} "
                f"> {human_size(slot)} available.\n"
                "In-place replacement cannot grow a file past the next file "
                "on disc (as in GCRebuilder)."
            )
        old_size = entry.size
        with open(self.path, "r+b") as f:
            f.seek(entry.offset)
            f.write(data)
            if old_size > len(data):
                f.write(b"\x00" * (old_size - len(data)))
            # Update the FST size field (offset +8 within the 12-byte record).
            f.seek(self.fst_offset + entry.index * 12 + 8)
            f.write(struct.pack(">I", len(data)))
        entry.size = len(data)

    # -- repack (full rebuild) -------------------------------------------- #
    def plan_repack(self, replacements: Optional[dict] = None) -> "RepackPlan":
        """Compute the new on-disc layout for a rebuild. `replacements` maps an
        FST index to a source file path; those files take their new size and
        every file is relaid out, so files may grow freely.

        Mirrors GCRebuilder's Rebuild/ReGenTOC: the system area (boot header,
        apploader, DOL, FST) is preserved verbatim, user files are placed in
        disc-address order from align(fst_end), each aligned to FILES_MOD.
        """
        replacements = replacements or {}
        data_start = align_up(self.fst_offset + self.fst_size)
        items: list[tuple[FstEntry, int, int, Optional[str]]] = []
        pos = data_start
        # addressRebuild: original on-disc order
        for e in sorted(self.files(), key=lambda e: e.offset):
            src = replacements.get(e.index)
            new_size = os.path.getsize(src) if src else e.size
            items.append((e, pos, new_size, src))
            pos = align_up(pos + new_size)
        return RepackPlan(data_start=data_start, items=items, total_len=pos)

    def repack(self, out_path: str, replacements: Optional[dict] = None,
               pad_to_disc: bool = False,
               progress: Optional[Callable[[str, int, int], None]] = None) -> "RepackPlan":
        plan = self.plan_repack(replacements)
        if plan.total_len > MAX_IMAGE_SIZE:
            raise DiscError(
                f"The resulting image is too large: "
                f"{human_size(plan.total_len)} > {human_size(MAX_IMAGE_SIZE)}.")
        if os.path.abspath(out_path) == os.path.abspath(self.path):
            raise DiscError("Repack destination must differ from the source image.")

        # Preserve the system area, then patch each file's FST offset/size.
        with open(self.path, "rb") as f:
            system = bytearray(f.read(plan.data_start))
        for entry, new_off, new_size, _ in plan.items:
            rec = self.fst_offset + entry.index * 12
            struct.pack_into(">I", system, rec + 4, new_off)
            struct.pack_into(">I", system, rec + 8, new_size)

        written = 0
        with open(self.path, "rb") as src_f, open(out_path, "wb") as out:
            out.write(system)
            written = len(system)
            for entry, new_off, new_size, src in plan.items:
                if written < new_off:
                    out.write(bytes(new_off - written))
                    written = new_off
                if src is not None:
                    with open(src, "rb") as sf:
                        copied = _copy_stream(sf, out, new_size)
                else:
                    src_f.seek(entry.offset)
                    copied = _copy_stream(src_f, out, new_size)
                if copied < new_size:            # source shorter than expected
                    out.write(bytes(new_size - copied))
                written = new_off + new_size
                if progress:
                    progress(entry.path, written, plan.total_len)
            pad = align_up(written) - written
            if pad:
                out.write(bytes(pad))
                written += pad
            if pad_to_disc and written < MAX_IMAGE_SIZE:
                out.truncate(MAX_IMAGE_SIZE)
        return plan


@dataclass
class RepackPlan:
    data_start: int
    items: list           # (entry, new_offset, new_size, source_or_None)
    total_len: int
