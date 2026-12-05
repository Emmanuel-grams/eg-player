"""Lyrelight's release key: made once, backed up, and used by release.ps1 to sign every release (see egplayer/signing.py).

  .venv\\Scripts\\python.exe tools\\release_key.py new
        Once. Makes the main key and the emergency key; asks (in a small window) where to put the backup and for a
        passphrase to lock it with;
        keeps this PC's copy of the main key (locked to your Windows account) and writes their public halves into
        egplayer\\update_keys.py.
  .venv\\Scripts\\python.exe tools\\release_key.py status
        Whether this PC can sign releases.
  .venv\\Scripts\\python.exe tools\\release_key.py restore <file.lrkey>
        A key from the backup becomes this PC's (a new PC; or the emergency key, when the main one is lost).
  .venv\\Scripts\\python.exe tools\\release_key.py sign <installer> <version> [--key <file.lrkey>]
        Writes <installer>.sig. release.ps1 does this.

Where things are:
  this PC's copy   %LOCALAPPDATA%\\Lyrelight release key\\release.key, locked with Windows' DPAPI to your Windows account
  the backup       main.lrkey and emergency.lrkey, locked with your passphrase (scrypt, then HMAC-SHA256)
Neither ever goes into the project folder or to GitHub."""
from __future__ import annotations

import ctypes
import hashlib
import hmac
import json
import os
import runpy
import secrets
import sys
import unicodedata
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from egplayer import signing  # noqa: E402

KEYS_FILE = ROOT / "egplayer" / "update_keys.py"
FORMAT = "lyrelight-release-key-1"
WORKING = "release.key"
NAMES = ("main", "emergency")
SCRYPT = {"n": 1 << 16, "r": 8, "p": 1}    # 64 MB and about a quarter of a second for each try of a passphrase
MIN_PASSPHRASE = 12


class Refused(Exception):
    pass


def key_dir() -> Path:
    return Path(os.environ.get("LYRELIGHT_RELEASE_KEY_DIR") or Path(os.environ["LOCALAPPDATA"]) / "Lyrelight release key")


# ------------------------------------------------------------------------------------------- this PC's copy: DPAPI
class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


ENTROPY = b"Lyrelight release key"


def _dpapi(data: bytes, protect: bool) -> bytes:
    c, k = ctypes.WinDLL("crypt32", use_last_error=True), ctypes.WinDLL("kernel32")
    f = c.CryptProtectData if protect else c.CryptUnprotectData
    f.argtypes = (ctypes.POINTER(_Blob), ctypes.c_void_p if not protect else wintypes.LPCWSTR, ctypes.POINTER(_Blob),
                  ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob))
    f.restype = wintypes.BOOL
    k.LocalFree.argtypes = (ctypes.c_void_p,)
    buf, ent = ctypes.create_string_buffer(data, len(data)), ctypes.create_string_buffer(ENTROPY, len(ENTROPY))
    inp = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    extra = _Blob(len(ENTROPY), ctypes.cast(ent, ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    if not f(ctypes.byref(inp), "Lyrelight release key" if protect else None, ctypes.byref(extra), None, None, 0x1,
             ctypes.byref(out)):   # CRYPTPROTECT_UI_FORBIDDEN
        raise Refused(f"Windows couldn't {'lock' if protect else 'open'} this PC's copy of the key "
                      f"({ctypes.WinError(ctypes.get_last_error())})")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        k.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def _write_new(path: Path, text: str):
    """Written whole or not at all"""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_text(text, encoding="utf-8")
    os.replace(part, path)


def save_working(name: str, private: bytes, kdir: Path | None = None) -> Path:
    path = (kdir or key_dir()) / WORKING
    _write_new(path, json.dumps({"format": FORMAT, "name": name, "public": signing.b64(private[:64]),
                                 "protected": signing.b64(_dpapi(private, True))}, indent=1) + "\n")
    return path


def load_working(kdir: Path | None = None) -> tuple[str, bytes]:
    path = (kdir or key_dir()) / WORKING
    if not path.is_file():
        raise Refused(f"This PC has no release key ({path} isn't there). Make one with: release_key.py new, or bring one "
                      f"from the backup with: release_key.py restore <main.lrkey>")
    doc = json.loads(path.read_text(encoding="utf-8"))
    private = _dpapi(signing.unb64(doc.get("protected", "")), False)
    if len(private) != 96 or signing.b64(private[:64]) != doc.get("public"):
        raise Refused(f"{path} isn't a Lyrelight release key")
    return str(doc.get("name", "")), private


# ------------------------------------------------------------------------------------------- the backup: a passphrase
def _derive(passphrase: str, salt: bytes, n: int, r: int, p: int, length: int) -> bytes:
    pw = unicodedata.normalize("NFC", passphrase).encode("utf-8")
    return hashlib.scrypt(pw, salt=salt, n=n, r=r, p=p, maxmem=256 << 20, dklen=32 + length)


def lock(name: str, private: bytes, passphrase: str) -> dict:
    """The key, locked with the passphrase: d is XORed with bytes scrypt makes from the passphrase and a new salt, and the
    whole is sealed with HMAC-SHA256 under more of them, so a wrong passphrase or a changed file is told apart"""
    salt = secrets.token_bytes(16)
    k = _derive(passphrase, salt, length=32, **SCRYPT)
    data = bytes(a ^ b for a, b in zip(private[64:], k[32:]))
    public = private[:64]
    mac = hmac.new(k[:32], FORMAT.encode() + name.encode() + public + salt + data, hashlib.sha256).digest()
    return {"format": FORMAT, "what": f"Lyrelight's release key ({name}), locked with its passphrase. See README.txt.",
            "name": name, "public": signing.b64(public), "kdf": {"name": "scrypt", **SCRYPT, "salt": signing.b64(salt)},
            "data": signing.b64(data), "mac": signing.b64(mac)}


def unlock(doc: dict, passphrase: str) -> tuple[str, bytes]:
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise Refused("That isn't a Lyrelight release key file")
    kdf = doc.get("kdf") or {}
    name, public = str(doc.get("name", "")), signing.unb64(doc.get("public", ""))
    salt, data, mac = signing.unb64(kdf.get("salt", "")), signing.unb64(doc.get("data", "")), signing.unb64(doc.get("mac", ""))
    if kdf.get("name") != "scrypt" or len(public) != 64 or len(data) != 32 or len(salt) < 16:
        raise Refused("That release key file is damaged")
    k = _derive(passphrase, salt, int(kdf["n"]), int(kdf["r"]), int(kdf["p"]), 32)
    want = hmac.new(k[:32], FORMAT.encode() + name.encode() + public + salt + data, hashlib.sha256).digest()
    if not hmac.compare_digest(want, mac):
        raise Refused("Wrong passphrase (or the file was changed)")
    private = public + bytes(a ^ b for a, b in zip(data, k[32:]))
    test = b"Lyrelight release key check"
    if not signing.verify(public, test, signing.sign(private, test)):
        raise Refused("That release key file is damaged")
    return name, private


def read_backup(path: Path, passphrase: str) -> tuple[str, bytes]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise Refused(f"Couldn't read {path}: {e}") from e
    return unlock(doc, passphrase)


# ------------------------------------------------------------------------------------------- the public keys in the app
def known_keys(keys_file: Path = KEYS_FILE) -> dict:
    return dict(runpy.run_path(str(keys_file)).get("KEYS") or {})


def write_keys(keys: dict, keys_file: Path = KEYS_FILE):
    lines = ["# Written by tools/release_key.py new: the public halves of Lyrelight's release keys (safe to share; see signing.py).",
             "# Lyrelight installs an update only when one of these signed it. Never change them by hand.",
             "KEYS: dict[str, str] = {"]
    lines += [f'    "{n}": "{keys[n]}",' for n in NAMES if n in keys]
    lines.append("}")
    _write_new(Path(keys_file), "\n".join(lines) + "\n")


README = """Lyrelight's release keys
========================

main.lrkey        the key every Lyrelight release is signed with
emergency.lrkey   the spare, for if the main key is ever lost

Lyrelight installs an update only when one of these keys signed it, so nobody else can make Lyrelight install anything, even
from its own GitHub page. Both files are locked with your passphrase: keep the passphrase in your password manager, and this
folder somewhere safe away from this PC (a USB stick, cloud storage). Never put them in the Lyrelight project folder or on GitHub.

This PC also keeps its own copy of the main key, locked to your Windows account, so releases need no passphrase:
  %LOCALAPPDATA%\\Lyrelight release key\\release.key

On a new PC (in the Lyrelight project folder):
  .venv\\Scripts\\python.exe tools\\release_key.py restore "<this folder>\\main.lrkey"

If the main key is lost, sign with the emergency key instead (every Lyrelight that checks signatures knows it too):
  .venv\\Scripts\\python.exe tools\\release_key.py restore "<this folder>\\emergency.lrkey"

Lose the passphrase and both files, and this PC's copy, and updates can't be signed any more: every copy of Lyrelight would then
need the next version installed by hand from the release page.
"""


# ------------------------------------------------------------------------------------------- the commands
def new(passphrase: str, backup_dir: Path, keys_file: Path = KEYS_FILE, kdir: Path | None = None) -> dict:
    """Makes both keys; writes the backup, this PC's copy and the public keys. Refuses to replace keys there are."""
    kdir = kdir or key_dir()
    if (kdir / WORKING).exists():
        raise Refused(f"This PC already has a release key ({kdir / WORKING}). New keys would lock out every Lyrelight that "
                      f"knows the old ones.")
    if known_keys(keys_file):
        raise Refused(f"Lyrelight already has release keys ({keys_file}). To sign on this PC, restore one from the backup.")
    if len(passphrase) < MIN_PASSPHRASE:
        raise Refused(f"The passphrase needs at least {MIN_PASSPHRASE} characters")
    backup_dir = Path(backup_dir)
    if backup_dir.resolve() == ROOT or ROOT in backup_dir.resolve().parents:
        raise Refused("The backup can't go inside the Lyrelight project folder: it could end up on GitHub")
    for n in NAMES:
        if (backup_dir / f"{n}.lrkey").exists():
            raise Refused(f"{backup_dir / f'{n}.lrkey'} is there already: choose another folder")
    made = {n: signing.new_pair() for n in NAMES}
    for n, (private, _) in made.items():
        _write_new(backup_dir / f"{n}.lrkey", json.dumps(lock(n, private, passphrase), indent=1) + "\n")
    _write_new(backup_dir / "README.txt", README)
    for n, (private, _) in made.items():   # the backup opens with the passphrase, and gives back the same key
        if read_backup(backup_dir / f"{n}.lrkey", passphrase) != (n, private):
            raise Refused("The backup didn't read back the same: nothing else was changed")
    save_working("main", made["main"][0], kdir)
    if load_working(kdir) != ("main", made["main"][0]):
        raise Refused("This PC's copy didn't read back the same")
    keys = {n: signing.b64(pub) for n, (_, pub) in made.items()}
    write_keys(keys, keys_file)
    return keys


def restore(path: Path, passphrase: str, keys_file: Path = KEYS_FILE, kdir: Path | None = None, replace: bool = False) -> str:
    name, private = read_backup(path, passphrase)
    if known_keys(keys_file).get(name) != signing.b64(private[:64]):
        raise Refused(f"That {name} key isn't one this Lyrelight knows ({keys_file})")
    kdir = kdir or key_dir()
    if (kdir / WORKING).exists() and not replace:
        raise Refused(f"This PC already has a release key ({kdir / WORKING}); add --replace to put this one in its place")
    save_working(name, private, kdir)
    return name


def sign_installer(installer: Path, version: str, keys_file: Path = KEYS_FILE, kdir: Path | None = None,
                   key_file: Path | None = None, passphrase: str | None = None) -> Path:
    installer = Path(installer)
    name, private = read_backup(key_file, passphrase or "") if key_file else load_working(kdir)
    keys = known_keys(keys_file)
    if keys.get(name) != signing.b64(private[:64]):
        raise Refused(f"This PC's {name} key isn't one Lyrelight knows ({keys_file})")
    h = hashlib.sha256()
    with open(installer, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    sig = signing.release_signature(private, name, version, h.hexdigest())
    signing.check(sig, version, h.hexdigest(), keys)   # as every Lyrelight will check it
    out = installer.with_name(installer.name + ".sig")
    _write_new(out, json.dumps(sig, indent=1) + "\n")
    return out


def status(keys_file: Path = KEYS_FILE, kdir: Path | None = None) -> tuple[bool, str]:
    keys = known_keys(keys_file)
    if not keys:
        return False, "Lyrelight has no release keys yet: make them with  .venv\\Scripts\\python.exe tools\\release_key.py new"
    try:
        name, private = load_working(kdir)
    except Refused as e:
        return False, str(e)
    if keys.get(name) != signing.b64(private[:64]):
        return False, f"This PC's {name} key isn't one Lyrelight knows ({keys_file})"
    return True, f"This PC signs releases with the {name} key ({(kdir or key_dir()) / WORKING})"


# ------------------------------------------------------------------------------------------- asking
def _desktop() -> Path:
    buf = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0:   # CSIDL_DESKTOPDIRECTORY
        return Path(buf.value)
    return Path.home() / "Desktop"


def folder_problem(text: str) -> str:
    """What's wrong with this as the backup folder; empty when nothing is"""
    t = text.strip().strip('"')
    p = Path(t)
    if not t or not (p.drive or t.startswith("\\\\")) or not p.is_absolute():
        return "Type a whole folder path, like E:\\Lyrelight backup, or click Browse."
    if p.resolve() == ROOT or ROOT in p.resolve().parents:
        return "Not inside the Lyrelight project folder: it could end up on GitHub."
    if any((p / f"{n}.lrkey").exists() for n in NAMES):
        return "That folder has release key files in it already: choose another."
    return ""


def passphrase_problem(p: str, again: str | None) -> str:
    if len(p) < MIN_PASSPHRASE:
        return f"The passphrase needs at least {MIN_PASSPHRASE} characters: a few words you'll remember work well."
    if again is not None and again != p:
        return "The two passphrases aren't the same."
    return ""


class KeyWindow:
    """A small window for the backup folder and the passphrase: what's typed there never shows in a terminal, and each box
    says what it's for. folder: the suggested backup folder (new), or None (a passphrase only: restore, sign --key)."""

    def __init__(self, title: str, intro: str, folder: Path | None, twice: bool, button: str):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                                       QLineEdit, QPushButton, QVBoxLayout)
        self.app = QApplication.instance() or QApplication([])
        try:
            from egplayer import theme
            theme.apply_theme(self.app)
        except Exception:
            pass
        d = self.dialog = QDialog()
        d.setWindowTitle(title)
        d.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        v = QVBoxLayout(d)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(12)
        lab = QLabel(intro)
        lab.setWordWrap(True)
        v.addWidget(lab)
        form = QFormLayout()
        form.setSpacing(8)
        v.addLayout(form)
        self.where = None
        if folder is not None:
            self.where = QLineEdit(str(folder))
            browse = QPushButton("Browse…")
            browse.clicked.connect(self._browse)
            row = QHBoxLayout()
            row.addWidget(self.where, 1)
            row.addWidget(browse)
            form.addRow("Backup folder", row)
        self.pw = QLineEdit()
        self.pw.setEchoMode(QLineEdit.Password)
        form.addRow("Passphrase", self.pw)
        self.again = None
        if twice:
            self.again = QLineEdit()
            self.again.setEchoMode(QLineEdit.Password)
            form.addRow("The same again", self.again)
        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        self.msg.setStyleSheet("color: #ff6b5e;")
        v.addWidget(self.msg)
        buttons = QDialogButtonBox()
        self.ok = buttons.addButton(button, QDialogButtonBox.AcceptRole)
        buttons.addButton("Cancel", QDialogButtonBox.RejectRole)
        self.ok.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(d.reject)
        v.addWidget(buttons)
        d.resize(600, d.sizeHint().height())
        self.pw.setFocus()
        self._file_dialog = QFileDialog

    def _browse(self):
        p = self._file_dialog.getExistingDirectory(self.dialog, "Folder for the backup", self.where.text())
        if p:
            self.where.setText(str(Path(p) / "Lyrelight release key backup"))

    def problem(self) -> str:
        if self.where is not None:
            p = folder_problem(self.where.text())
            if p:
                return p
        if self.again is not None:
            return passphrase_problem(self.pw.text(), self.again.text())
        return "" if self.pw.text() else "Type the passphrase."

    def accept(self):
        p = self.problem()
        self.msg.setText(p)
        if not p:
            self.dialog.accept()

    def result(self) -> tuple[Path | None, str]:
        return (Path(self.where.text().strip().strip('"')) if self.where is not None else None), self.pw.text()

    def ask(self) -> tuple[Path | None, str] | None:
        from PySide6.QtWidgets import QDialog
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
        return self.result() if self.dialog.exec() == QDialog.Accepted else None


def _ask_passphrase_window(key_file: Path) -> str:
    got = KeyWindow("Lyrelight release key", f"The passphrase of {Path(key_file).name}: the one chosen when the keys were made.",
                    None, False, "OK").ask()
    if got is None:
        raise KeyboardInterrupt
    return got[1]


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "status"
    try:
        if cmd == "new":
            print("Lyrelight's release keys: a small window asks for the backup folder and the passphrase...")
            got = KeyWindow(
                "Make Lyrelight's release keys",
                "This makes two keys: the main one, which signs every release, and an emergency one, for if the main one is "
                "ever lost. Both go into the backup folder, locked with the passphrase you choose here.\n\n"
                f"Choose a passphrase of at least {MIN_PASSPHRASE} characters and keep it in your password manager: without it "
                "the backup can't be opened. Afterwards, move the backup folder to a USB stick or cloud storage.",
                _desktop() / "Lyrelight release key backup", True, "Make the keys").ask()
            if got is None:
                raise KeyboardInterrupt
            backup, passphrase = got
            keys = new(passphrase, backup)
            print(f"\nDone.\n  Backup:         {backup}  (main.lrkey, emergency.lrkey, README.txt)\n"
                  f"  This PC's copy: {key_dir() / WORKING}\n  Public keys:    {KEYS_FILE}\n")
            for n, k in keys.items():
                print(f"  {n:<10} {k}")
            print("\nMove the backup folder somewhere safe away from this PC, and keep the passphrase in your password manager.")
        elif cmd == "restore" and len(argv) >= 2:
            name = restore(Path(argv[1]), _ask_passphrase_window(Path(argv[1])), replace="--replace" in argv)
            print(f"This PC now signs releases with the {name} key.")
        elif cmd == "sign" and len(argv) >= 3:
            key_file = Path(argv[argv.index("--key") + 1]) if "--key" in argv else None
            out = sign_installer(Path(argv[1]), argv[2], key_file=key_file,
                                 passphrase=_ask_passphrase_window(key_file) if key_file else None)
            print(f"Signed: {out}")
        elif cmd == "status":
            ok, text = status()
            print(text)
            return 0 if ok else 1
        else:
            print(__doc__)
            return 2
    except (Refused, signing.SignatureError) as e:
        print(f"Nothing was changed: {e}" if cmd == "restore" else f"Stopped: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped: nothing was changed.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
