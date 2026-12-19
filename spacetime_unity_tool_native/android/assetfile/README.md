# assetfile 原生文件读取

APK 内 `assets/` 的同步读取能力，供闪屏、配置和 Lua 脚本等需要即时读文件的场景使用。本模块位于 `spacetime_unity_tool_native/android/assetfile`，原生库由 C++ 源码构建，不再只依赖参考工程复制过来的二进制。

## 目录组成

| 路径 | 作用 |
| --- | --- |
| `cpp/assetfile.cpp` | 原生实现，提供 JNI 注入接口与三个 C ABI 文件读取函数 |
| `java/com/spacetime/core/AssetFileHandler.java` | Java 包装类，类名与 JNI 导出符号对应 |
| `prebuilt/<abi>/libspacetime_file.so` | 由构建脚本从源码生成的 Native 库 |
| `prebuilt/<abi>/libspacetime_file.so.meta` | Unity Android 原生库导入设置 |
| `build_assetfile.py` | 跨平台构建逻辑，编译 Java 与 C++、校验导出符号并同步产物 |
| `build.bat` | Windows 手动入口，转发参数到 `build_assetfile.py` |
| `build.sh` | macOS/Linux 手动入口，转发参数到 `build_assetfile.py` |

## 构建环境

- Android NDK：`D:/UnityAndroidTools/NDK/android-ndk-r23b`
- Android API：`22`，与 Unity 工程 `AndroidMinSdkVersion` 一致
- `android.jar`：`D:/AndroidSDK/SDK/platforms/android-30/android.jar`
- JDK：`C:/Program Files/Java/jdk-15`
- Python：3.10 或更高版本
- 默认 ABI：`arm64-v8a`、`armeabi-v7a`

上述路径均可通过环境变量或脚本参数覆盖。参考工程另有 `x86` 产物，本模块映射也支持 `x86` 与 `x86_64`，当前模板工程默认只构建并部署实际目标架构。

## 使用

统一使用短横线参数，`.bat` 与 `.sh` 只负责把参数原样转发给 Python。

Windows 完整构建 Java 与原生库并部署到模板工程：

```bat
build.bat
```

只重新构建原生库：

```bat
build.bat --skip-java
```

只验证构建，不覆盖 Unity 工程产物：

```bat
build.bat --skip-deploy --abis arm64-v8a,armeabi-v7a,x86
```

macOS/Linux 使用 `build.sh`：

```bash
chmod +x build.sh
./build.sh
./build.sh --skip-java
./build.sh --skip-deploy --abis arm64-v8a,armeabi-v7a,x86
```

指定工程、NDK 或 ABI：

```bat
build.bat --project-root D:/xieliujian/spacetime_game_template/client/project ^
  --ndk-root D:/UnityAndroidTools/NDK/android-ndk-r23b ^
  --abis arm64-v8a,armeabi-v7a
```

```bash
./build.sh \
  --project-root /path/to/spacetime_game_template/client/project \
  --ndk-root "$ANDROID_NDK_ROOT" \
  --abis arm64-v8a,armeabi-v7a
```

也可以直接运行 `python build_assetfile.py --help` 查看全部参数。未传 `--project-root` 时，脚本优先读取 `SPACETIME_GAME_PROJECT`，否则从独立工具仓库旁查找 `spacetime_game_template/client/project`。

支持的环境变量：

| 环境变量 | 作用 |
| --- | --- |
| `SPACETIME_GAME_PROJECT` | Unity 工程根目录 |
| `ANDROID_JAR` | `android.jar` 路径 |
| `JAVAC`、`JAR` | Java 编译和打包工具路径 |
| `ANDROID_NDK_ROOT`、`ANDROID_NDK_HOME` | Android NDK 根目录 |

## 构建流程

1. `build_assetfile.py` 按 Java 8 目标调用 `javac` 编译 `AssetFileHandler.java` 并生成 `spacetime-assetfile-handler.jar`。
2. 按 ABI 调用 NDK `clang++`，编译 `cpp/assetfile.cpp`，生成带 `libspacetime_file.so` SONAME 的共享库。
3. 原生库启用隐藏可见性并静态链接 C++ 运行库，只导出 ABI 所需符号，不引入 `libc++_shared.so` 依赖。
4. 使用 NDK `llvm-nm` 校验导出符号集合恰好为公开的五个符号，再把新库写入 `prebuilt/<abi>/`。
5. 把 `spacetime-assetfile-handler.jar` 与各 ABI 的 `.so`、`.meta` 同步到 Unity 工程的 `Assets/Plugins/Android/`。

## 原生接口

```text
JNI_OnLoad
Java_com_spacetime_core_AssetFileHandler_SetAssetManager
AssetFile_GetAssetFileLen
AssetFile_ReadAssetFile
AssetFile_CopyAssetFile
```

Java 层初始化时调用 `AssetFileHandler.SetAssetManager(AssetManager)`，JNI 使用 `AAssetManager_fromJava` 保存全局管理器。随后 C# 通过 `DllImport("spacetime_file")` 直接调用三个同步读取接口，不需要反复经过 Java 层。

`AssetFile_GetAssetFileLen` 返回资源长度，`AssetFile_ReadAssetFile` 支持指定偏移和长度读取到非托管内存，`AssetFile_CopyAssetFile` 按 16 KB 分块复制到目标文件。任一失败会返回 `-1`、`false` 或删除不完整的目标文件，并在 Logcat 中以 `AssetFile` Tag 输出原因。

## 与参考工程的关系

`F:/proj_se/develop/client/project` 只保留旧名 `liblrfile.so` 的编译产物，没有原生源码。本模块最初以参考库的导出符号、动态依赖、日志字符串和 ARM64/ARMv7 反汇编行为为基准补齐 C++ 源码，现已使用 `assetfile` 命名体系独立维护和重复构建。
