<#
.SYNOPSIS
从源码构建 lrfile 的 Java 包装类与 Android 原生库，并同步到 Unity 工程。

.EXAMPLE
powershell -ExecutionPolicy Bypass -File build.ps1
.EXAMPLE
powershell -ExecutionPolicy Bypass -File build.ps1 -SkipJava
.EXAMPLE
powershell -ExecutionPolicy Bypass -File build.ps1 -ProjectRoot D:/xieliujian/spacetime_game_template/client/project
#>
param(
    [string]$ProjectRoot = "",
    [string]$AndroidJar = "D:/AndroidSDK/SDK/platforms/android-30/android.jar",
    [string]$JavacPath = "C:/Program Files/Java/jdk-15/bin/javac.exe",
    [string]$JarPath = "C:/Program Files/Java/jdk-15/bin/jar.exe",
    [string]$NdkRoot = "D:/UnityAndroidTools/NDK/android-ndk-r23b",
    [string]$AndroidApiLevel = "22",
    [string]$Abis = "arm64-v8a,armeabi-v7a",
    [string]$JavaSourceDir = "java",
    [string]$NativeSourceFile = "cpp/lrfile.cpp",
    [string]$PrebuiltDir = "prebuilt",
    [switch]$SkipJava,
    [switch]$SkipNative,
    [switch]$SkipDeploy
)

$ErrorActionPreference = "Stop"
$moduleRoot = $PSScriptRoot
$prebuiltRoot = Join-Path $moduleRoot $PrebuiltDir
$buildRoot = Join-Path $env:TEMP ("lrfile-build-" + [Guid]::NewGuid().ToString("N"))
$isWindowsPlatform = [Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT
$isMacPlatform = [Environment]::OSVersion.Platform -eq [PlatformID]::MacOSX
$compilerSuffix = if ($isWindowsPlatform) { ".cmd" } else { "" }
$binarySuffix = if ($isWindowsPlatform) { ".exe" } else { "" }

# 没有指定工程时，优先使用独立工具仓库旁的同级模板工程。
if ([string]::IsNullOrEmpty($ProjectRoot) -and -not $SkipDeploy) {
    $toolRepoRoot = (Resolve-Path -LiteralPath (Join-Path $moduleRoot "..\..\..")).Path
    $toolRepoParent = Split-Path -Path $toolRepoRoot -Parent
    $projectCandidates = @(
        (Join-Path $toolRepoParent "spacetime_game_template\client\project"),
        (Join-Path $toolRepoParent "project")
    )
    $environmentProject = $env:SPACETIME_GAME_PROJECT
    if (-not [string]::IsNullOrEmpty($environmentProject)) {
        $projectCandidates = @($environmentProject) + $projectCandidates
    }

    foreach ($candidate in $projectCandidates) {
        if (Test-Path -LiteralPath $candidate) {
            $ProjectRoot = (Resolve-Path -LiteralPath $candidate).Path
            break
        }
    }

    if ([string]::IsNullOrEmpty($ProjectRoot)) {
        throw "找不到 Unity 工程，请通过 -ProjectRoot 或 SPACETIME_GAME_PROJECT 指定"
    }
}

if ($SkipJava -and $SkipNative) {
    throw "-SkipJava 与 -SkipNative 不能同时启用"
}

# 编译 Java 包装类并在临时目录生成 jar，再由部署阶段写入 Unity 工程。
function Build-JavaWrapper {
    if (-not (Test-Path -LiteralPath $AndroidJar)) {
        throw "找不到 android.jar：$AndroidJar"
    }

    $classesDir = Join-Path $buildRoot "java/classes"
    $jarFile = Join-Path $buildRoot "java/lrfile-handler.jar"
    New-Item -ItemType Directory -Force -Path $classesDir | Out-Null

    $javaSourceRoot = Join-Path $moduleRoot $JavaSourceDir
    $javaFiles = @(
        Get-ChildItem -LiteralPath $javaSourceRoot -Recurse -Filter *.java |
            Select-Object -ExpandProperty FullName
    )
    if ($javaFiles.Count -eq 0) {
        throw "没有找到 Java 源码：$javaSourceRoot"
    }

    # Java 8 字节码兼容 Unity 2022 Android 工具链。
    & $JavacPath -encoding UTF-8 -source 1.8 -target 1.8 -Xlint:-options `
        -classpath $AndroidJar -d $classesDir @javaFiles
    $javacExitCode = $LASTEXITCODE
    if ($javacExitCode -ne 0) {
        throw "javac 编译失败"
    }

    & $JarPath cf $jarFile -C $classesDir .
    $jarExitCode = $LASTEXITCODE
    if ($jarExitCode -ne 0) {
        throw "jar 打包失败"
    }

    Write-Host "已构建 $jarFile"
    return $jarFile
}

# 使用 NDK clang++ 为每个 ABI 构建 liblrfile.so 并覆盖工具仓库 prebuilt 产物。
function Build-NativeLibraries {
    $resolvedNdkRoot = (Resolve-Path -LiteralPath $NdkRoot).Path
    $toolchainHostTag = "linux-x86_64"
    if ($isWindowsPlatform) {
        $toolchainHostTag = "windows-x86_64"
    } elseif ($isMacPlatform) {
        $toolchainHostTag = "darwin-x86_64"
    }
    $ndkBinDir = Join-Path $resolvedNdkRoot "toolchains/llvm/prebuilt/$toolchainHostTag/bin"

    if (-not (Test-Path -LiteralPath $ndkBinDir)) {
        throw "找不到 NDK 工具链：$ndkBinDir"
    }

    $nativeSourcePath = Join-Path $moduleRoot $NativeSourceFile
    if (-not (Test-Path -LiteralPath $nativeSourcePath)) {
        throw "找不到原生源码：$nativeSourcePath"
    }

    # ABI 到 NDK clang 包装器的映射，API 级别与 Unity Android 最低版本保持一致。
    $compilerByAbi = @{
        "arm64-v8a" = "aarch64-linux-android${AndroidApiLevel}-clang++"
        "armeabi-v7a" = "armv7a-linux-androideabi${AndroidApiLevel}-clang++"
        "x86" = "i686-linux-android${AndroidApiLevel}-clang++"
        "x86_64" = "x86_64-linux-android${AndroidApiLevel}-clang++"
    }
    $requestedAbis = @(
        $Abis.Split(',', [StringSplitOptions]::RemoveEmptyEntries) |
            ForEach-Object { $_.Trim() } |
            Where-Object { -not [string]::IsNullOrEmpty($_) }
    )
    if ($requestedAbis.Count -eq 0) {
        throw "未指定需要构建的 ABI"
    }

    $llvmNmPath = Join-Path $ndkBinDir "llvm-nm$binarySuffix"
    $requiredSymbols = @(
        "JNI_OnLoad",
        "Java_com_lingren_gamety_LRFileHandler_SetAssetManager",
        "LRFile_CopyAssetFile",
        "LRFile_GetAssetFileLen",
        "LRFile_ReadAssetFile"
    )

    foreach ($abi in $requestedAbis) {
        $isAbiSupported = $compilerByAbi.ContainsKey($abi)
        if (-not $isAbiSupported) {
            throw "不支持的 ABI：$abi"
        }

        $compilerPath = Join-Path $ndkBinDir ($compilerByAbi[$abi] + $compilerSuffix)
        if (-not (Test-Path -LiteralPath $compilerPath)) {
            throw "找不到 NDK 编译器：$compilerPath"
        }

        $abiBuildDir = Join-Path $buildRoot "native/$abi"
        New-Item -ItemType Directory -Force -Path $abiBuildDir | Out-Null
        $builtLibrary = Join-Path $abiBuildDir "liblrfile.so"
        # 静态链接 C++ 运行库，避免额外依赖需要随包分发的 libc++_shared.so。
        $compilerArguments = @(
            "-shared",
            "-fPIC",
            "-std=c++17",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fvisibility=hidden",
            "-static-libstdc++",
            "-Wl,-soname,liblrfile.so",
            "-Wl,-s",
            $nativeSourcePath,
            "-llog",
            "-landroid",
            "-o",
            $builtLibrary
        )
        & $compilerPath @compilerArguments
        if ($LASTEXITCODE -ne 0) {
            throw "liblrfile.so 编译失败：$abi"
        }

        # 构建后核对动态导出符号，防止 ABI 契约被源码或链接选项意外破坏。
        $exportLines = @(& $llvmNmPath -D --defined-only $builtLibrary)
        if ($LASTEXITCODE -ne 0) {
            throw "无法读取 liblrfile.so 导出符号：$abi"
        }

        foreach ($symbol in $requiredSymbols) {
            $symbolPattern = "(^|\s)" + [regex]::Escape($symbol) + "$"
            $isExported = @($exportLines | Where-Object { $_ -match $symbolPattern }).Count -gt 0
            if (-not $isExported) {
                throw "$abi 缺少导出符号：$symbol"
            }
        }

        $abiPrebuiltDir = Join-Path $prebuiltRoot $abi
        New-Item -ItemType Directory -Force -Path $abiPrebuiltDir | Out-Null
        Copy-Item -LiteralPath $builtLibrary -Destination (Join-Path $abiPrebuiltDir "liblrfile.so") -Force
        Write-Host "已构建 $abi -> $(Join-Path $abiPrebuiltDir 'liblrfile.so')"
    }
}

try {
    New-Item -ItemType Directory -Force -Path $buildRoot | Out-Null
    $builtJar = ""

    if (-not $SkipJava) {
        $builtJar = Build-JavaWrapper
    }

    if (-not $SkipNative) {
        Build-NativeLibraries
    }

    if (-not $SkipDeploy) {
        $pluginsAndroid = Join-Path $ProjectRoot "Assets/Plugins/Android"
        $libsRoot = Join-Path $pluginsAndroid "libs"
        New-Item -ItemType Directory -Force -Path $pluginsAndroid | Out-Null

        # Java 包装类生成后覆盖 Unity 工程中的 jar。
        if (-not [string]::IsNullOrEmpty($builtJar)) {
            Copy-Item -LiteralPath $builtJar -Destination (Join-Path $pluginsAndroid "lrfile-handler.jar") -Force
            Write-Host "已部署 $(Join-Path $pluginsAndroid 'lrfile-handler.jar')"
        }

        # prebuilt 目录是唯一交付源，所有 ABI 及其 Unity .meta 一并同步。
        $abiDirs = @(Get-ChildItem -LiteralPath $prebuiltRoot -Directory)
        if ($abiDirs.Count -eq 0) {
            throw "没有可部署的 prebuilt ABI：$prebuiltRoot"
        }

        foreach ($abiDir in $abiDirs) {
            $targetDir = Join-Path $libsRoot $abiDir.Name
            New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
            Copy-Item -Path (Join-Path $abiDir.FullName "*") -Destination $targetDir -Force
            Write-Host "已部署 $(Join-Path $targetDir 'liblrfile.so')"
        }

        Write-Host "完成：$ProjectRoot"
    }
} finally {
    if (Test-Path -LiteralPath $buildRoot) {
        Remove-Item -LiteralPath $buildRoot -Recurse -Force
    }
}
