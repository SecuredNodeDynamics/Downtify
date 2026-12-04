package com.securednodedynamics.downtify;

import android.content.Context;
import android.content.SharedPreferences;
import androidx.annotation.NonNull;
import androidx.annotation.Nullable;

/** Shared state between the Capacitor WebView and the home-screen widget. */
public final class WidgetSnapshot {

    public static final String PREFS = "downtify_widget";
    public static final String ACTION_PREFIX =
        "com.securednodedynamics.downtify.widget.";

    public static final String ACTION_REFRESH = ACTION_PREFIX + "REFRESH";
    public static final String ACTION_TOGGLE = ACTION_PREFIX + "TOGGLE";
    public static final String ACTION_NEXT = ACTION_PREFIX + "NEXT";
    public static final String ACTION_PREV = ACTION_PREFIX + "PREV";
    public static final String ACTION_OPEN = ACTION_PREFIX + "OPEN";

    public static final String EXTRA_ROUTE = "route";

    private WidgetSnapshot() {}

    @NonNull
    public static SharedPreferences prefs(@NonNull Context context) {
        return context
            .getApplicationContext()
            .getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    public static void putSnapshot(
        @NonNull Context context,
        @Nullable String title,
        @Nullable String artist,
        boolean playing,
        boolean hasTrack,
        int queueCount,
        @Nullable String queueLabel,
        boolean serverOk,
        @Nullable String coverUrl
    ) {
        prefs(context)
            .edit()
            .putString("title", title == null ? "" : title)
            .putString("artist", artist == null ? "" : artist)
            .putBoolean("playing", playing)
            .putBoolean("has_track", hasTrack)
            .putInt("queue_count", Math.max(0, queueCount))
            .putString("queue_label", queueLabel == null ? "" : queueLabel)
            .putBoolean("server_ok", serverOk)
            .putString("cover_url", coverUrl == null ? "" : coverUrl)
            .putLong("updated_at", System.currentTimeMillis())
            .apply();
    }

    public static void setPendingAction(
        @NonNull Context context,
        @Nullable String action,
        @Nullable String route
    ) {
        prefs(context)
            .edit()
            .putString("pending_action", action == null ? "" : action)
            .putString("pending_route", route == null ? "" : route)
            .apply();
    }

    @NonNull
    public static String takePendingAction(@NonNull Context context) {
        SharedPreferences p = prefs(context);
        String action = p.getString("pending_action", "");
        if (action == null) action = "";
        if (!action.isEmpty()) {
            p.edit().putString("pending_action", "").apply();
        }
        return action;
    }

    @NonNull
    public static String takePendingRoute(@NonNull Context context) {
        SharedPreferences p = prefs(context);
        String route = p.getString("pending_route", "");
        if (route == null) route = "";
        if (!route.isEmpty()) {
            p.edit().putString("pending_route", "").apply();
        }
        return route;
    }
}
