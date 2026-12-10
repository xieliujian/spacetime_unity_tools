package com.spacetime.sdkbase;

import android.app.Activity;
import android.content.Intent;
import android.content.res.Configuration;
import android.os.Bundle;
import android.util.Log;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.Window;

import com.unity3d.player.IUnityPlayerLifecycleEvents;
import com.unity3d.player.MultiWindowSupport;
import com.unity3d.player.UnityPlayer;

/**
 * Android 启动 Activity，创建 UnityPlayer 并转发标准生命周期。
 */
public class BaseGameActivity extends Activity implements IUnityPlayerLifecycleEvents {
    private static final String TAG = "BaseGameActivity";
    private static BaseGameActivity sInstance;

    protected UnityPlayer mUnityPlayer;

    /** 返回当前 Activity 实例。 */
    public static BaseGameActivity getInstance() {
        return sInstance;
    }

    /** 返回当前 UnityPlayer，未创建时返回 null。 */
    public static UnityPlayer getUnityPlayer() {
        BaseGameActivity activity = sInstance;
        return activity == null ? null : activity.mUnityPlayer;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        super.onCreate(savedInstanceState);
        ScreenAdaptation.trySetFullScreen(this);
        sInstance = this;
        mUnityPlayer = new UnityPlayer(this);
        setContentView(mUnityPlayer);
        mUnityPlayer.requestFocus();
        SdkStartup.notifyActivityCreate(this);
    }

    @Override
    protected void onDestroy() {
        if (mUnityPlayer != null) {
            mUnityPlayer.destroy();
            mUnityPlayer = null;
        }
        if (sInstance == this) {
            sInstance = null;
        }
        super.onDestroy();
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (MultiWindowSupport.isInMultiWindowMode(this)) {
            return;
        }
        if (mUnityPlayer != null) {
            mUnityPlayer.onWindowFocusChanged(false);
            mUnityPlayer.pause();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (mUnityPlayer != null) {
            mUnityPlayer.resume();
        }
    }

    @Override
    public void onLowMemory() {
        super.onLowMemory();
        if (mUnityPlayer != null) {
            mUnityPlayer.lowMemory();
        }
    }

    @Override
    public void onTrimMemory(int level) {
        super.onTrimMemory(level);
        if (level == TRIM_MEMORY_RUNNING_CRITICAL && mUnityPlayer != null) {
            mUnityPlayer.lowMemory();
        }
    }

    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        if (mUnityPlayer != null) {
            mUnityPlayer.configurationChanged(newConfig);
        }
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (mUnityPlayer != null) {
            mUnityPlayer.windowFocusChanged(hasFocus);
        }
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        if (event.getAction() == KeyEvent.ACTION_MULTIPLE && mUnityPlayer != null) {
            return mUnityPlayer.injectEvent(event);
        }
        return super.dispatchKeyEvent(event);
    }

    @Override
    public boolean onKeyUp(int keyCode, KeyEvent event) {
        if (mUnityPlayer != null) {
            return mUnityPlayer.onKeyUp(keyCode, event);
        }
        return false;
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (mUnityPlayer != null) {
            return mUnityPlayer.onKeyDown(keyCode, event);
        }
        return false;
    }

    @Override
    public boolean onTouchEvent(MotionEvent event) {
        if (mUnityPlayer != null) {
            return mUnityPlayer.onTouchEvent(event);
        }
        return false;
    }

    @Override
    public boolean onGenericMotionEvent(MotionEvent event) {
        if (mUnityPlayer != null) {
            return mUnityPlayer.onGenericMotionEvent(event);
        }
        return false;
    }

    @Override
    public void onStop() {
        super.onStop();
        if (MultiWindowSupport.isInMultiWindowMode(this) && mUnityPlayer != null) {
            mUnityPlayer.onStop();
        }
    }

    @Override
    public void onStart() {
        super.onStart();
        if (MultiWindowSupport.isInMultiWindowMode(this) && mUnityPlayer != null) {
            mUnityPlayer.onStart();
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (mUnityPlayer != null) {
            mUnityPlayer.newIntent(intent);
        }
    }

    @Override
    public void onUnityPlayerUnloaded() {
        Log.i(TAG, "onUnityPlayerUnloaded");
        moveTaskToBack(true);
    }

    @Override
    public void onUnityPlayerQuitted() {
        Log.i(TAG, "onUnityPlayerQuitted");
    }

    @Override
    public void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        SdkStartup.notifyActivityResult(requestCode, resultCode, data);
    }

    @Override
    public void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
    }

    @Override
    public void onRequestPermissionsResult(
            int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        SdkStartup.notifyRequestPermissionsResult(requestCode, permissions, grantResults);
    }
}
