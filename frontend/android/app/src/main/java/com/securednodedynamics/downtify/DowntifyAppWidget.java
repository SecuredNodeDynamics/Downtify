package com.securednodedynamics.downtify;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;
import android.os.Build;
import android.widget.RemoteViews;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Home-screen widget: now playing + queue status + quick launches.
 *
 * Playback/metadata are pushed from the WebView via {@link WidgetBridgePlugin}.
 * Buttons enqueue actions that {@link MainActivity} delivers to JS.
 */
public class DowntifyAppWidget extends AppWidgetProvider {

    private static final ExecutorService COVER_EXEC =
        Executors.newSingleThreadExecutor();

    @Override
    public void onUpdate(
        Context context,
        AppWidgetManager appWidgetManager,
        int[] appWidgetIds
    ) {
        for (int id : appWidgetIds) {
            updateAppWidget(context, appWidgetManager, id);
        }
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        super.onReceive(context, intent);
        String action = intent != null ? intent.getAction() : null;
        if (action == null) return;

        if (WidgetSnapshot.ACTION_REFRESH.equals(action)) {
            requestUpdate(context);
            return;
        }

        if (
            WidgetSnapshot.ACTION_TOGGLE.equals(action) ||
            WidgetSnapshot.ACTION_NEXT.equals(action) ||
            WidgetSnapshot.ACTION_PREV.equals(action)
        ) {
            String cmd = "toggle";
            if (WidgetSnapshot.ACTION_NEXT.equals(action)) cmd = "next";
            if (WidgetSnapshot.ACTION_PREV.equals(action)) cmd = "prev";
            WidgetSnapshot.setPendingAction(context, cmd, null);
            openApp(context, "player");
            return;
        }

        if (WidgetSnapshot.ACTION_OPEN.equals(action)) {
            String route = intent.getStringExtra(WidgetSnapshot.EXTRA_ROUTE);
            if (route == null || route.isEmpty()) route = "home";
            WidgetSnapshot.setPendingAction(context, "open", route);
            openApp(context, route);
        }
    }

    static void requestUpdate(Context context) {
        AppWidgetManager manager = AppWidgetManager.getInstance(context);
        ComponentName name = new ComponentName(context, DowntifyAppWidget.class);
        int[] ids = manager.getAppWidgetIds(name);
        if (ids == null || ids.length == 0) return;
        Intent intent = new Intent(context, DowntifyAppWidget.class);
        intent.setAction(AppWidgetManager.ACTION_APPWIDGET_UPDATE);
        intent.putExtra(AppWidgetManager.EXTRA_APPWIDGET_IDS, ids);
        context.sendBroadcast(intent);
    }

    static void updateAppWidget(
        Context context,
        AppWidgetManager manager,
        int appWidgetId
    ) {
        SharedPreferences prefs = WidgetSnapshot.prefs(context);
        String title = prefs.getString("title", "");
        String artist = prefs.getString("artist", "");
        boolean playing = prefs.getBoolean("playing", false);
        boolean hasTrack = prefs.getBoolean("has_track", false);
        int queueCount = prefs.getInt("queue_count", 0);
        String queueLabel = prefs.getString("queue_label", "");
        boolean serverOk = prefs.getBoolean("server_ok", false);
        String coverUrl = prefs.getString("cover_url", "");

        RemoteViews views = new RemoteViews(
            context.getPackageName(),
            R.layout.widget_downtify
        );

        if (title == null || title.trim().isEmpty()) {
            title = hasTrack ? "Unknown track" : "Nothing playing";
        }
        if (artist == null) artist = "";
        views.setTextViewText(R.id.widget_title, title);
        views.setTextViewText(R.id.widget_artist, artist);

        String status;
        if (queueCount > 0) {
            status =
                queueCount +
                (queueCount == 1 ? " download" : " downloads");
            if (queueLabel != null && !queueLabel.trim().isEmpty()) {
                status += " · " + queueLabel.trim();
            }
        } else if (serverOk) {
            status = "Server connected · idle";
        } else {
            status = "Open Downtify to sync status";
        }
        views.setTextViewText(R.id.widget_status, status);

        views.setImageViewResource(
            R.id.widget_play,
            playing ? R.drawable.ic_widget_pause : R.drawable.ic_widget_play
        );

        views.setOnClickPendingIntent(
            R.id.widget_root,
            openPending(context, "player", appWidgetId, 10)
        );
        views.setOnClickPendingIntent(
            R.id.widget_play,
            actionPending(context, WidgetSnapshot.ACTION_TOGGLE, appWidgetId, 11)
        );
        views.setOnClickPendingIntent(
            R.id.widget_next,
            actionPending(context, WidgetSnapshot.ACTION_NEXT, appWidgetId, 12)
        );
        views.setOnClickPendingIntent(
            R.id.widget_prev,
            actionPending(context, WidgetSnapshot.ACTION_PREV, appWidgetId, 13)
        );
        views.setOnClickPendingIntent(
            R.id.widget_btn_search,
            openPending(context, "search", appWidgetId, 21)
        );
        views.setOnClickPendingIntent(
            R.id.widget_btn_library,
            openPending(context, "library", appWidgetId, 22)
        );
        views.setOnClickPendingIntent(
            R.id.widget_btn_downloads,
            openPending(context, "download", appWidgetId, 23)
        );
        views.setOnClickPendingIntent(
            R.id.widget_btn_monitor,
            openPending(context, "monitor", appWidgetId, 24)
        );

        views.setImageViewResource(R.id.widget_cover, R.mipmap.ic_launcher);
        manager.updateAppWidget(appWidgetId, views);

        if (coverUrl != null && coverUrl.startsWith("http")) {
            final String url = coverUrl;
            COVER_EXEC.execute(() -> {
                Bitmap bitmap = downloadCover(url);
                if (bitmap == null) return;
                RemoteViews coverViews = new RemoteViews(
                    context.getPackageName(),
                    R.layout.widget_downtify
                );
                coverViews.setImageViewBitmap(R.id.widget_cover, bitmap);
                AppWidgetManager.getInstance(context).partiallyUpdateAppWidget(
                    appWidgetId,
                    coverViews
                );
            });
        }
    }

    private static PendingIntent actionPending(
        Context context,
        String action,
        int appWidgetId,
        int requestCode
    ) {
        Intent intent = new Intent(context, DowntifyAppWidget.class);
        intent.setAction(action);
        intent.putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, appWidgetId);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            flags |= PendingIntent.FLAG_IMMUTABLE;
        }
        return PendingIntent.getBroadcast(
            context,
            requestCode + appWidgetId * 100,
            intent,
            flags
        );
    }

    private static PendingIntent openPending(
        Context context,
        String route,
        int appWidgetId,
        int requestCode
    ) {
        Intent intent = new Intent(context, DowntifyAppWidget.class);
        intent.setAction(WidgetSnapshot.ACTION_OPEN);
        intent.putExtra(WidgetSnapshot.EXTRA_ROUTE, route);
        intent.putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, appWidgetId);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            flags |= PendingIntent.FLAG_IMMUTABLE;
        }
        return PendingIntent.getBroadcast(
            context,
            requestCode + appWidgetId * 100,
            intent,
            flags
        );
    }

    private static void openApp(Context context, String route) {
        Intent launch = new Intent(context, MainActivity.class);
        launch.setAction(Intent.ACTION_VIEW);
        launch.setData(Uri.parse("downtify://open/" + route));
        launch.addFlags(
            Intent.FLAG_ACTIVITY_NEW_TASK |
            Intent.FLAG_ACTIVITY_SINGLE_TOP |
            Intent.FLAG_ACTIVITY_CLEAR_TOP
        );
        launch.putExtra(WidgetSnapshot.EXTRA_ROUTE, route);
        context.startActivity(launch);
    }

    private static Bitmap downloadCover(String coverUrl) {
        HttpURLConnection conn = null;
        try {
            URL url = new URL(coverUrl);
            conn = (HttpURLConnection) url.openConnection();
            conn.setConnectTimeout(4000);
            conn.setReadTimeout(4000);
            conn.setInstanceFollowRedirects(true);
            try (InputStream in = conn.getInputStream()) {
                Bitmap raw = BitmapFactory.decodeStream(in);
                if (raw == null) return null;
                int size = 256;
                return Bitmap.createScaledBitmap(raw, size, size, true);
            }
        } catch (Exception ignored) {
            return null;
        } finally {
            if (conn != null) conn.disconnect();
        }
    }
}
