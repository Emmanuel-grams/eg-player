# Compiles projectM 4.1.8 (MilkDrop, LGPL 2.1, unchanged, from deps\projectm) with GLEW 2.3.1 (deps\glew) and Lyrelight's
# shell\egprojectm.cpp into bin\projectm\projectM-4.dll, with Zig like egstem. Its own DLL, so it can be replaced (the LGPL's way).
# Then puts the MilkDrop presets and textures into bin\milkdrop (tools\milkdrop_presets.py: the manifest, less what's removed).
# Does nothing when the DLL is newer than its sources, unless -Force.
# Usage:  powershell -ExecutionPolicy Bypass -File tools\build_projectm.ps1 [-Force]
param([switch]$Force)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$py = "$root\.venv\Scripts\python.exe"
$pm = "$root\deps\projectm\libprojectM-4.1.8"
$glew = "$root\deps\glew\glew-2.3.1"
$out = "$root\bin\projectm"
if (-not (Test-Path $py)) { throw "Run setup.ps1 first." }
if (-not (Test-Path "$pm\src\libprojectM\ProjectM.cpp")) { throw "deps\projectm missing - run setup.ps1 first." }
if (-not (Test-Path "$glew\src\glew.c")) { throw "deps\glew missing - run setup.ps1 first." }
New-Item -ItemType Directory -Force $out | Out-Null

& $py -I "$root\tools\milkdrop_presets.py" "$root"
if ($LASTEXITCODE -ne 0) { throw "the MilkDrop presets couldn't be put together" }

$lib = "$pm\src\libprojectM"
$units = @(Get-ChildItem -Recurse "$lib\Audio", "$lib\MilkdropPreset", "$lib\Renderer" -Include *.cpp) +
         @(Get-ChildItem "$lib\*.cpp" | Where-Object { $_.Name -ne "StaticLibDummy.cpp" }) +
         @(Get-ChildItem "$pm\vendor\hlslparser\src\*.cpp") +
         @(Get-ChildItem "$pm\vendor\SOIL2\*.c") +
         @(Get-ChildItem "$pm\vendor\projectm-eval\projectm-eval\*.c") + (Get-Item "$pm\vendor\projectm-eval\projectm-eval\api\projectm-eval.c") +
         (Get-Item "$glew\src\glew.c") + (Get-Item "$root\shell\egprojectm.cpp")
$newest = ($units + (Get-Item $PSCommandPath) + (Get-Item "$root\tools\projectm_gen.py") | Measure-Object LastWriteTimeUtc -Maximum).Maximum
if (-not $Force -and (Test-Path "$out\projectM-4.dll") -and (Get-Item "$out\projectM-4.dll").LastWriteTimeUtc -gt $newest) {
    Write-Host "projectM is up to date"; return
}

# compiled pieces are kept in build\projectm, so only what changed is compiled again
$work = "$root\build\projectm"
New-Item -ItemType Directory -Force "$work\gen" | Out-Null
$tools = ((Get-Item $PSCommandPath), (Get-Item "$root\tools\projectm_gen.py") | Measure-Object LastWriteTimeUtc -Maximum).Maximum
# what projectM's CMake would have written: headers, and its shaders as C++
& $py -I "$root\tools\projectm_gen.py" $pm "$work\gen"
if ($LASTEXITCODE -ne 0) { throw "projectM's generated files couldn't be written" }
$units += Get-Item "$work\gen\MilkdropStaticShaders.cpp"
$inc = @("-I$work\gen", "-I$pm\src\api\include", "-I$pm\src", "-I$lib", "-I$lib\Renderer", "-I$lib\MilkdropPreset", "-I$lib\Audio",
         "-I$pm\vendor", "-I$pm\vendor\hlslparser\src", "-I$pm\vendor\glm", "-I$pm\vendor\projectm-eval",
         "-I$pm\vendor\projectm-eval\projectm-eval\api", "-I$glew\include")
$defs = @("-DNOMINMAX", "-DWIN32_LEAN_AND_MEAN", "-DSTBI_NO_DDS", "-DGLEW_STATIC", "-DGLEW_NO_GLU", "-DPRJM_F_SIZE=8",
          "-DprojectM_api_EXPORTS", "-DNDEBUG")
$at_once = [Math]::Max(2, [Environment]::ProcessorCount - 2)     # not all at once: about 90 files, and the PC stays usable
$n = 0
$objs = @()
$jobs = @()
foreach ($u in $units) {
    $n += 1
    $obj = "$work\$n-$($u.BaseName).o"
    $objs += $obj
    if (-not $Force -and (Test-Path $obj) -and (Get-Item $obj).LastWriteTimeUtc -gt $u.LastWriteTimeUtc -and
        (Get-Item $obj).LastWriteTimeUtc -gt $tools) { continue }
    while (@(Get-Job -State Running | Where-Object { $_.Name -like "projectm-*" }).Count -ge $at_once) {
        Get-Job -State Running | Where-Object { $_.Name -like "projectm-*" } | Wait-Job -Any | Out-Null
    }
    if (-not $jobs) { Write-Host "Compiling projectM (a few minutes the first time)..." }
    $cpp = $u.Extension -eq ".cpp"
    $flags = @("-target", "x86_64-windows-gnu", "-O2", "-w", "-include", "$work\gen\pm_config.h") + $defs + $inc +
             $(if ($cpp) { @("-std=c++17") } else { @("-std=gnu11") })
    Remove-Item $obj -ErrorAction SilentlyContinue
    $jobs += Start-Job -Name "projectm-$($u.BaseName)" -ArgumentList $py, $flags, $u.FullName, $obj, $(if ($cpp) { "c++" } else { "cc" }) -ScriptBlock {
        param($py, $flags, $file, $obj, $tool)
        $log = & $py -m ziglang $tool @flags -c $file -o $obj 2>&1
        [pscustomobject]@{ File = $file; Obj = $obj; Code = $LASTEXITCODE; Log = ($log | Out-String) }
    }
}
if ($jobs) {
    $results = $jobs | Wait-Job | Receive-Job
    $jobs | Remove-Job
    $bad = @($results | Where-Object { $_.Code -ne 0 })
    foreach ($b in $bad) { Write-Host "compiling $($b.File) failed:`n$($b.Log)" }
    if ($bad) { throw "$($bad.Count) of projectM's files didn't compile" }
}
& $py -m ziglang c++ -target x86_64-windows-gnu -shared -s -o "$work\projectM-4.dll" @objs -lopengl32 -lgdi32
if ($LASTEXITCODE -ne 0) { throw "linking projectM-4.dll failed" }
Copy-Item "$work\projectM-4.dll" $out -Force
Write-Host "projectM built into bin\projectm"
