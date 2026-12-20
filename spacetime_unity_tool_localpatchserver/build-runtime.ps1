[CmdletBinding()]
param(
    [string]$OutputRoot = ""
)

$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path -LiteralPath $PSScriptRoot).Path
if ([string]::IsNullOrWhiteSpace($OutputRoot)) {
    $OutputRoot = Join-Path $repoRoot "dist"
}
$outputPath = [System.IO.Path]::GetFullPath($OutputRoot)
$windowsDir = Join-Path $outputPath "windows-amd64"
$macosDir = Join-Path $outputPath "macos-universal"

function Reset-BuildDirectory {
    param([string]$Target)
    $fullTarget = [System.IO.Path]::GetFullPath($Target)
    $expectedPrefix = $outputPath.TrimEnd([char[]]@('\', '/')) + [System.IO.Path]::DirectorySeparatorChar
    if (-not $fullTarget.StartsWith($expectedPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to clean path outside output root: $fullTarget"
    }
    if (Test-Path -LiteralPath $fullTarget) {
        Remove-Item -LiteralPath $fullTarget -Recurse -Force
    }
    New-Item -ItemType Directory -Path $fullTarget -Force | Out-Null
}

function Invoke-CrossBuild {
    param(
        [string]$TargetOS,
        [string]$TargetArch,
        [string]$OutputPath
    )
    $previousCGO = $env:CGO_ENABLED
    $previousOS = $env:GOOS
    $previousArch = $env:GOARCH
    try {
        $env:CGO_ENABLED = "0"
        $env:GOOS = $TargetOS
        $env:GOARCH = $TargetArch
        & go build -trimpath -ldflags "-s -w" -o $OutputPath ./cmd/server
        if ($LASTEXITCODE -ne 0) {
            throw "go build failed for $TargetOS/$TargetArch"
        }
    }
    finally {
        $env:CGO_ENABLED = $previousCGO
        $env:GOOS = $previousOS
        $env:GOARCH = $previousArch
    }
}

function Set-RuntimeAPIKey {
    param([string]$ConfigPath)
    $content = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8
    if (-not $content.Contains("REPLACE_WITH_RANDOM_API_KEY")) {
        throw "Runtime config is missing API key placeholder: $ConfigPath"
    }
    $bytes = New-Object byte[] 32
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $generator.GetBytes($bytes)
    }
    finally {
        $generator.Dispose()
    }
    $apiKey = [System.Convert]::ToBase64String($bytes)
    $updated = $content.Replace("REPLACE_WITH_RANDOM_API_KEY", $apiKey)
    [System.IO.File]::WriteAllText($ConfigPath, $updated, (New-Object System.Text.UTF8Encoding($false)))
}

Reset-BuildDirectory -Target $windowsDir
Reset-BuildDirectory -Target $macosDir

Invoke-CrossBuild -TargetOS "windows" -TargetArch "amd64" -OutputPath (Join-Path $windowsDir "patchserver-windows-amd64.exe")
Copy-Item -LiteralPath (Join-Path $repoRoot "deploy\windows\start_localpatchserver.bat") -Destination $windowsDir
Copy-Item -LiteralPath (Join-Path $repoRoot "deploy\windows\config.yaml") -Destination $windowsDir
Copy-Item -LiteralPath (Join-Path $repoRoot "deploy\windows\README.txt") -Destination $windowsDir

Invoke-CrossBuild -TargetOS "darwin" -TargetArch "arm64" -OutputPath (Join-Path $macosDir "patchserver-darwin-arm64")
Invoke-CrossBuild -TargetOS "darwin" -TargetArch "amd64" -OutputPath (Join-Path $macosDir "patchserver-darwin-amd64")
Copy-Item -LiteralPath (Join-Path $repoRoot "deploy\macos\start_localpatchserver.command") -Destination $macosDir
Copy-Item -LiteralPath (Join-Path $repoRoot "deploy\macos\config.yaml") -Destination $macosDir
Copy-Item -LiteralPath (Join-Path $repoRoot "deploy\macos\README.txt") -Destination $macosDir

foreach ($runtimeDir in @($windowsDir, $macosDir)) {
    New-Item -ItemType Directory -Path (Join-Path $runtimeDir "cache\hotupdate") -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $runtimeDir "logs") -Force | Out-Null
    Set-RuntimeAPIKey -ConfigPath (Join-Path $runtimeDir "config.yaml")
}

Write-Host "Windows runtime: $windowsDir"
Write-Host "macOS runtime:   $macosDir"
