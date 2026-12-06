<#
.SYNOPSIS
构建 lrfile 的 Java 包装类，并把原生库同步到 Unity 工程。

.EXAMPLE
powershell -ExecutionPolicy Bypass -File build.ps1
.EXAMPLE
powershell -ExecutionPolicy Bypass -File build.ps1 -ProjectRoot D:/xieliujian/spacetime_game_template/client/project
#>
param(
    [string]$ProjectRoot = "",
    [string]$AndroidJar = "D:/AndroidSDK/SDK/platforms/android-30/android.jar",
    [string]$JavacPath = "C:/Program Files/Java/jdk-15/bin/javac.exe",
    [string]$JarPath = "C:/Program Files/Java/jdk-15/bin/jar.exe",
    [string]$JavaSourceDir = "java",
    [string]$PrebuiltDir = "prebuilt"
)

$ErrorActionPreference = "Stop"
$moduleRoot = $PSScriptRoot

if ([string]::IsNullOrEmpty($ProjectRoot)) {
    # 默认指向同级的模板工程，与 D:\xieliujian 下的目录结构一致
    $ProjectRoot = (Resolve-Path (Join-Path $moduleRoot "..\..\spacetime_game_template\client\project")).Path
}

$projectAssets = Join-Path $ProjectRoot "Assets"
$pluginsAndroid = Join-Path $projectAssets "Plugins/Android"
$libsRoot = Join-Path $pluginsAndroid "libs"
# 工程里可能还没有 Plugins/Android，这里直接创建
New-Item -ItemType Directory -Force -Path $pluginsAndroid | Out-Null

$isAndroidJarExists = Test-Path -LiteralPath $AndroidJar
if (-not $isAndroidJarExists) {
    throw "找不到 android.jar：$AndroidJar"
}

$buildRoot = Join-Path $env:TEMP "lrfile-build"
$classesDir = Join-Path $buildRoot "classes"
$jarFile = Join-Path $buildRoot "lrfile-handler.jar"
if (Test-Path -LiteralPath $buildRoot) {
    Remove-Item -LiteralPath $buildRoot -Recurse -Force
}

New-Item -ItemType Directory -Force -Path $classesDir | Out-Null

$javaFiles = Get-ChildItem -Path (Join-Path $moduleRoot $JavaSourceDir) -Recurse -Filter *.java | Select-Object -ExpandProperty FullName
if ($javaFiles.Count -eq 0) {
    throw "没有找到 Java 源码：$(Join-Path $moduleRoot $JavaSourceDir)"
}

# 编译包装类，目标 Java 8 以兼容 Unity 2022 的 Android 工具链
& $JavacPath -encoding UTF-8 -source 1.8 -target 1.8 -classpath $AndroidJar -d $classesDir $javaFiles
if ($LASTEXITCODE -ne 0) {
    throw "javac 编译失败"
}

& $JarPath cf $jarFile -C $classesDir .
if ($LASTEXITCODE -ne 0) {
    throw "jar 打包失败"
}

Copy-Item -LiteralPath $jarFile -Destination (Join-Path $pluginsAndroid "lrfile-handler.jar") -Force
Write-Host "已输出 $(Join-Path $pluginsAndroid 'lrfile-handler.jar')"

# 同步各 ABI 的原生库与 Unity 导入设置
$abiDirs = Get-ChildItem -Path (Join-Path $moduleRoot $PrebuiltDir) -Directory
foreach ($abiDir in $abiDirs) {
    $targetDir = Join-Path $libsRoot $abiDir.Name
    New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
    Copy-Item -Path (Join-Path $abiDir.FullName '*') -Destination $targetDir -Force
    Write-Host "已同步 $(Join-Path $targetDir '*.so')"
}

Write-Host "完成：$ProjectRoot"

