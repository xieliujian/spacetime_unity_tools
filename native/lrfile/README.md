# lrfile 原生文件读取

APK 内 `assets/` 的同步读取能力，供闪屏等需要即时读文件的场景使用。

## 组成

| 路径 | 作用 |
| --- | --- |
| `java/com/lingren/gamety/LRFileHandler.java` | Java 包装类，类名必须与原生导出符号一致 |
| `prebuilt/<abi>/liblrfile.so` | 参考工程编译好的原生库，含对应 `.meta` 导入设置 |
| `build.ps1` | 编译 Java 包装类并同步产物到 Unity 工程 |

## 使用

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

默认工程目录是同级的 `..\..\spacetime_game_template\client\project`，也可以用 `-ProjectRoot` 指定。

脚本会做两件事：

1. 用 `javac` 对 `android.jar` 编译 Java 包装类，输出 `Assets/Plugins/Android/lrfile-handler.jar`。
2. 把 `prebuilt/<abi>` 下的 `.so` 与 `.meta` 复制到 `Assets/Plugins/Android/libs/<abi>/`。

## 原生接口

```text
Java_com_lingren_gamety_LRFileHandler_SetAssetManager
LRFile_GetAssetFileLen
LRFile_ReadAssetFile
LRFile_CopyAssetFile
```

调用顺序是先由 Java 侧把 `AssetManager` 传给原生库，再由 C# 用 `DllImport("lrfile")` 同步读写。

## 注意

当前只放 `arm64-v8a` 与 `armeabi-v7a` 两套二进制，与 Android 打包的目标架构保持一致。
需要新增架构时在 `prebuilt/` 下补目录和 `.meta`，脚本会自动同步。

