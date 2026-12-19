# lrfile 原生文件读取

APK 内 `assets/` 的同步读取能力，供闪屏、配置和 Lua 脚本等需要即时读文件的场景使用。本模块位于 `spacetime_unity_tool_native/android/lrfile`，原生库由 C++ 源码构建，不再只依赖参考工程复制过来的二进制。

## 目录组成

| 路径 | 作用 |
| --- | --- |
| `cpp/lrfile.cpp` | 原生实现，提供 JNI 注入接口与三个 C ABI 文件读取函数 |
| `java/com/lingren/gamety/LRFileHandler.java` | Java 包装类，类名与 JNI 导出符号对应 |
| `prebuilt/<abi>/liblrfile.so` | 由 `build.ps1` 从源码构建的 Native 库 |
| `prebuilt/<abi>/liblrfile.so.meta` | Unity Android 原生库导入设置 |
| `build.ps1` | 编译 Java 与 C++、校验导出符号并同步产物到 Unity 工程 |

## 构建环境

- Android NDK：`D:/UnityAndroidTools/NDK/android-ndk-r23b`
- Android API：`22`，与 Unity 工程 `AndroidMinSdkVersion` 一致
- `android.jar`：`D:/AndroidSDK/SDK/platforms/android-30/android.jar`
- JDK：`C:/Program Files/Java/jdk-15`
- 默认 ABI：`arm64-v8a`、`armeabi-v7a`

上述路径均可通过脚本参数覆盖。参考工程另有 `x86` 产物，本模块映射也支持 `x86` 与 `x86_64`，当前模板工程默认只构建并部署实际目标架构。

## 使用

完整构建 Java 与原生库并部署到模板工程：

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

只重新构建原生库：

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1 -SkipJava
```

只验证构建，不覆盖 Unity 工程产物：

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1 -SkipDeploy
```

指定工程、NDK 或 ABI：

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1 `
  -ProjectRoot D:/xieliujian/spacetime_game_template/client/project `
  -NdkRoot D:/UnityAndroidTools/NDK/android-ndk-r23b `
  -Abis arm64-v8a,armeabi-v7a
```

未传 `-ProjectRoot` 时，脚本优先读取环境变量 `SPACETIME_GAME_PROJECT`，否则从独立工具仓库旁查找 `spacetime_game_template/client/project`。

## 构建流程

1. 用 `javac` 按 Java 8 目标编译 `LRFileHandler.java` 并生成 `lrfile-handler.jar`。
2. 按 ABI 调用 NDK `clang++`，编译 `cpp/lrfile.cpp`，生成带 `liblrfile.so` SONAME 的共享库。
3. 原生库启用隐藏可见性并静态链接 C++ 运行库，只导出 ABI 所需符号，不引入 `libc++_shared.so` 依赖。
4. 使用 NDK `llvm-nm` 校验五个导出符号，再把新库写入 `prebuilt/<abi>/`。
5. 把 `lrfile-handler.jar` 与各 ABI 的 `.so`、`.meta` 同步到 Unity 工程的 `Assets/Plugins/Android/`。

## 原生接口

```text
JNI_OnLoad
Java_com_lingren_gamety_LRFileHandler_SetAssetManager
LRFile_GetAssetFileLen
LRFile_ReadAssetFile
LRFile_CopyAssetFile
```

Java 层初始化时调用 `LRFileHandler.SetAssetManager(AssetManager)`，JNI 使用 `AAssetManager_fromJava` 保存全局管理器。随后 C# 通过 `DllImport("lrfile")` 直接调用三个同步读取接口，不需要反复经过 Java 层。

`LRFile_GetAssetFileLen` 返回资源长度，`LRFile_ReadAssetFile` 支持指定偏移和长度读取到非托管内存，`LRFile_CopyAssetFile` 按 16 KB 分块复制到目标文件。任一失败会返回 `-1`、`false` 或删除不完整的目标文件，并在 Logcat 中以 `LRFile` Tag 输出原因。

## 与参考工程的关系

`F:/proj_se/develop/client/project` 只保留编译后的 `liblrfile.so`，没有原生源码。本模块以参考库的导出符号、动态依赖、日志字符串和 ARM64/ARMv7 反汇编行为为基准补齐 C++ 源码，使库可以由工具仓库独立维护和重复构建。
