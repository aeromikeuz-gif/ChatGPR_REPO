param([string]$Python = "python")

$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} "Microsoft Visual Studio\Installer\vswhere.exe"
    if (-not (Test-Path $vswhere)) {
        throw "Install Visual Studio Build Tools with the C++ workload to build the EXE."
    }
    $visualStudio = & $vswhere -latest -products "*" -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (-not $visualStudio) {
        throw "Visual Studio C++ x64 build tools were not found."
    }

    $redist = Join-Path $visualStudio "VC\Redist\MSVC"
    $crt = Get-ChildItem "$redist\*\x64\Microsoft.VC*.CRT" -Directory |
        Sort-Object { [version]$_.Parent.Parent.Name } -Descending |
        Select-Object -First 1
    if (-not $crt) {
        throw "The Visual Studio x64 CRT redistributable was not found."
    }

    # LiteParse opens ONNX Runtime after the build, so PyInstaller cannot discover these imports.
    $runtimeDlls = @("msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll")
    $arguments = @("--noconfirm", "--onefile", "--windowed", "--collect-all", "liteparse", "--name", "OCR-Markdown")
    foreach ($dll in $runtimeDlls) {
        $file = Get-Item (Join-Path $crt.FullName $dll)
        $arguments += @("--add-binary", "$($file.FullName):.")
    }

    & $Python -m PyInstaller @arguments app.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE." }

    $archive = & $Python -m PyInstaller.utils.cliutils.archive_viewer -l dist/OCR-Markdown.exe
    if ($LASTEXITCODE -ne 0) { throw "Could not inspect the EXE archive." }
    foreach ($dll in $runtimeDlls) {
        if (-not ($archive -match "'${dll}'\s*$")) { throw "$dll is missing from the EXE." }
    }
}
finally {
    Pop-Location
}
