package com.securednodedynamics.downtify;

import android.content.Context;
import android.content.SharedPreferences;
import androidx.annotation.NonNull;
import androidx.annotation.Nullable;
import java.io.File;
import java.io.FileOutputStream;
import android.util.Base64;

/** Shared state between the Capacitor WebView and the media widget. */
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
    public static final String COVER_FILE = "widget_cover.jpg";

    private WidgetSnapshot() {}

    @NonNull
    public static SharedPreferences prefs(@NonNull Context context) {
        return context
            .getApplicationContext()
            .getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    @NonNull
    public static File coverFile(@NonNull Context context) {
        return new File(context.getApplicationContext().getCacheDir(), COVER_FILE);
    }

    public static void putSnapshot(
        @NonNull Context context,
        @Nullable String title,
        @Nullable String artist,
        boolean playing,
        boolean hasTrack,
        @Nullable String coverUrl,
        @Nullable String coverBase64
    ) {
        Context app = context.getApplicationContext();
        File existing = coverFile(app);
        String nextCoverUrl = coverUrl == null ? "" : coverUrl;
        String previousCoverUrl = prefs(app).getString("cover_url", "");
        if (previousCoverUrl == null) previousCoverUrl = "";
        boolean hasCoverFile = false;

        if (!hasTrack) {
            if (existing.isFile()) {
                // noinspection ResultOfMethodCallIgnored
                existing.delete();
            }
            nextCoverUrl = "";
        } else if (coverBase64 != null && !coverBase64.isEmpty()) {
            hasCoverFile = writeCoverBase64(app, coverBase64);
        } else if (!nextCoverUrl.equals(previousCoverUrl)) {
            // Track/cover changed but bytes are not ready yet — drop stale art.
            if (existing.isFile()) {
                // noinspection ResultOfMethodCallIgnored
                existing.delete();
            }
        } else {
            hasCoverFile = existing.isFile() && existing.length() > 0;
        }

        prefs(app)
            .edit()
            .putString("title", title == null ? "" : title)
            .putString("artist", artist == null ? "" : artist)
            .putBoolean("playing", playing)
            .putBoolean("has_track", hasTrack)
            .putString("cover_url", nextCoverUrl)
            .putBoolean("has_cover_file", hasCoverFile)
            .putLong("updated_at", System.currentTimeMillis())
            .apply();
    }

    private static boolean writeCoverBase64(
        @NonNull Context context,
        @NonNull String coverBase64
    ) {
        try {
            String raw = coverBase64.trim();
            int comma = raw.indexOf(',');
            if (raw.startsWith("data:") && comma > 0) {
                raw = raw.substring(comma + 1);
            }
            byte[] bytes = Base64.decode(raw, Base64.DEFAULT);
            if (bytes == null || bytes.length == 0) return false;
            File out = coverFile(context);
            try (FileOutputStream fos = new FileOutputStream(out)) {
                fos.write(bytes);
            }
            return out.isFile() && out.length() > 0;
        } catch (Exception ignored) {
            return false;
        }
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
