"""Phones that connect as MTP (most Android phones): they have no drive letter, so Windows' shell finds them and copies to them,
from a PowerShell that runs hidden. Songs are made ready on this PC first (carry.py); each file handed over is then looked for on
the phone, at its size. Nothing on a phone is replaced or removed from here: a song that changed is left as it was there.

Untested on a real phone: the PC this was written on had none. Folders on this PC stand in for one in the tests."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile

from .. import paths

NO_WINDOW = 0x08000000

LIST = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$sh = New-Object -ComObject Shell.Application
foreach ($d in $sh.NameSpace(17).Items()) {
    if ($d.IsFileSystem) { continue }
    $f = $d.GetFolder
    if ($null -eq $f) { continue }
    foreach ($s in $f.Items()) { if ($s.IsFolder) { "{0}`t{1}`t{2}" -f $d.Name, $s.Name, $s.Path } }
}
"""

SEND = r"""
param([string]$Job)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$j = Get-Content -LiteralPath $Job -Raw -Encoding UTF8 | ConvertFrom-Json
$sh = New-Object -ComObject Shell.Application
function Find-Item($folder, [string]$name) {
    foreach ($i in $folder.Items()) { if ($i.Name -eq $name -or $i.Name -eq [IO.Path]::GetFileNameWithoutExtension($name)) { return $i } }
    return $null
}
function Get-Folder($top, [string[]]$parts) {
    $f = $top
    foreach ($p in $parts) {
        if (-not $p) { continue }
        $i = Find-Item $f $p
        if ($null -eq $i) {
            $f.NewFolder($p)
            for ($k = 0; $k -lt 50 -and $null -eq $i; $k++) { Start-Sleep -Milliseconds 100; $i = Find-Item $f $p }
            if ($null -eq $i) { throw "the folder $p couldn't be made" }
        }
        $f = $i.GetFolder
    }
    return $f
}
$top = $sh.NameSpace($j.storage)
if ($null -eq $top) { "gone`t`tthe phone isn't there any more"; exit 2 }
foreach ($x in $j.files) {
    if (Test-Path -LiteralPath $j.stop) { "stopped"; exit 0 }
    try {
        $parts = @($x.rel -split '/')
        $under = @($j.folder -split '/')
        if ($parts.Count -gt 1) { $under += $parts[0..($parts.Count - 2)] }
        $dest = Get-Folder $top $under
        $name = $parts[-1]
        if ($null -ne (Find-Item $dest $name)) { "there`t$($x.rel)`t"; continue }
        $dest.CopyHere($x.local, 4 + 16 + 512 + 1024)
        $seen = $null
        $wait = [Math]::Max(60, [int]($x.bytes / 1MB) * 4)
        for ($t = 0; $t -lt $wait * 5; $t++) {
            Start-Sleep -Milliseconds 200
            $seen = Find-Item $dest $name
            if ($null -ne $seen) {
                $size = $seen.ExtendedProperty('Size')
                if ($null -eq $size -or [int64]$size -eq [int64]$x.bytes) { break }
            }
        }
        if ($null -eq $seen) { "fail`t$($x.rel)`tit didn't arrive on the phone" }
        elseif ($null -ne $seen.ExtendedProperty('Size') -and [int64]$seen.ExtendedProperty('Size') -ne [int64]$x.bytes) {
            "fail`t$($x.rel)`tit arrived at another size"
        }
        else { "ok`t$($x.rel)`t" }
    } catch { "fail`t$($x.rel)`t$($_.Exception.Message)" }
}
"""


def _ps() -> str:
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")


def _script(name: str, text: str) -> str:
    d = paths.cache_dir() / "mtp"
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    if not p.exists() or p.read_text(encoding="utf-8-sig") != text:
        p.write_text(text, encoding="utf-8-sig")      # with its BOM: Windows PowerShell reads it as UTF-8 then
    return str(p)


def parse_devices(out: str) -> list[tuple[str, str, str]]:
    """(phone, storage, its shell path) from LIST's lines"""
    got = []
    for line in out.splitlines():
        bits = line.rstrip("\r").split("\t")
        if len(bits) == 3 and all(bits):
            got.append((bits[0], bits[1], bits[2]))
    return got


def devices(timeout: float = 30.0) -> list[tuple[str, str, str]]:
    """Phones and cameras Windows sees, each place to store on them"""
    try:
        p = subprocess.run([_ps(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", _script("list.ps1", LIST)],
                           capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_devices((p.stdout or b"").decode("utf-8", "replace"))


def record_path(storage: str, folder: str) -> str:
    """Where the record of what was copied to a phone is kept, on this PC"""
    key = hashlib.sha1(f"{storage}|{folder.strip('/').lower()}".encode("utf-8")).hexdigest()[:16]
    d = paths.cache_dir() / "copied"
    d.mkdir(parents=True, exist_ok=True)
    return str(d / key)


def job_file(storage: str, folder: str, files: list[tuple[str, str, int]], stop: str) -> str:
    fd, p = tempfile.mkstemp(prefix="lyrelight-mtp-", suffix=".json", dir=str(paths.temp_dir()))
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"storage": storage, "folder": folder.strip("/"), "stop": stop,
                   "files": [{"local": a, "rel": r, "bytes": n} for a, r, n in files]}, f, ensure_ascii=False)
    return p


def send(storage: str, folder: str, files: list[tuple[str, str, int]], progress=lambda rel, state, why: None,
         cancel=lambda: False) -> dict[str, str]:
    """Each (file on this PC, where under folder, its size) onto the phone: {rel: '' if it's there, else why not}"""
    stop = os.path.join(str(paths.temp_dir()), f"lyrelight-mtp-stop-{os.getpid()}")
    try:
        os.remove(stop)
    except OSError:
        pass
    job = job_file(storage, folder, files, stop)
    out: dict[str, str] = {}
    try:
        p = subprocess.Popen([_ps(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", _script("send.ps1", SEND),
                              "-Job", job], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except OSError as e:
        return {r: str(e) for _, r, _ in files}
    for raw in p.stdout:
        if cancel() and not os.path.exists(stop):
            open(stop, "w").close()
        bits = raw.decode("utf-8", "replace").rstrip("\r\n").split("\t")
        state = bits[0].lstrip("\ufeff")
        rel = bits[1] if len(bits) > 1 else ""
        why = bits[2] if len(bits) > 2 else ""
        if state == "gone":
            for _, r, _ in files:
                out.setdefault(r, why or "the phone isn't there any more")
            break
        if state in ("ok", "there"):
            out[rel] = ""
        elif state == "fail":
            out[rel] = why or "it couldn't be copied"
        progress(rel, state, why)
    p.wait()
    for _, r, _ in files:
        out.setdefault(r, "stopped" if cancel() else "it couldn't be copied")
    for f in (job, stop):
        try:
            os.remove(f)
        except OSError:
            pass
    return out
