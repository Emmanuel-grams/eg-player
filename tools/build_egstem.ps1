# Compiles egstem, the stem separator (shell\egstem.cpp with shell\demucs and Eigen from deps\eigen), into bin\stems twice:
# egstem-avx2.exe for processors with AVX2 and FMA (nearly all since 2015), egstem.exe for the others. Lyrelight picks one.
# Does nothing when both are newer than their source, unless -Force.
# Usage:  powershell -ExecutionPolicy Bypass -File tools\build_egstem.ps1 [-Force]
param([switch]$Force)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$py = "$root\.venv\Scripts\python.exe"
$eigen = "$root\deps\eigen"
$src = "$root\shell\demucs"
$out = "$root\bin\stems"
if (-not (Test-Path $py)) { throw "Run setup.ps1 first." }
if (-not (Test-Path "$eigen\Eigen\Dense")) { throw "deps\eigen missing - run setup.ps1 first." }
New-Item -ItemType Directory -Force $out | Out-Null

$sources = @(Get-ChildItem "$src\*.cpp", "$src\*.hpp") + (Get-Item "$root\shell\egstem.cpp")
$newest = ($sources | Measure-Object LastWriteTimeUtc -Maximum).Maximum
$builds = @(@{ Exe = "egstem-avx2.exe"; Cpu = "x86_64_v3" }, @{ Exe = "egstem.exe"; Cpu = "x86_64_v2" })
$todo = @($builds | Where-Object { $Force -or -not (Test-Path "$out\$($_.Exe)") -or (Get-Item "$out\$($_.Exe)").LastWriteTimeUtc -lt $newest })
if (-not $todo) { Write-Host "egstem is up to date"; return }

$work = Join-Path $env:TEMP ("lyrelight_egstem_" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force $work | Out-Null
try {
    $units = @(Get-ChildItem "$src\*.cpp") + (Get-Item "$root\shell\egstem.cpp")
    foreach ($b in $todo) {
        Write-Host "Compiling $($b.Exe) (a few minutes)..."
        $flags = @("-target", "x86_64-windows-gnu", "-mcpu=$($b.Cpu)", "-std=c++17", "-O2", "-DNDEBUG", "-fno-math-errno",
                   "-I$src", "-I$eigen", "-w")
        # each file on its own process: Eigen makes every one slow to compile
        $jobs = foreach ($u in $units) {
            $obj = "$work\$($b.Cpu)-$($u.BaseName).o"
            Start-Job -ArgumentList $py, $flags, $u.FullName, $obj -ScriptBlock {
                param($py, $flags, $file, $obj)
                $log = & $py -m ziglang c++ @flags -c $file -o $obj 2>&1
                [pscustomobject]@{ File = $file; Code = $LASTEXITCODE; Log = ($log | Out-String) }
            }
        }
        $results = $jobs | Wait-Job | Receive-Job
        $jobs | Remove-Job
        $bad = @($results | Where-Object { $_.Code -ne 0 })
        if ($bad) { throw "compiling $($bad[0].File) failed:`n$($bad[0].Log)" }
        $objs = $units | ForEach-Object { "$work\$($b.Cpu)-$($_.BaseName).o" }
        & $py -m ziglang c++ -target x86_64-windows-gnu -s -o "$work\$($b.Exe)" @objs -lshell32 -lpsapi
        if ($LASTEXITCODE -ne 0) { throw "linking $($b.Exe) failed" }
        Copy-Item "$work\$($b.Exe)" $out -Force
    }
    Write-Host "egstem built into bin\stems"
} finally {
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
}
