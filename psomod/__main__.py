"""Command line for the PSO item-mod suite.

    python -m psomod names         TextEnglish.pr2
    python -m psomod descriptions  TextEnglish.pr2
    python -m psomod extract  game.iso  root/
    python -m psomod apply    root/  mymod.json
    python -m psomod build-iso game.iso root/ game-modded.iso
    python -m psomod mod      game.iso mymod.json game-modded.iso   # all in one

``mod`` is the seamless path: it reads the item files straight out of the disc,
applies the mod, and writes a new disc, leaving the original untouched.
"""
import argparse
import os
import sys
import tempfile

from . import mod as modlib
from .disc import GameCubeImage
from .mod import ITEM_FILES, extract_named
from .names import pr2_item_descriptions, pr2_item_names


def cmd_names(args):
    enc = "cp932" if "japanese" in os.path.basename(args.pr2).lower() else "cp1252"
    names = pr2_item_names(open(args.pr2, "rb").read(), enc)
    for i, name in enumerate(names):
        print("%4d  %s" % (i, name))
    print("\n%d item names." % len(names))


def cmd_descriptions(args):
    enc = "cp932" if "japanese" in os.path.basename(args.pr2).lower() else "cp1252"
    descs = pr2_item_descriptions(open(args.pr2, "rb").read(), enc)
    for i, desc in enumerate(descs):
        print("%4d  %s" % (i, desc.replace("\n", "\\n")))
    print("\n%d item descriptions." % len(descs))


def cmd_extract(args):
    image = GameCubeImage(args.iso)
    count = image.extract_dir(image.root, args.out)
    print("Extracted %d files to %s" % (count, args.out))


def cmd_apply(args):
    spec = modlib.load_mod(args.mod)
    changed = modlib.apply_to_root(args.root, spec, out_dir=args.out)
    print("Wrote:")
    for path in changed:
        print("  " + path)


def cmd_build_iso(args):
    patched = {}
    for name in ITEM_FILES:
        candidate = os.path.join(args.root, name)
        if os.path.exists(candidate):
            patched[name] = candidate
    if not patched:
        sys.exit("No item files found in %s" % args.root)
    modlib.rebuild_iso(args.iso, args.out, patched, progress=_iso_progress)
    print("\nWrote %s" % args.out)


def cmd_mod(args):
    spec = modlib.load_mod(args.mod)
    image = GameCubeImage(args.iso)
    with tempfile.TemporaryDirectory(prefix="psomod-") as work:
        found = extract_named(image, ITEM_FILES, work)
        if "ItemPMT.prs" not in found:
            sys.exit("This disc has no ItemPMT.prs; is it PSO Episode I&II?")
        changed = modlib.apply_to_root(work, spec)
        patched = {os.path.basename(p): p for p in changed}
        print("Patched: " + ", ".join(sorted(patched)))
        modlib.rebuild_iso(args.iso, args.out, patched, progress=_iso_progress)
    print("\nWrote %s" % args.out)


_last = [""]


def _iso_progress(path, done, total):
    pct = done * 100 // total if total else 0
    line = "\r  rebuilding disc... %3d%%" % pct
    if line != _last[0]:
        sys.stdout.write(line)
        sys.stdout.flush()
        _last[0] = line


def main(argv=None):
    parser = argparse.ArgumentParser(prog="psomod", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("names", help="list item names in a Text*.pr2")
    p.add_argument("pr2")
    p.set_defaults(func=cmd_names)

    p = sub.add_parser("descriptions", help="list item descriptions in a Text*.pr2")
    p.add_argument("pr2")
    p.set_defaults(func=cmd_descriptions)

    p = sub.add_parser("extract", help="extract a disc image to a folder")
    p.add_argument("iso")
    p.add_argument("out")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("apply", help="apply a mod to a folder of disc files")
    p.add_argument("root")
    p.add_argument("mod")
    p.add_argument("--out", help="write patched files here (default: in place)")
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("build-iso", help="rebuild a disc from a folder of patched files")
    p.add_argument("iso")
    p.add_argument("root")
    p.add_argument("out")
    p.set_defaults(func=cmd_build_iso)

    p = sub.add_parser("mod", help="disc + mod.json -> modded disc, in one step")
    p.add_argument("iso")
    p.add_argument("mod")
    p.add_argument("out")
    p.set_defaults(func=cmd_mod)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
