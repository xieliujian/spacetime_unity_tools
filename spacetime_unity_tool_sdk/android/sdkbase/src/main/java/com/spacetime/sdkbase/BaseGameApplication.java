package com.spacetime.sdkbase;

import android.app.Application;
import android.content.Context;
import android.content.res.Configuration;
import android.util.Log;

/**
 * Android 进程入口，负责 SDK 启动钩子和 Application 生命周期分发。
 */
public class BaseGameApplication extends Application {
    private static final String TAG = "BaseGameApplication";
    private static BaseGameApplication sInstance;

    /** 返回当前进程的 Application 实例。 */
    public static BaseGameApplication getInstance() {
        return sInstance;
    }

    @Override
    protected void attachBaseContext(Context base) {
        super.attachBaseContext(base);
        sInstance = this;
        Log.i(TAG, "attachBaseContext");
    }

    @Override
    public void onCreate() {
        super.onCreate();
        Log.i(TAG, "onCreate");
        SdkStartup.notifyApplicationCreate(this);
    }

    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
    }

    @Override
    public void onTerminate() {
        super.onTerminate();
        if (sInstance == this) {
            sInstance = null;
        }
    }

    @Override
    public void onLowMemory() {
        super.onLowMemory();
    }

    @Override
    public void onTrimMemory(int level) {
        super.onTrimMemory(level);
    }
}
