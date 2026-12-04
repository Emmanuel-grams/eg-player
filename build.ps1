# Builds a standalone dist\Lyrelight\Lyrelight.exe (no Python needed on the target PC).
# Usage:  powershell -ExecutionPolicy Bypass -File build.ps1
# To make an installer + update manifest as well, use release.ps1 instead.
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$py = "$root\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "Run setup.ps1 first." }
if (-not (Test-Path "$root\bin\libmpv-2.dll")) { throw "bin\libmpv-2.dll missing - run setup.ps1 first." }

$version = & $py "$root\tools\make_version_file.py"
Push-Location $root
$oldPath = $env:Path
try {
    # PyInstaller copies in matching DLLs it finds on PATH, so keep other programs' folders out of the build
    $env:Path = "$env:SystemRoot\System32;$env:SystemRoot"
    & $py -m PyInstaller --noconfirm --clean --windowed --name Lyrelight `
        --icon "$root\assets\egplayer.ico" `
        --version-file "$root\build\version_info.txt" `
        --distpath "$root\dist" --workpath "$root\build" --specpath "$root\build" `
        --exclude-module tkinter --exclude-module unittest --exclude-module pydoc `
        "$root\run.pyw"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
    $out = "$root\dist\Lyrelight"
    New-Item -ItemType Directory -Force "$out\bin" | Out-Null
    # Windows' media controls (C, compiled with Zig)
    & $py -m ziglang cc -target x86_64-windows-gnu -O2 -Wall -s -shared -o "$root\build\egmedia.dll" `
        "$root\shell\egmedia.c" "$root\build\egmedia.rc" -lole32 -luser32
    if ($LASTEXITCODE -ne 0) { throw "compiling egmedia.dll failed - run setup.ps1 to install ziglang" }
    # the taskbar: buttons under the preview, progress, the right-click list (C, compiled with Zig)
    & $py -m ziglang cc -target x86_64-windows-gnu -O2 -Wall -s -shared -o "$root\build\egtaskbar.dll" `
        "$root\shell\egtaskbar.c" "$root\build\egtaskbar.rc" -lole32 -luser32
    if ($LASTEXITCODE -ne 0) { throw "compiling egtaskbar.dll failed - run setup.ps1 to install ziglang" }
    # the stem separator (does nothing when it's up to date)
    & "$root\tools\build_egstem.ps1"
    if (-not (Test-Path "$root\bin\stems\ggml-model-htdemucs-4s-f16.bin")) { throw "bin\stems missing - run setup.ps1 first." }
    # MilkDrop: projectM as its own DLL, and the presets less those in tools\milkdrop\removed.txt (nothing when up to date)
    & "$root\tools\build_projectm.ps1"
    if (-not (Test-Path "$root\bin\projectm\projectM-4.dll") -or -not (Test-Path "$root\bin\milkdrop\presets.zip")) {
        throw "MilkDrop missing - run setup.ps1 first."
    }
    Copy-Item "$root\bin\*" "$out\bin" -Recurse -Force
    Copy-Item "$root\build\egmedia.dll" "$out\bin" -Force
    Copy-Item "$root\build\egtaskbar.dll" "$out\bin" -Force
    # the sound engine for music
    & $py -m ziglang cc -target x86_64-windows-gnu -O2 -Wall -s -shared -o "$root\build\egaudio.dll" "$root\shell\egaudio.c" -lole32 -luuid
    if ($LASTEXITCODE -ne 0) { throw "compiling egaudio.dll failed" }
    Copy-Item "$root\build\egaudio.dll" "$out\bin" -Force
    try { Copy-Item "$root\build\egaudio.dll" "$root\bin" -Force } catch { Write-Host "bin\egaudio.dll is in use and stays as it is" }
    try { Copy-Item "$root\build\egmedia.dll" "$root\bin" -Force } catch { Write-Host "bin\egmedia.dll is in use and stays as it is" }
    try { Copy-Item "$root\build\egtaskbar.dll" "$root\bin" -Force } catch { Write-Host "bin\egtaskbar.dll is in use and stays as it is" }
    # automatic captions: the speech engine needs Microsoft's C++ runtime, which a fresh PC may not have
    if (-not (Test-Path "$out\bin\whisper\whisper-cli.exe")) { throw "bin\whisper missing - run setup.ps1 first." }
    foreach ($dll in "msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll", "vcomp140.dll") {
        $src = "$env:SystemRoot\System32\$dll"
        if (-not (Test-Path $src)) { throw "$dll missing - install Microsoft's Visual C++ Redistributable (x64)." }
        $sig = Get-AuthenticodeSignature $src
        if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') { throw "$src isn't signed by Microsoft" }
        Copy-Item $src "$out\bin\whisper" -Force
    }
    Copy-Item "$root\tools\whisper-licenses.txt" "$out\bin\whisper\LICENSES.txt" -Force
    Copy-Item "$root\tools\stems-licenses.txt" "$out\bin\stems\LICENSES.txt" -Force
    Copy-Item "$root\tools\projectm-licenses.txt" "$out\bin\projectm\LICENSES.txt" -Force
    # Explorer thumbnail DLL (C, compiled with Zig). The version in its name lets an update install a new
    # one while Explorer still has the old one loaded.
    New-Item -ItemType Directory -Force "$out\shell" | Out-Null
    & $py -m ziglang cc -target x86_64-windows-gnu -O2 -Wall -s -shared -o "$root\build\EGThumbs-$version.dll" `
        "$root\shell\egthumbs.c" "$root\shell\egthumbs.def" "$root\build\egthumbs.rc" -lole32 -lgdi32 -luuid
    if ($LASTEXITCODE -ne 0) { throw "compiling the thumbnail DLL failed - run setup.ps1 to install ziglang" }
    Copy-Item "$root\build\EGThumbs-$version.dll" "$out\shell" -Force
    # EG Tessel, the typeface, from the EG font family folder: in the installer with its licence (the SIL OFL 1.1, which
    # wants OFL.txt to go wherever the fonts go), never in the source (Segoe UI without it)
    & "$root\tools\copy_fonts.ps1"
    if ((Test-Path "$root\assets\fonts\*.ttf") -and -not (Test-Path "$root\assets\fonts\OFL.txt")) {
        throw "assets\fonts has EG Tessel without its OFL.txt: delete assets\fonts and run tools\copy_fonts.ps1"
    }
    Copy-Item "$root\assets" "$out" -Recurse -Force
    Copy-Item "$root\README.md", "$root\LICENSE" "$out" -Force
    # the licences of everything that's inside
    $site = "$root\.venv\Lib\site-packages"
    New-Item -ItemType Directory -Force "$out\licenses" | Out-Null
    Copy-Item "$root\tools\licenses\*" "$out\licenses" -Force
    if (Test-Path "$root\assets\fonts\OFL.txt") { Copy-Item "$root\assets\fonts\OFL.txt" "$out\licenses\EG-Tessel-OFL.txt" -Force }
    # Eigen is under the MPL 2.0, with some code under the BSD and Apache licences in it
    (("README", "MPL2", "BSD", "APACHE") | ForEach-Object { Get-Content -Raw "$root\deps\eigen\COPYING.$_" }) -join "`r`n`r`n" |
        Set-Content "$out\licenses\Eigen.txt" -Encoding UTF8
    # MilkDrop's: projectM (LGPL 2.1, with its source as it was released), what's inside it, and GLEW
    $pm = "$root\deps\projectm\libprojectM-4.1.8"
    $pmTexts = @{ "projectM-LGPL-2.1.txt" = "$pm\LICENSE.txt"; "projectm-eval.txt" = "$pm\vendor\projectm-eval\LICENSE.md"
                  "hlslparser.txt" = "$pm\vendor\hlslparser\LICENSE"; "GLEW.txt" = "$root\deps\glew\glew-2.3.1\LICENSE.txt"
                  "Apache-2.0.txt" = "$root\deps\eigen\COPYING.APACHE" }
    foreach ($t in $pmTexts.GetEnumerator()) {
        if (-not (Test-Path $t.Value)) { throw "licence text missing: $($t.Value)" }
        Copy-Item $t.Value "$out\licenses\$($t.Key)" -Force
    }
    New-Item -ItemType Directory -Force "$out\licenses\source" | Out-Null
    $tarball = "$root\deps\projectm\libprojectM-4.1.8.tar.gz"
    if ((Get-FileHash $tarball -Algorithm SHA256).Hash -ne "F72135E8B8E5FD807F908537255B41AC7BA4830309265E830CB756535487239E") {
        throw "deps\projectm\libprojectM-4.1.8.tar.gz isn't the release projectM-4.dll was built from"
    }
    Copy-Item $tarball "$out\licenses\source" -Force
    $pyhome = & $py -c "import sys; print(sys.base_prefix)"
    $texts = @{ "python.txt" = "$pyhome\LICENSE.txt"; "mingw-w64.txt" = "$site\ziglang\lib\libc\mingw\COPYING"
                "python-mpv-GPL.txt" = "$site\python_mpv-*.dist-info\licenses\LICENSE.GPL"
                "python-mpv-LGPL.txt" = "$site\python_mpv-*.dist-info\licenses\LICENSE.LGPL"
                "pyinstaller.txt" = "$site\pyinstaller-*.dist-info\licenses\COPYING.txt"
                "mutagen.txt" = "$site\mutagen-*.dist-info\licenses\COPYING" }
    foreach ($t in $texts.GetEnumerator()) {
        $src = Get-Item $t.Value -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $src) { throw "licence text missing: $($t.Value)" }
        Copy-Item $src.FullName "$out\licenses\$($t.Key)" -Force
    }
    Copy-Item "$root\LICENSE" "$out\LICENSE.txt" -Force
    $size = (Get-ChildItem -Recurse $out | Measure-Object Length -Sum).Sum / 1MB
    Write-Host ("Built Lyrelight {0}: {1}\Lyrelight.exe  ({2:N0} MB folder)" -f $version, $out, $size)
} finally {
    $env:Path = $oldPath
    Pop-Location
    Remove-Item -Recurse -Force "$root\build" -ErrorAction SilentlyContinue
}
