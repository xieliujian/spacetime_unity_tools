package com.spacetime.sdkbase;

import android.app.Activity;
import android.content.Context;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Rect;
import android.os.Build;
import android.util.Log;
import android.view.DisplayCutout;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowManager;

import java.lang.reflect.Method;
import java.util.List;

/**
 * 刘海屏读取与全屏布局适配。
 *
 * <p>Android 9 及以上优先读取 DisplayCutout，旧系统按厂商接口兜底。返回值单位均为像素。</p>
 */
public final class ScreenAdaptation {
    private static final String TAG = "ScreenAdaptation";
    private static final int VIVO_NOTCH_FEATURE = 0x00000020;
    private static final String DISPLAY_NOTCH_STATUS = "display_notch_status";

    private ScreenAdaptation() {
    }

    /** 让 Activity 布局进入刘海区域，并隐藏系统栏。 */
    @SuppressWarnings("deprecation")
    public static void trySetFullScreen(Activity activity) {
        if (activity == null) {
            return;
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            WindowManager.LayoutParams attributes = activity.getWindow().getAttributes();
            attributes.layoutInDisplayCutoutMode =
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
            activity.getWindow().setAttributes(attributes);
        }
        View decorView = activity.getWindow().getDecorView();
        int flags = View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY;
        decorView.setSystemUiVisibility(flags);
    }

    /** 当前屏幕是否存在刘海或挖孔。 */
    public static boolean hasNotchInScreen(Activity activity) {
        if (activity == null) {
            return false;
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            DisplayCutout cutout = getDisplayCutout(activity);
            if (cutout != null) {
                List<Rect> rects = cutout.getBoundingRects();
                if (rects != null && !rects.isEmpty()) {
                    return true;
                }
            }
        }
        String manufacturer = getManufacturer();
        if (isHuawei(manufacturer)) {
            return hasHuaweiNotch(activity);
        }
        if (manufacturer.contains("xiaomi")) {
            return isXiaomiNotch();
        }
        if (manufacturer.contains("oppo")) {
            return hasOppoNotch(activity);
        }
        if (manufacturer.contains("vivo")) {
            return hasVivoNotch();
        }
        return false;
    }

    /** 返回刘海或安全区的最大单边像素值。 */
    public static int getNotchSize(Context context) {
        if (context == null) {
            return 0;
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P && context instanceof Activity) {
            int[] insets = getSafeAreaInsets((Activity) context);
            int size = Math.max(Math.max(insets[0], insets[1]), Math.max(insets[2], insets[3]));
            if (size > 0) {
                return size;
            }
        }
        return getVendorNotchSize(context);
    }

    /**
     * 返回安全区四边内缩，顺序为 left、top、right、bottom，单位为像素。
     */
    public static int[] getSafeAreaInsets(Activity activity) {
        int[] result = new int[] {0, 0, 0, 0};
        if (activity == null) {
            return result;
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            DisplayCutout cutout = getDisplayCutout(activity);
            if (cutout != null) {
                result[0] = cutout.getSafeInsetLeft();
                result[1] = cutout.getSafeInsetTop();
                result[2] = cutout.getSafeInsetRight();
                result[3] = cutout.getSafeInsetBottom();
                if (hasPositiveInset(result)) {
                    return result;
                }
            }
        }
        int side = getVendorNotchSize(activity);
        if (side > 0) {
            if (isLandscape(activity)) {
                result[0] = side;
                result[2] = side;
            } else {
                result[1] = side;
            }
        }
        return result;
    }

    /** 检查华为刘海开关。 */
    private static boolean hasHuaweiNotch(Context context) {
        try {
            Class<?> notchClass = context.getClassLoader()
                    .loadClass("com.huawei.android.util.HwNotchSizeUtil");
            Method hasNotch = notchClass.getMethod("hasNotchInScreen");
            Object value = hasNotch.invoke(notchClass);
            return value instanceof Boolean && (Boolean) value;
        } catch (Exception exception) {
            Log.w(TAG, "hasHuaweiNotch failed", exception);
            return false;
        }
    }

    /** 读取华为刘海尺寸，取宽高中较小值作为突出边。 */
    private static int getHuaweiNotchSize(Context context) {
        try {
            int notchStatus = android.provider.Settings.Secure.getInt(
                    context.getContentResolver(), DISPLAY_NOTCH_STATUS, 0);
            if (notchStatus == 1) {
                return 0;
            }
            Class<?> notchClass = context.getClassLoader()
                    .loadClass("com.huawei.android.util.HwNotchSizeUtil");
            Method getSize = notchClass.getMethod("getNotchSize");
            Object value = getSize.invoke(notchClass);
            if (!(value instanceof int[])) {
                return 0;
            }
            int[] size = (int[]) value;
            if (size.length < 2) {
                return 0;
            }
            return Math.min(size[0], size[1]);
        } catch (Exception exception) {
            Log.w(TAG, "getHuaweiNotchSize failed", exception);
            return 0;
        }
    }

    /** 小米通过系统属性标记刘海，尺寸用状态栏高度估算。 */
    private static boolean isXiaomiNotch() {
        String value = getSystemProperty("ro.miui.notch");
        return "1".equals(value);
    }

    /** OPPO 通过 PackageManager 标记异形屏。 */
    private static boolean hasOppoNotch(Context context) {
        PackageManager packageManager = context.getPackageManager();
        return packageManager.hasSystemFeature("com.oppo.feature.screen.heteromorphism");
    }

    /** OPPO 系统属性最后一个逗号后的数值作为刘海尺寸。 */
    private static int getOppoNotchSize() {
        String value = getSystemProperty("ro.oppo.screen.heteromorphism");
        if (value == null || value.isEmpty()) {
            return 0;
        }
        int lastComma = value.lastIndexOf(',');
        String lastToken = lastComma >= 0 ? value.substring(lastComma + 1) : value;
        try {
            return Integer.parseInt(lastToken);
        } catch (NumberFormatException exception) {
            Log.w(TAG, "getOppoNotchSize invalid: " + value);
            return 0;
        }
    }

    /** vivo 通过 FtFeature 标记刘海，尺寸用状态栏高度估算。 */
    private static boolean hasVivoNotch() {
        try {
            Class<?> featureClass = Class.forName("android.util.FtFeature");
            Method isFeatureSupport = featureClass.getMethod("isFeatureSupport", int.class);
            Object value = isFeatureSupport.invoke(featureClass, VIVO_NOTCH_FEATURE);
            return value instanceof Boolean && (Boolean) value;
        } catch (Exception exception) {
            Log.w(TAG, "hasVivoNotch failed", exception);
            return false;
        }
    }

    /** 按厂商读取刘海尺寸，未知厂商返回 0。 */
    private static int getVendorNotchSize(Context context) {
        String manufacturer = getManufacturer();
        if (isHuawei(manufacturer)) {
            return getHuaweiNotchSize(context);
        }
        if (manufacturer.contains("oppo")) {
            return getOppoNotchSize();
        }
        if (manufacturer.contains("xiaomi") || manufacturer.contains("vivo")) {
            return getStatusBarHeight(context);
        }
        return 0;
    }

    /** 获取状态栏高度，作为旧系统的保守估算。 */
    private static int getStatusBarHeight(Context context) {
        int resourceId = context.getResources()
                .getIdentifier("status_bar_height", "dimen", "android");
        if (resourceId <= 0) {
            return 0;
        }
        return context.getResources().getDimensionPixelSize(resourceId);
    }

    /** 读取 Android 9 的 DisplayCutout。 */
    private static DisplayCutout getDisplayCutout(Activity activity) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.P) {
            return null;
        }
        View decorView = activity.getWindow().getDecorView();
        WindowInsets insets = decorView.getRootWindowInsets();
        if (insets == null) {
            return null;
        }
        return insets.getDisplayCutout();
    }

    /** 判断当前是否横屏。 */
    private static boolean isLandscape(Activity activity) {
        int orientation = activity.getResources().getConfiguration().orientation;
        return orientation == Configuration.ORIENTATION_LANDSCAPE;
    }

    /** 判断四边是否存在正值。 */
    private static boolean hasPositiveInset(int[] insets) {
        return insets[0] > 0 || insets[1] > 0 || insets[2] > 0 || insets[3] > 0;
    }

    /** 读取系统属性，失败时返回空字符串。 */
    private static String getSystemProperty(String key) {
        try {
            Class<?> systemProperties = Class.forName("android.os.SystemProperties");
            Method get = systemProperties.getMethod("get", String.class);
            Object value = get.invoke(systemProperties, key);
            return value instanceof String ? (String) value : "";
        } catch (Exception exception) {
            Log.w(TAG, "getSystemProperty failed: " + key, exception);
            return "";
        }
    }

    /** 小写厂商名，兼容空值。 */
    private static String getManufacturer() {
        String manufacturer = Build.MANUFACTURER;
        return manufacturer == null ? "" : manufacturer.toLowerCase();
    }

    /** 华为和荣耀共用 HwNotchSizeUtil。 */
    private static boolean isHuawei(String manufacturer) {
        return manufacturer.contains("huawei") || manufacturer.contains("honor");
    }
}
