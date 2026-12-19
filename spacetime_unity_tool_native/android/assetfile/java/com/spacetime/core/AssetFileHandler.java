package com.spacetime.core;

import android.content.res.AssetManager;

/**
 * APK 资产同步读取桥接类。
 * 原生实现由 libspacetime_file.so 提供，类名与导出符号 Java_com_spacetime_core_AssetFileHandler_SetAssetManager 对应。
 */
public class AssetFileHandler {
    static {
        System.loadLibrary("spacetime_file");
    }

    public static native void SetAssetManager(AssetManager assetManager);
}

