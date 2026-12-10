package com.spacetime.sdkbase;

import android.app.Activity;
import android.app.Application;
import android.content.Intent;

import java.util.concurrent.CopyOnWriteArrayList;

/**
 * SDK 启动生命周期注册表，支付、广告等渠道模块可在这里挂接初始化。
 */
public final class SdkStartup {
    private static final CopyOnWriteArrayList<Listener> LISTENERS = new CopyOnWriteArrayList<>();

    private SdkStartup() {
    }

    /** 注册渠道启动监听。 */
    public static void register(Listener listener) {
        if (listener != null && !LISTENERS.contains(listener)) {
            LISTENERS.add(listener);
        }
    }

    /** 注销渠道启动监听。 */
    public static void unregister(Listener listener) {
        if (listener != null) {
            LISTENERS.remove(listener);
        }
    }

    static void notifyApplicationCreate(Application application) {
        for (Listener listener : LISTENERS) {
            listener.onApplicationCreate(application);
        }
    }

    static void notifyActivityCreate(Activity activity) {
        for (Listener listener : LISTENERS) {
            listener.onActivityCreate(activity);
        }
    }

    static void notifyActivityResult(int requestCode, int resultCode, Intent data) {
        for (Listener listener : LISTENERS) {
            listener.onActivityResult(requestCode, resultCode, data);
        }
    }

    static void notifyRequestPermissionsResult(
            int requestCode, String[] permissions, int[] grantResults) {
        for (Listener listener : LISTENERS) {
            listener.onRequestPermissionsResult(requestCode, permissions, grantResults);
        }
    }

    /** 渠道模块实现该接口后，会在 Application 和 Activity 生命周期收到回调。 */
    public interface Listener {
        void onApplicationCreate(Application application);

        void onActivityCreate(Activity activity);

        default void onActivityResult(int requestCode, int resultCode, Intent data) {
        }

        default void onRequestPermissionsResult(
                int requestCode, String[] permissions, int[] grantResults) {
        }
    }
}
