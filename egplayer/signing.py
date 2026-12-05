"""Signed updates: Lyrelight installs an update only when Lyrelight's release key signed it.

The maker of Lyrelight holds a private key, on their own PC (tools/release_key.py), never on GitHub. Each release is signed
with it as it's made (release.ps1): the signature covers the words

    Lyrelight update
    <the version>
    <the SHA-256 of the installer>

so it fits that one installer of that one version and no other. Every Lyrelight carries the public halves of the keys
(update_keys.py). Before an update is installed, the downloaded installer's SHA-256 is worked out here, and the signature has to
check out for that, the version offered and one of those keys; if not, the download is deleted and nothing is installed. So
someone who could publish on Lyrelight's GitHub page still couldn't make Lyrelight install anything; nor could an old installer
be passed off as a newer version.

There are two keys: "main", used for every release, and "emergency", kept only in the backup, for if the main one is lost.

ECDSA on the P-256 curve with SHA-256, by Windows itself (bcrypt.dll, its Cryptography API: Next Generation): no library of our
own does the mathematics. Public keys are X‖Y (64 bytes), signatures r‖s (64 bytes), both in base64."""
from __future__ import annotations

import base64
import ctypes
import hashlib
import struct
from ctypes import wintypes

PUBLIC_MAGIC = 0x31534345    # BCRYPT_ECDSA_PUBLIC_P256_MAGIC  "ECS1"
PRIVATE_MAGIC = 0x32534345   # BCRYPT_ECDSA_PRIVATE_P256_MAGIC "ECS2"
SIZE = 32                    # bytes of each number on P-256


class SignatureError(Exception):
    pass


def message(version: str, sha256: str) -> bytes:
    """What a release's signature is a signature of"""
    return f"Lyrelight update\n{version.strip().lstrip('vV')}\n{sha256.strip().lower()}\n".encode("ascii")


# ------------------------------------------------------------------------------------------- Windows' cryptography
_H = ctypes.c_void_p
_api = None


def _bcrypt():
    global _api
    if _api is None:
        b = ctypes.WinDLL("bcrypt")
        u, p = wintypes.ULONG, ctypes.POINTER
        sig = {"BCryptOpenAlgorithmProvider": (p(_H), wintypes.LPCWSTR, wintypes.LPCWSTR, u),
               "BCryptCloseAlgorithmProvider": (_H, u),
               "BCryptGenerateKeyPair": (_H, p(_H), u, u),
               "BCryptFinalizeKeyPair": (_H, u),
               "BCryptImportKeyPair": (_H, _H, wintypes.LPCWSTR, p(_H), ctypes.c_char_p, u, u),
               "BCryptExportKey": (_H, _H, wintypes.LPCWSTR, ctypes.c_char_p, u, p(u), u),
               "BCryptSignHash": (_H, ctypes.c_void_p, ctypes.c_char_p, u, ctypes.c_char_p, u, p(u), u),
               "BCryptVerifySignature": (_H, ctypes.c_void_p, ctypes.c_char_p, u, ctypes.c_char_p, u, u),
               "BCryptDestroyKey": (_H,)}
        for name, args in sig.items():
            f = getattr(b, name)
            f.argtypes, f.restype = args, ctypes.c_long   # NTSTATUS: 0 is success
        _api = b
    return _api


def _ok(status: int, what: str):
    if status != 0:
        raise SignatureError(f"Windows' cryptography couldn't {what} (0x{status & 0xFFFFFFFF:08X})")


class _Provider:
    def __enter__(self):
        self.h = _H()
        _ok(_bcrypt().BCryptOpenAlgorithmProvider(ctypes.byref(self.h), "ECDSA_P256", None, 0), "start")
        return self.h

    def __exit__(self, *_):
        _bcrypt().BCryptCloseAlgorithmProvider(self.h, 0)


def _import(alg, blob_type: str, blob: bytes) -> _H:
    key = _H()
    _ok(_bcrypt().BCryptImportKeyPair(alg, None, blob_type, ctypes.byref(key), blob, len(blob), 0), "read the key")
    return key


def new_pair() -> tuple[bytes, bytes]:
    """A new key: (private X‖Y‖d, public X‖Y)"""
    b = _bcrypt()
    with _Provider() as alg:
        key = _H()
        _ok(b.BCryptGenerateKeyPair(alg, ctypes.byref(key), 256, 0), "make a key")
        try:
            _ok(b.BCryptFinalizeKeyPair(key, 0), "make a key")
            n = wintypes.ULONG()
            out = ctypes.create_string_buffer(8 + 3 * SIZE)
            _ok(b.BCryptExportKey(key, None, "ECCPRIVATEBLOB", out, len(out), ctypes.byref(n), 0), "write the key")
        finally:
            b.BCryptDestroyKey(key)
    magic, size = struct.unpack("<II", out.raw[:8])
    if magic != PRIVATE_MAGIC or size != SIZE or n.value != 8 + 3 * SIZE:
        raise SignatureError("Windows made a key of an unexpected kind")
    private = out.raw[8:8 + 3 * SIZE]
    return private, private[:2 * SIZE]


def sign(private: bytes, data: bytes) -> bytes:
    """r‖s, of SHA-256(data)"""
    if len(private) != 3 * SIZE:
        raise SignatureError("That isn't a Lyrelight release key")
    b = _bcrypt()
    digest = hashlib.sha256(data).digest()
    with _Provider() as alg:
        key = _import(alg, "ECCPRIVATEBLOB", struct.pack("<II", PRIVATE_MAGIC, SIZE) + private)
        try:
            n = wintypes.ULONG()
            out = ctypes.create_string_buffer(2 * SIZE)
            _ok(b.BCryptSignHash(key, None, digest, len(digest), out, len(out), ctypes.byref(n), 0), "sign")
        finally:
            b.BCryptDestroyKey(key)
    return out.raw[:n.value]


def verify(public: bytes, data: bytes, signature: bytes) -> bool:
    """Whether signature is the signature of data by the key whose public half this is"""
    if len(public) != 2 * SIZE or len(signature) != 2 * SIZE:
        return False
    b = _bcrypt()
    digest = hashlib.sha256(data).digest()
    with _Provider() as alg:
        try:
            key = _import(alg, "ECCPUBLICBLOB", struct.pack("<II", PUBLIC_MAGIC, SIZE) + public)
        except SignatureError:
            return False   # not a point on the curve: no key of ours
        try:
            return b.BCryptVerifySignature(key, None, digest, len(digest), signature, len(signature), 0) == 0
        finally:
            b.BCryptDestroyKey(key)


# ------------------------------------------------------------------------------------------- releases
def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def unb64(text: str) -> bytes:
    try:
        return base64.b64decode(str(text), validate=True)
    except (ValueError, TypeError):
        return b""


def release_signature(private: bytes, key_name: str, version: str, sha256: str) -> dict:
    """What release.ps1 puts beside an installer (<installer>.sig) and into latest.json"""
    version = version.strip().lstrip("vV")
    return {"version": version, "sha256": sha256.lower(), "key": key_name,
            "signature": b64(sign(private, message(version, sha256)))}


def check(sig, version: str, sha256: str, keys: dict | None = None) -> str:
    """The name of the key that signed this installer (its SHA-256, worked out from the download) of this version; raises
    SignatureError when it wasn't signed by one of Lyrelight's keys"""
    if keys is None:
        from .update_keys import KEYS as keys
    if not isinstance(sig, dict) or not sig.get("signature"):
        raise SignatureError("it isn't signed")
    if not all(isinstance(sig.get(k), str) and sig.get(k) for k in ("version", "sha256", "key", "signature")):
        raise SignatureError("its signature is damaged")
    version = version.strip().lstrip("vV")
    if str(sig.get("version", "")).strip().lstrip("vV") != version:
        raise SignatureError(f"its signature is for version {sig.get('version')}, not {version}")
    if str(sig.get("sha256", "")).lower() != sha256.lower():
        raise SignatureError("its signature is for a different installer")
    name = str(sig.get("key", ""))
    public = unb64(keys.get(name, "")) if name in keys else b""
    if not public:
        raise SignatureError("it's signed with a key Lyrelight doesn't know")
    if not verify(public, message(version, sha256), unb64(sig["signature"])):
        raise SignatureError("its signature doesn't match")
    return name
