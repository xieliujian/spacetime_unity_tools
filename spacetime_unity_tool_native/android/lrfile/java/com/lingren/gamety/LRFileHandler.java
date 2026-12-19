package com.lingren.gamety;

import android.content.res.AssetManager;

/**
 * APK 资产同步读取桥接类。
 * 原生实现由 liblrfile.so 提供，类名与导出符号 Java_com_lingren_gamety_LRFileHandler_SetAssetManager 对应。
 */
public class LRFileHandler {
    static {
        System.loadLibrary("lrfile");
    }

    public static native void SetAssetManager(AssetManager assetManager);
}

