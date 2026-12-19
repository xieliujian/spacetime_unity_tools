#include <android/asset_manager.h>
#include <android/asset_manager_jni.h>
#include <android/log.h>
#include <cstdint>
#include <cstdio>
#include <jni.h>

// 日志 Tag 使用模块能力名，便于过滤原生资源读取日志。
constexpr const char* LOG_TAG = "AssetFile";

// 拷贝输出文件时复用固定大小栈缓冲区，避免额外堆分配。
constexpr int COPY_BUFFER_SIZE = 16 * 1024;

// JNI 初始化时写入的全局 AssetManager，后续 C# 调用直接复用它读取 APK 资源。
AAssetManager* g_AssetManager = nullptr;

// 原生库构建启用了隐藏可见性，显式导出 ABI 需要的符号。
#define ASSETFILE_EXPORT __attribute__((visibility("default")))

// 返回指定 APK assets 相对路径对应的文件长度，失败时返回 -1。
extern "C" ASSETFILE_EXPORT int AssetFile_GetAssetFileLen(const char* assetPath)
{
    // 路径为空或 Java 层尚未传入 AssetManager 时无法读取资源。
    if (assetPath == nullptr || g_AssetManager == nullptr)
    {
        __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "AssetFile assetManager is null");
        return -1;
    }

    // AASSET_MODE_UNKNOWN 让 Android 根据资源压缩状态选择读取方式。
    AAsset* asset = AAssetManager_open(g_AssetManager, assetPath, AASSET_MODE_UNKNOWN);
    if (asset == nullptr)
    {
        __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "AssetFile asset is null %s", assetPath);
        return -1;
    }

    // 参考 ABI 使用 int 长度，读取完成后立即关闭资源句柄。
    const int assetLength = static_cast<int>(AAsset_getLength(asset));
    AAsset_close(asset);
    return assetLength;
}

// 从指定偏移读取 APK assets 文件到调用方提供的非托管缓冲区。
extern "C" ASSETFILE_EXPORT int AssetFile_ReadAssetFile(const char* assetPath,
                                                          void* buffer,
                                                          int offset,
                                                          int length)
{
    // 参数非法时与参考二进制一致，直接返回失败且不记录日志。
    if (assetPath == nullptr || buffer == nullptr || offset < 0 || length < 1)
    {
        return -1;
    }

    // JNI 初始化尚未完成时不能访问 AAssetManager。
    if (g_AssetManager == nullptr)
    {
        __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "AssetFile assetManager is null");
        return -1;
    }

    // 打开失败时返回 -1，由 C# 调用方转换为读取失败。
    AAsset* asset = AAssetManager_open(g_AssetManager, assetPath, AASSET_MODE_UNKNOWN);
    if (asset == nullptr)
    {
        __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "AssetFile asset is null %s", assetPath);
        return -1;
    }

    const int assetLength = static_cast<int>(AAsset_getLength(asset));
    const uint64_t requestedEnd = static_cast<uint64_t>(offset) + static_cast<uint64_t>(length);
    const bool isLengthInvalid = assetLength < 1;
    const bool isRangeOverflow = requestedEnd > static_cast<uint64_t>(assetLength);

    // 空文件或越界读取时记录参数并关闭句柄，避免调用方读取未定义内存。
    if (isLengthInvalid || isRangeOverflow)
    {
        __android_log_print(ANDROID_LOG_INFO, LOG_TAG,
                            "AssetFile overflow %s offset:%d len:%d size:%d",
                            assetPath, offset, length, assetLength);
        AAsset_close(asset);
        return -1;
    }

    // 偏移为 0 时无需 seek，减少一次系统调用并保持顺序读优化。
    if (offset != 0)
    {
        (void)AAsset_seek(asset, offset, SEEK_SET);
    }

    const int readLength = AAsset_read(asset, buffer, static_cast<size_t>(length));
    AAsset_close(asset);
    return readLength;
}

// 把 APK assets 文件分块复制到目标路径，任一步失败都会清理不完整输出。
extern "C" ASSETFILE_EXPORT bool AssetFile_CopyAssetFile(const char* assetPath,
                                                           const char* destinationPath)
{
    // 源路径或目标路径为空时与参考二进制一致，直接返回 false。
    if (assetPath == nullptr || destinationPath == nullptr)
    {
        return false;
    }

    // 未注入 AssetManager 时无法打开 APK 内资源。
    if (g_AssetManager == nullptr)
    {
        __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "AssetFile assetManager is null");
        return false;
    }

    AAsset* asset = AAssetManager_open(g_AssetManager, assetPath, AASSET_MODE_UNKNOWN);
    if (asset == nullptr)
    {
        __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "AssetFile asset is null %s", assetPath);
        return false;
    }

    // 目标文件以二进制写模式创建；失败时只需关闭已打开的 asset。
    FILE* output = fopen(destinationPath, "wb");
    if (output == nullptr)
    {
        __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "AssetFile can not open file %s",
                            destinationPath);
        AAsset_close(asset);
        return false;
    }

    char buffer[COPY_BUFFER_SIZE];
    bool isCopySucceeded = true;
    while (true)
    {
        const int readSize = AAsset_read(asset, buffer, sizeof(buffer));
        // 读到文件结尾说明复制完成并跳出循环。
        if (readSize == 0)
        {
            break;
        }

        // 负数表示底层读取失败，记录源路径并结束复制。
        if (readSize < 0)
        {
            __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "AssetFile read asset error %s", assetPath);
            isCopySucceeded = false;
            break;
        }

        const size_t writtenSize = fwrite(buffer, 1, static_cast<size_t>(readSize), output);
        const bool isWriteCompleted = writtenSize == static_cast<size_t>(readSize);

        // 写入长度不一致说明磁盘空间或流状态异常，停止复制并走清理流程。
        if (!isWriteCompleted)
        {
            __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "AssetFile write file error %s",
                                destinationPath);
            isCopySucceeded = false;
            break;
        }
    }

    const int closeResult = fclose(output);

    // 关闭输出文件失败时认为目标内容不可信，后续删除已生成文件。
    if (closeResult != 0)
    {
        __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "AssetFile close file error %s",
                            destinationPath);
        isCopySucceeded = false;
    }

    AAsset_close(asset);

    // 复制失败时移除不完整目标文件，避免调用方误用半成品。
    if (!isCopySucceeded)
    {
        (void)remove(destinationPath);
    }

    return isCopySucceeded;
}

// Java AssetFileHandler 初始化时把 AssetManager 转换为 NDK 指针并保存到全局。
extern "C" ASSETFILE_EXPORT void JNICALL
Java_com_spacetime_core_AssetFileHandler_SetAssetManager(JNIEnv* environment,
                                                          jclass handlerClass,
                                                          jobject assetManager)
{
    (void)handlerClass;
    g_AssetManager = AAssetManager_fromJava(environment, assetManager);

    // 转换失败时输出失败日志，成功时保留兼容参考库的成功日志。
    if (g_AssetManager == nullptr)
    {
        __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "SetAssetManager failed");
        return;
    }

    __android_log_print(ANDROID_LOG_INFO, LOG_TAG, "SetAssetManager success");
}

// 显式声明 JNI 1.4 版本，与参考工程导出符号和行为保持一致。
extern "C" ASSETFILE_EXPORT jint JNICALL JNI_OnLoad(JavaVM* vm, void* reserved)
{
    (void)vm;
    (void)reserved;
    return JNI_VERSION_1_4;
}
