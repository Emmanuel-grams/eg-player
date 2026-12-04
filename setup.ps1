# Sets up Lyrelight for running from source:
#   - creates .venv (Python 3.10+) and installs PySide6-Essentials, python-mpv, PyInstaller
#   - downloads libmpv (shinchiro/mpv-winbuild-cmake), FFmpeg (BtbN/FFmpeg-Builds, GPL shared) and, for automatic
#     captions, whisper.cpp (ggml-org) with the Silero speech detector into .\bin
#   - for stems, Eigen (into .\deps, to compile egstem with) and the Demucs weights (into .\bin\stems), then compiles
#     egstem (tools\build_egstem.ps1)
#   - for MilkDrop, projectM 4.1.8 and GLEW 2.3.1 (sources, into .\deps) and the Cream of the Crop presets with the texture
#     pack (into .\deps\milkdrop, each file checked against tools\milkdrop\manifest.tsv), then compiles projectM-4.dll
#     (tools\build_projectm.ps1)
#   - EG Tessel, the EG apps' typeface (SIL OFL 1.1), and its OFL.txt into .\assets\fonts from the EG font family folder
#     beside this one, if it's there (tools\copy_fonts.ps1); it isn't part of the source
#   - with -InstallerTools: installs Inno Setup 7, GitHub CLI and Git for the current user (used by release.ps1)
# Usage:  powershell -ExecutionPolicy Bypass -File setup.ps1 [-InstallerTools]
param([switch]$InstallerTools)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$root = $PSScriptRoot
$bin = Join-Path $root "bin"
New-Item -ItemType Directory -Force $bin | Out-Null

if (-not (Test-Path "$root\.venv\Scripts\python.exe")) {
    Write-Host "Creating virtual environment..."
    $py = (Get-Command py -ErrorAction SilentlyContinue)
    if ($py) { py -3 -m venv "$root\.venv" } else { python -m venv "$root\.venv" }
}
& "$root\.venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
& "$root\.venv\Scripts\python.exe" -m pip install -r "$root\requirements.txt"
# Windows' media controls, a small DLL of Lyrelight's own
& "$root\.venv\Scripts\python.exe" -m ziglang cc -target x86_64-windows-gnu -O2 -s -shared -o "$bin\egmedia.dll" "$root\shell\egmedia.c" -lole32 -luser32
if ($LASTEXITCODE -ne 0) { throw "compiling egmedia.dll failed" }
# Lyrelight on the taskbar: buttons under the preview, progress, the right-click list
& "$root\.venv\Scripts\python.exe" -m ziglang cc -target x86_64-windows-gnu -O2 -s -shared -o "$bin\egtaskbar.dll" "$root\shell\egtaskbar.c" -lole32 -luser32
if ($LASTEXITCODE -ne 0) { throw "compiling egtaskbar.dll failed" }
# the sound engine for music, too
& "$root\.venv\Scripts\python.exe" -m ziglang cc -target x86_64-windows-gnu -O2 -s -shared -o "$bin\egaudio.dll" "$root\shell\egaudio.c" -lole32 -luuid
if ($LASTEXITCODE -ne 0) { throw "compiling egaudio.dll failed" }
Remove-Item "$bin\egmedia.lib", "$bin\egaudio.lib", "$bin\egtaskbar.lib" -ErrorAction SilentlyContinue

$tmp = Join-Path $env:TEMP ("lyrelight_setup_" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force $tmp | Out-Null
$hdr = @{ "User-Agent" = "lyrelight-setup" }
# every download must match the SHA-256 GitHub publishes for it
function Get-Asset($asset, $file) {
    if (-not $asset) { throw "download not found" }
    Invoke-WebRequest $asset.browser_download_url -OutFile $file -UseBasicParsing
    $want = ("" + $asset.digest) -replace '^sha256:', ''
    if (-not $want -or (Get-FileHash $file -Algorithm SHA256).Hash -ne $want.ToUpper()) { throw "$($asset.name) failed its SHA-256 check" }
}
try {
    if (-not (Test-Path "$bin\libmpv-2.dll")) {
        Write-Host "Downloading libmpv..."
        $rel = Invoke-RestMethod "https://api.github.com/repos/shinchiro/mpv-winbuild-cmake/releases/latest" -Headers $hdr
        $asset = $rel.assets | Where-Object { $_.name -match '^mpv-dev-x86_64-\d{8}-git-.*\.7z$' } | Select-Object -First 1
        Get-Asset $asset "$tmp\mpv-dev.7z"
        New-Item -ItemType Directory -Force "$tmp\mpv" | Out-Null
        tar -xf "$tmp\mpv-dev.7z" -C "$tmp\mpv"
        Copy-Item "$tmp\mpv\libmpv-2.dll" $bin
    }
    if (-not (Test-Path "$bin\ffmpeg.exe")) {
        Write-Host "Downloading FFmpeg..."
        $rel = Invoke-RestMethod "https://api.github.com/repos/BtbN/FFmpeg-Builds/releases/latest" -Headers $hdr
        $asset = $rel.assets | Where-Object { $_.name -match '^ffmpeg-n[\d.]+-latest-win64-gpl-shared-[\d.]+\.zip$' } |
            Sort-Object name -Descending | Select-Object -First 1
        Get-Asset $asset "$tmp\ffmpeg.zip"
        New-Item -ItemType Directory -Force "$tmp\ff" | Out-Null
        tar -xf "$tmp\ffmpeg.zip" -C "$tmp\ff"
        $ffbin = Get-ChildItem -Recurse "$tmp\ff" -Directory | Where-Object Name -eq "bin" | Select-Object -First 1
        Get-ChildItem $ffbin.FullName | Where-Object { $_.Name -ne "ffplay.exe" } | Copy-Item -Destination $bin
    }
    if (-not (Test-Path "$bin\whisper\whisper-cli.exe") -or -not (Test-Path "$bin\whisper\silero.bin")) {
        Write-Host "Downloading whisper.cpp (automatic captions)..."
        # pinned: egplayer\captions.py relies on this version's options and output
        $files = @(
            @{ Url = "https://github.com/ggml-org/whisper.cpp/releases/download/b5907/whisper-bin-x64.zip"; Out = "$tmp\whisper.zip"
               Sha = "ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b" },
            @{ Url = "https://huggingface.co/ggml-org/whisper-vad/resolve/9ffd54a1e1ee413ddf265af9913beaf518d1639b/ggml-silero-v6.2.0.bin"; Out = "$tmp\silero.bin"
               Sha = "2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987" })
        foreach ($f in $files) {
            Invoke-WebRequest $f.Url -OutFile $f.Out -UseBasicParsing
            if ((Get-FileHash $f.Out -Algorithm SHA256).Hash -ne $f.Sha.ToUpper()) { throw "$($f.Url) failed its SHA-256 check" }
        }
        Expand-Archive "$tmp\whisper.zip" -DestinationPath "$tmp\whisper" -Force
        New-Item -ItemType Directory -Force "$bin\whisper" | Out-Null
        Get-ChildItem "$tmp\whisper" -Recurse -File |
            Where-Object { $_.Name -match '^(whisper-cli\.exe|whisper\.dll|ggml(-base|-cpu-\w+)?\.dll)$' } |
            Copy-Item -Destination "$bin\whisper" -Force
        Copy-Item "$tmp\silero.bin" "$bin\whisper" -Force
    }
    # stems: both pinned, like whisper's
    if (-not (Test-Path "$root\deps\eigen\Eigen\Dense")) {
        Write-Host "Downloading Eigen (to compile the stem separator; it isn't part of Lyrelight)..."
        $url = "https://gitlab.com/libeigen/eigen/-/archive/dd8c71e62852b2fe429edb6682ac91fd1c578a26/eigen-dd8c71e62852b2fe429edb6682ac91fd1c578a26.zip"
        Invoke-WebRequest $url -OutFile "$tmp\eigen.zip" -UseBasicParsing
        if ((Get-FileHash "$tmp\eigen.zip" -Algorithm SHA256).Hash -ne "177004DCEE991D6D654F33B1C87EEC30BC7672CE298194ACABF13C58335FF530") {
            throw "Eigen failed its SHA-256 check"
        }
        Expand-Archive "$tmp\eigen.zip" -DestinationPath "$tmp\eigen" -Force
        $top = (Get-ChildItem "$tmp\eigen" -Directory | Select-Object -First 1).FullName
        New-Item -ItemType Directory -Force "$root\deps\eigen" | Out-Null
        Copy-Item "$top\Eigen", "$top\unsupported", "$top\COPYING.*" "$root\deps\eigen" -Recurse -Force
    }
    if (-not (Test-Path "$bin\stems\ggml-model-htdemucs-4s-f16.bin")) {
        Write-Host "Downloading the Demucs weights (stems, 84 MB)..."
        # Meta's htdemucs, as converted for demucs.cpp (MIT)
        $url = "https://huggingface.co/datasets/Retrobear/demucs.cpp/resolve/8f58ac0491bbea657275bcd3e38af1ab3a27bfc9/ggml-model-htdemucs-4s-f16.bin"
        Invoke-WebRequest $url -OutFile "$tmp\htdemucs.bin" -UseBasicParsing
        if ((Get-FileHash "$tmp\htdemucs.bin" -Algorithm SHA256).Hash -ne "72B17C42D308982DDB5069BC3BF48B81A5AAC4CB6516E4366C0FA7CEF6DF0064") {
            throw "The Demucs weights failed their SHA-256 check"
        }
        New-Item -ItemType Directory -Force "$bin\stems" | Out-Null
        Copy-Item "$tmp\htdemucs.bin" "$bin\stems\ggml-model-htdemucs-4s-f16.bin" -Force
    }
    # MilkDrop: projectM and GLEW pinned like the rest; projectM's tarball is kept, as Lyrelight ships its source (the LGPL)
    $pins = @(
        @{ Name = "projectM 4.1.8"; Dir = "$root\deps\projectm"; Test = "libprojectM-4.1.8\src\libprojectM\ProjectM.cpp"; Keep = $true
           Url = "https://github.com/projectM-visualizer/projectm/releases/download/v4.1.8/libprojectM-4.1.8.tar.gz"
           Sha = "F72135E8B8E5FD807F908537255B41AC7BA4830309265E830CB756535487239E" },
        @{ Name = "GLEW 2.3.1"; Dir = "$root\deps\glew"; Test = "glew-2.3.1\src\glew.c"; Keep = $false
           Url = "https://github.com/nigels-com/glew/releases/download/glew-2.3.1/glew-2.3.1.tgz"
           Sha = "B64790F94B926ACD7E8F84C5D6000A86CB43967BD1E688B03089079799C9E889" })
    foreach ($p in $pins) {
        if (Test-Path (Join-Path $p.Dir $p.Test)) { continue }
        Write-Host "Downloading $($p.Name) (to compile MilkDrop with)..."
        $file = "$tmp\" + ($p.Url -split '/')[-1]
        Invoke-WebRequest $p.Url -OutFile $file -UseBasicParsing
        if ((Get-FileHash $file -Algorithm SHA256).Hash -ne $p.Sha) { throw "$($p.Name) failed its SHA-256 check" }
        New-Item -ItemType Directory -Force $p.Dir | Out-Null
        tar -xzf $file -C $p.Dir
        if ($LASTEXITCODE -ne 0) { throw "$($p.Name) couldn't be unpacked" }
        if ($p.Keep) { Copy-Item $file $p.Dir -Force }
    }
    # the presets have no licence (tools\milkdrop\README.md); the build checks every file against the manifest
    $packs = @(@{ Name = "cream-of-the-crop"; Repo = "presets-cream-of-the-crop"; Commit = "0180df21f5e0bd39b9060cc5de420ed2f1f9e509" },
               @{ Name = "texture-pack"; Repo = "presets-milkdrop-texture-pack"; Commit = "6368812f27bc747b517218fbf89d21d59afce4d9" })
    foreach ($k in $packs) {
        $dir = "$root\deps\milkdrop\$($k.Name)"
        if (Test-Path $dir) { continue }
        Write-Host "Downloading the MilkDrop presets: $($k.Name)..."
        $zip = "$tmp\$($k.Name).zip"
        Invoke-WebRequest "https://github.com/projectM-visualizer/$($k.Repo)/archive/$($k.Commit).zip" -OutFile $zip -UseBasicParsing
        $into = "$tmp\$($k.Name)"
        & "$root\.venv\Scripts\python.exe" -I -c "import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" $zip $into
        if ($LASTEXITCODE -ne 0) { throw "the $($k.Name) pack couldn't be unpacked" }
        $top = (Get-ChildItem -LiteralPath $into -Directory | Select-Object -First 1).FullName
        New-Item -ItemType Directory -Force "$root\deps\milkdrop" | Out-Null
        Move-Item -LiteralPath $top -Destination $dir
    }
    $haveIscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 7\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
                  "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ }
    if ($InstallerTools -and -not $haveIscc) {
        Write-Host "Downloading Inno Setup (official jrsoftware release)..."
        $rel = Invoke-RestMethod "https://api.github.com/repos/jrsoftware/issrc/releases/latest" -Headers $hdr
        $asset = $rel.assets | Where-Object { $_.name -match '^innosetup-[\d.]+-x64\.exe$' } | Select-Object -First 1
        $exe = "$tmp\$($asset.name)"
        Invoke-WebRequest $asset.browser_download_url -OutFile $exe
        if ((Get-AuthenticodeSignature $exe).Status -ne "Valid") { throw "Inno Setup download has no valid signature" }
        Start-Process $exe -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/SP-","/CURRENTUSER" -Wait
    }
    # GitHub CLI + MinGit (portable, per-user) so release.ps1 can publish to GitHub Releases
    $tools = @(
        @{ Name = "GitHub CLI"; Repo = "cli/cli"; Pattern = '^gh_[\d.]+_windows_amd64\.zip$'
           Dir = "$env:LOCALAPPDATA\Programs\GitHub CLI"; Bin = "bin"; Exe = "gh" },
        @{ Name = "Git (MinGit)"; Repo = "git-for-windows/git"; Pattern = '^MinGit-[\d.]+-64-bit\.zip$'
           Dir = "$env:LOCALAPPDATA\Programs\MinGit"; Bin = "cmd"; Exe = "git" })
    foreach ($t in $tools) {
        if (-not $InstallerTools -or (Get-Command $t.Exe -ErrorAction SilentlyContinue) -or
            (Test-Path (Join-Path $t.Dir "$($t.Bin)\$($t.Exe).exe"))) { continue }
        Write-Host "Downloading $($t.Name) (official $($t.Repo) release)..."
        $rel = Invoke-RestMethod "https://api.github.com/repos/$($t.Repo)/releases/latest" -Headers $hdr
        $asset = $rel.assets | Where-Object { $_.name -match $t.Pattern } | Select-Object -First 1
        $zip = "$tmp\$($asset.name)"
        Invoke-WebRequest $asset.browser_download_url -OutFile $zip
        $want = ("" + $asset.digest) -replace '^sha256:', ''
        if (-not $want -or (Get-FileHash $zip -Algorithm SHA256).Hash -ne $want.ToUpper()) {
            throw "$($t.Name) download failed its SHA-256 check"
        }
        Expand-Archive $zip -DestinationPath $t.Dir -Force
        $userPath = "" + [Environment]::GetEnvironmentVariable("Path", "User")
        $add = Join-Path $t.Dir $t.Bin
        if (($userPath -split ';') -notcontains $add) {
            [Environment]::SetEnvironmentVariable("Path", (($userPath.TrimEnd(';'), $add) -join ';'), "User")
        }
    }
} finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
& "$root\tools\build_egstem.ps1"
& "$root\tools\build_projectm.ps1"
& "$root\tools\copy_fonts.ps1"
Write-Host "Done. Start with:  .venv\Scripts\pythonw.exe run.pyw   (or run build.ps1 for Lyrelight.exe)"
