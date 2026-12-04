"""The MilkDrop presets and textures that come with Lyrelight, and the record of them.

None of them was released under a licence (see tools/milkdrop/README.md). So every file is listed in tools/milkdrop/manifest.tsv
with where it came from, its SHA-256 and its licence ("none stated"), and anything listed in tools/milkdrop/removed.txt is
left out of every build, so a preset (or an author's, or a folder of them) can be taken out quickly if it's ever asked for.

    python -I tools/milkdrop_presets.py <repo>              put bin/milkdrop together: presets.zip, textures/, the notes
    python -I tools/milkdrop_presets.py <repo> --manifest   write manifest.tsv afresh from deps/milkdrop (after a new pin)
    python -I tools/milkdrop_presets.py <repo> --list       what's in, what's out, by author

Every file is checked against the manifest before it's shipped: a file that differs stops the build.
"""
import hashlib
import io
import os
import shutil
import sys
import zipfile

PACKS = {
    "cream-of-the-crop": ("https://github.com/projectM-visualizer/presets-cream-of-the-crop",
                          "0180df21f5e0bd39b9060cc5de420ed2f1f9e509", "presets"),
    "texture-pack": ("https://github.com/projectM-visualizer/presets-milkdrop-texture-pack",
                     "6368812f27bc747b517218fbf89d21d59afce4d9", "textures"),
}
LICENCE = "none stated"
COLUMNS = ("pack", "path", "sha256", "bytes", "by", "licence")
WHEN = (1980, 1, 1, 0, 0, 0)          # every entry the same date: the same presets make the same zip


def by_of(path: str) -> str:
    """Who made a preset, as its file name says: the name before the first " - " ("Jc - Flower" is Jc's); "" if it doesn't"""
    name = os.path.splitext(os.path.basename(path))[0]
    if " === " in name:                       # "Slow transition ... === Tripgnosis - FlameOrb --- Isosceles edit"
        name = name.split(" === ", 1)[1]
    head, sep, _ = name.partition(" - ")
    head = head.strip()
    return head if sep and 0 < len(head) <= 40 and "\t" not in head else ""


def files_of(root: str, pack: str):
    """(path, full path) of every file a pack ships, sorted: presets are .milk files, textures the pictures in textures/"""
    top = os.path.join(root, "deps", "milkdrop", pack)
    out = []
    for d, _, names in os.walk(top):
        for n in names:
            full = os.path.join(d, n)
            rel = os.path.relpath(full, top).replace(os.sep, "/")
            if PACKS[pack][2] == "presets" and n.lower().endswith(".milk"):
                out.append((rel, full))
            elif PACKS[pack][2] == "textures" and rel.startswith("textures/") and n.lower().endswith((".jpg", ".jpeg", ".png",
                                                                                                    ".bmp", ".tga", ".dds")):
                out.append((rel, full))
    return sorted(out)


def sha(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def write_manifest(root: str):
    rows = []
    for pack in PACKS:
        for rel, full in files_of(root, pack):
            if "\t" in rel or "\n" in rel:
                raise SystemExit(f"a name with a tab or a line break in it: {rel!r}")
            rows.append((pack, rel, sha(full), str(os.path.getsize(full)), by_of(rel) if PACKS[pack][2] == "presets" else "",
                         LICENCE))
    p = os.path.join(root, "tools", "milkdrop", "manifest.tsv")
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write("# Every MilkDrop preset and texture Lyrelight ships, and where it came from. None of them has a licence: the packs'\n"
                "# makers say the presets were never released under one (tools/milkdrop/README.md). To take one out, add it to\n"
                "# removed.txt rather than deleting it here, so the record stays.\n")
        for pack, (url, commit, _) in PACKS.items():
            f.write(f"# {pack}: {url}, commit {commit}\n")
        f.write("\t".join(COLUMNS) + "\n")
        for r in rows:
            f.write("\t".join(r) + "\n")
    print(f"manifest.tsv: {len(rows)} files")


def read_manifest(root: str):
    rows = []
    with open(os.path.join(root, "tools", "milkdrop", "manifest.tsv"), encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("#") or line.startswith("pack\t"):
                continue
            parts = line.split("\t")
            if len(parts) != len(COLUMNS):
                raise SystemExit(f"manifest.tsv: a line that doesn't read: {line[:80]!r}")
            rows.append(dict(zip(COLUMNS, parts)))
    return rows


def read_removed(root: str):
    """removed.txt, one a line: a path as the manifest has it, with its pack ("cream-of-the-crop/Dancer/Aurora/Jc - Flower.milk"),
    a folder (ending in /), or "by: <name>" for everything with that name in it. Lines starting with # are notes."""
    paths, folders, names = set(), [], set()
    p = os.path.join(root, "tools", "milkdrop", "removed.txt")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.lower().startswith("by:"):
                    names.add(line[3:].strip().casefold())
                elif line.endswith("/"):
                    folders.append(line.casefold())
                else:
                    paths.add(line.casefold())
    return paths, folders, names


def is_removed(row, removed) -> bool:
    paths, folders, names = removed
    full = f"{row['pack']}/{row['path']}".casefold()
    if full in paths or any(full.startswith(d) for d in folders):
        return True
    if not names or PACKS.get(row["pack"], ("", "", ""))[2] != "presets":
        return False
    if row["by"].casefold() in names:
        return True
    # everyone named in it: "suksma - shifter - urchin kali", "... === Tripgnosis - FlameOrb --- Isosceles edit"
    stem = os.path.splitext(os.path.basename(row["path"]))[0].casefold()
    bits = [b.strip() for b in stem.replace(" === ", " - ").replace(" --- ", " - ").split(" - ")]
    return any(b in names or b.removesuffix(" edit") in names for b in bits)


def stamp(root: str) -> bytes:
    h = hashlib.sha256()
    for n in ("manifest.tsv", "removed.txt"):
        p = os.path.join(root, "tools", "milkdrop", n)
        if os.path.exists(p):
            with open(p, "rb") as f:
                h.update(f.read())
    with open(os.path.abspath(__file__), "rb") as f:
        h.update(f.read())
    return b"lyrelight " + h.hexdigest().encode()


def assemble(root: str):
    rows = read_manifest(root)
    removed = read_removed(root)
    out = os.path.join(root, "bin", "milkdrop")
    zpath = os.path.join(out, "presets.zip")
    mark = stamp(root)
    if os.path.exists(zpath):
        try:
            with zipfile.ZipFile(zpath) as z:
                if z.comment == mark and os.path.isdir(os.path.join(out, "textures")):
                    print("MilkDrop presets are up to date")
                    return
        except zipfile.BadZipFile:
            pass
    keep = [r for r in rows if not is_removed(r, removed)]
    os.makedirs(out, exist_ok=True)
    work = zpath + ".part"
    presets = textures = 0
    tex_dir = os.path.join(out, "textures")
    shutil.rmtree(tex_dir, ignore_errors=True)
    os.makedirs(tex_dir)
    with zipfile.ZipFile(work, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for r in keep:
            src = os.path.join(root, "deps", "milkdrop", r["pack"], *r["path"].split("/"))
            if not os.path.exists(src):
                raise SystemExit(f"missing (run setup.ps1): {r['pack']}/{r['path']}")
            with open(src, "rb") as f:
                data = f.read()
            if hashlib.sha256(data).hexdigest() != r["sha256"]:
                raise SystemExit(f"not the file the manifest lists: {r['pack']}/{r['path']}")
            if PACKS[r["pack"]][2] == "presets":
                info = zipfile.ZipInfo(r["path"], WHEN)
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, data)
                presets += 1
            else:
                with open(os.path.join(tex_dir, os.path.basename(r["path"])), "wb") as f:
                    f.write(data)
                textures += 1
        z.comment = mark
    os.replace(work, zpath)
    notes(root, out, keep, len(rows) - len(keep))
    print(f"MilkDrop: {presets} presets and {textures} textures in bin\\milkdrop ({len(rows) - len(keep)} left out by removed.txt)")


def notes(root: str, out: str, keep, left_out: int):
    """What ships beside the presets: where they came from and that they have no licence, and the list of every one"""
    src = os.path.join(root, "deps", "milkdrop", "cream-of-the-crop")
    with open(os.path.join(root, "tools", "milkdrop", "README.md"), encoding="utf-8") as f:
        head = f.read()
    with io.open(os.path.join(out, "PRESETS.txt"), "w", encoding="utf-8", newline="\r\n") as f:
        f.write(head.rstrip() + "\n\n")
        for n in ("LICENSE.md", "README.md"):
            p = os.path.join(src, n)
            if os.path.exists(p):
                with open(p, encoding="utf-8") as g:
                    f.write(f"---------------------------------------------------------------- Cream of the Crop's {n}\n\n")
                    f.write(g.read().strip() + "\n\n")
        f.write(f"---------------------------------------------------------------- the {len(keep)} files"
                + (f" ({left_out} more were taken out)" if left_out else "") + "\n\n")
        f.write("\t".join(COLUMNS) + "\n")
        for r in keep:
            f.write("\t".join(r[c] for c in COLUMNS) + "\n")


def listing(root: str):
    rows = read_manifest(root)
    removed = read_removed(root)
    out = [r for r in rows if is_removed(r, removed)]
    authors = {}
    for r in rows:
        if r["by"]:
            authors[r["by"]] = authors.get(r["by"], 0) + 1
    print(f"{len(rows)} files, {len(out)} taken out; licence: " + ", ".join(sorted({r['licence'] for r in rows})))
    for r in out:
        print("  out:", r["pack"] + "/" + r["path"])
    print("most presets by:", ", ".join(f"{a} ({n})" for a, n in sorted(authors.items(), key=lambda x: -x[1])[:20]))


if __name__ == "__main__":
    repo = os.path.abspath(sys.argv[1])
    if "--manifest" in sys.argv:
        write_manifest(repo)
    elif "--list" in sys.argv:
        listing(repo)
    else:
        assemble(repo)
