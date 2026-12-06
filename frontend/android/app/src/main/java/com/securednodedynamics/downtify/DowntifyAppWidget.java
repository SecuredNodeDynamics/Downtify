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
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.PorterDuff;
import android.graphics.PorterDuffXfermode;
import android.graphics.Rect;
import android.graphics.RectF;
import android.graphics.Shader;
import android.net.Uri;
import android.os.Build;
import android.support.v4.media.session.PlaybackStateCompat;
import android.util.TypedValue;
import android.view.KeyEvent;
import android.widget.RemoteViews;
import androidx.media.session.MediaButtonReceiver;
import androidx.palette.graphics.Palette;
import java.io.File;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Spotify-style now-playing home widget.
 *
 * Metadata/cover are pushed from the WebView via {@link WidgetBridgePlugin}.
 * Transport prefers a live WebView / Capgo media session so controls do not
 * foreground the app; cold start still opens {@link MainActivity}.
 */
public class DowntifyAppWidget extends AppWidgetProvider {

    private static final int DEFAULT_BG = 0xFF121212;
    private static final int COVER_SIZE_PX = 360;
    private static final float COVER_RADIUS_DP = 14f;
    private static final float CARD_RADIUS_DP = 24f;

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
            long mediaAction = PlaybackStateCompat.ACTION_PLAY_PAUSE;
            int keyCode = KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE;
            if (WidgetSnapshot.ACTION_NEXT.equals(action)) {
                cmd = "next";
                mediaAction = PlaybackStateCompat.ACTION_SKIP_TO_NEXT;
                keyCode = KeyEvent.KEYCODE_MEDIA_NEXT;
            } else if (WidgetSnapshot.ACTION_PREV.equals(action)) {
                cmd = "prev";
                mediaAction = PlaybackStateCompat.ACTION_SKIP_TO_PREVIOUS;
                keyCode = KeyEvent.KEYCODE_MEDIA_PREVIOUS;
            }

            WidgetSnapshot.setPendingAction(context, cmd, "player");
            if ("toggle".equals(cmd)) {
                optimisticallyTogglePlaying(context);
            }

            // Prefer in-process JS so controls never steal focus like Spotify.
            if (MainActivity.dispatchWidgetActionIfAlive(cmd, "player")) {
                return;
            }

            // Capgo MediaSessionService may still be alive while the activity is not.
            dispatchMediaButton(context, mediaAction, keyCode);

            // If we already have now-playing state, avoid foregrounding the app.
            // Tap artwork / empty area still opens the player when needed.
            if (WidgetSnapshot.prefs(context).getBoolean("has_track", false)) {
                return;
            }
            openApp(context, "player");
            return;
        }

        if (WidgetSnapshot.ACTION_OPEN.equals(action)) {
            String route = intent.getStringExtra(WidgetSnapshot.EXTRA_ROUTE);
            if (route == null || route.isEmpty()) route = "player";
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
        boolean hasCoverFile = prefs.getBoolean("has_cover_file", false);
        String coverUrl = prefs.getString("cover_url", "");
        int bgColor = prefs.getInt("bg_color", DEFAULT_BG);

        RemoteViews views = new RemoteViews(
            context.getPackageName(),
            R.layout.widget_downtify
        );

        if (title == null || title.trim().isEmpty()) {
            title = hasTrack
                ? "Unknown track"
                : context.getString(R.string.widget_nothing_playing);
        }
        if (artist == null || artist.trim().isEmpty()) {
            artist = hasTrack
                ? ""
                : context.getString(R.string.widget_idle_subtitle);
        }
        views.setTextViewText(R.id.widget_title, title);
        views.setTextViewText(R.id.widget_artist, artist);

        views.setImageViewResource(
            R.id.widget_play,
            playing ? R.drawable.ic_widget_pause : R.drawable.ic_widget_play
        );

        Bitmap bg = roundedCardBitmap(
            context,
            bgColor,
            CARD_RADIUS_DP,
            520,
            220
        );
        if (bg != null) {
            views.setImageViewBitmap(R.id.widget_bg, bg);
        }

        views.setOnClickPendingIntent(
            R.id.widget_root,
            openPending(context, "player", appWidgetId, 10)
        );
        views.setOnClickPendingIntent(
            R.id.widget_cover,
            openPending(context, "player", appWidgetId, 14)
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

        Bitmap coverBitmap = null;
        if (hasCoverFile) {
            coverBitmap = decodeCoverFile(context, WidgetSnapshot.coverFile(context));
        }
        if (coverBitmap != null) {
            views.setImageViewBitmap(R.id.widget_cover, coverBitmap);
            applyPaletteBackground(context, manager, appWidgetId, views, coverBitmap);
        } else {
            Bitmap fallback = roundedLauncherFallback(context);
            if (fallback != null) {
                views.setImageViewBitmap(R.id.widget_cover, fallback);
            } else {
                views.setImageViewResource(R.id.widget_cover, R.mipmap.ic_launcher);
            }
            manager.updateAppWidget(appWidgetId, views);
        }

        if (
            coverBitmap == null &&
            coverUrl != null &&
            coverUrl.startsWith("http")
        ) {
            final String url = coverUrl;
            COVER_EXEC.execute(() -> {
                Bitmap bitmap = downloadCover(context, url);
                if (bitmap == null) return;
                RemoteViews coverViews = new RemoteViews(
                    context.getPackageName(),
                    R.layout.widget_downtify
                );
                coverViews.setImageViewBitmap(R.id.widget_cover, bitmap);
                int tint = extractBackgroundColor(bitmap);
                WidgetSnapshot.prefs(context)
                    .edit()
                    .putInt("bg_color", tint)
                    .apply();
                Bitmap tintBg = roundedCardBitmap(
                    context,
                    tint,
                    CARD_RADIUS_DP,
                    520,
                    220
                );
                if (tintBg != null) {
                    coverViews.setImageViewBitmap(R.id.widget_bg, tintBg);
                }
                AppWidgetManager.getInstance(context).partiallyUpdateAppWidget(
                    appWidgetId,
                    coverViews
                );
            });
        }
    }

    private static void applyPaletteBackground(
        Context context,
        AppWidgetManager manager,
        int appWidgetId,
        RemoteViews views,
        Bitmap coverBitmap
    ) {
        int tint = extractBackgroundColor(coverBitmap);
        WidgetSnapshot.prefs(context).edit().putInt("bg_color", tint).apply();
        Bitmap tintBg = roundedCardBitmap(
            context,
            tint,
            CARD_RADIUS_DP,
            520,
            220
        );
        if (tintBg != null) {
            views.setImageViewBitmap(R.id.widget_bg, tintBg);
        }
        manager.updateAppWidget(appWidgetId, views);
    }

    private static void optimisticallyTogglePlaying(Context context) {
        SharedPreferences prefs = WidgetSnapshot.prefs(context);
        boolean playing = prefs.getBoolean("playing", false);
        prefs.edit().putBoolean("playing", !playing).apply();
        requestUpdate(context);
    }

    private static void dispatchMediaButton(
        Context context,
        long playbackAction,
        int keyCode
    ) {
        try {
            PendingIntent pi = MediaButtonReceiver.buildMediaButtonPendingIntent(
                context,
                playbackAction
            );
            if (pi != null) {
                pi.send();
                return;
            }
        } catch (Exception ignored) {
            // Fall through to key-event broadcast.
        }

        try {
            Intent down = new Intent(Intent.ACTION_MEDIA_BUTTON);
            down.setPackage(context.getPackageName());
            down.putExtra(
                Intent.EXTRA_KEY_EVENT,
                new KeyEvent(KeyEvent.ACTION_DOWN, keyCode)
            );
            context.sendBroadcast(down);

            Intent up = new Intent(Intent.ACTION_MEDIA_BUTTON);
            up.setPackage(context.getPackageName());
            up.putExtra(
                Intent.EXTRA_KEY_EVENT,
                new KeyEvent(KeyEvent.ACTION_UP, keyCode)
            );
            context.sendBroadcast(up);
        } catch (Exception ignored) {
            // Best-effort only; caller may cold-start the app.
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
            Intent.FLAG_ACTIVITY_REORDER_TO_FRONT
        );
        launch.putExtra(WidgetSnapshot.EXTRA_ROUTE, route);
        context.startActivity(launch);
    }

    private static Bitmap roundedLauncherFallback(Context context) {
        try {
            Bitmap raw = BitmapFactory.decodeResource(
                context.getResources(),
                R.mipmap.ic_launcher
            );
            if (raw == null) return null;
            Bitmap scaled = Bitmap.createScaledBitmap(
                raw,
                COVER_SIZE_PX,
                COVER_SIZE_PX,
                true
            );
            if (scaled != raw) raw.recycle();
            return roundCorners(context, scaled, COVER_RADIUS_DP);
        } catch (Exception ignored) {
            return null;
        }
    }

    private static Bitmap decodeCoverFile(Context context, File file) {
        if (file == null || !file.isFile()) return null;
        try {
            Bitmap raw = BitmapFactory.decodeFile(file.getAbsolutePath());
            if (raw == null) return null;
            Bitmap scaled = Bitmap.createScaledBitmap(
                raw,
                COVER_SIZE_PX,
                COVER_SIZE_PX,
                true
            );
            if (scaled != raw) raw.recycle();
            return roundCorners(context, scaled, COVER_RADIUS_DP);
        } catch (Exception ignored) {
            return null;
        }
    }

    private static Bitmap downloadCover(Context context, String coverUrl) {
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
                Bitmap scaled = Bitmap.createScaledBitmap(
                    raw,
                    COVER_SIZE_PX,
                    COVER_SIZE_PX,
                    true
                );
                if (scaled != raw) raw.recycle();
                return roundCorners(context, scaled, COVER_RADIUS_DP);
            }
        } catch (Exception ignored) {
            return null;
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private static int extractBackgroundColor(Bitmap bitmap) {
        if (bitmap == null) return DEFAULT_BG;
        try {
            Palette palette = Palette.from(bitmap).clearFilters().generate();
            // Prefer a still-colorful dark tint (Spotify-like), not near-black.
            int color = palette.getDarkVibrantColor(0);
            if (color == 0) color = palette.getVibrantColor(0);
            if (color == 0) color = palette.getMutedColor(0);
            if (color == 0) color = palette.getDarkMutedColor(DEFAULT_BG);
            return blendTowardBlack(color, 0.28f);
        } catch (Exception ignored) {
            return DEFAULT_BG;
        }
    }

    private static int blendTowardBlack(int color, float amount) {
        float t = Math.max(0f, Math.min(1f, amount));
        int r = Math.round(Color.red(color) * (1f - t));
        int g = Math.round(Color.green(color) * (1f - t));
        int b = Math.round(Color.blue(color) * (1f - t));
        return Color.rgb(r, g, b);
    }

    private static int lighten(int color, float amount) {
        float t = Math.max(0f, Math.min(1f, amount));
        int r = Math.round(Color.red(color) + (255 - Color.red(color)) * t);
        int g = Math.round(Color.green(color) + (255 - Color.green(color)) * t);
        int b = Math.round(Color.blue(color) + (255 - Color.blue(color)) * t);
        return Color.rgb(r, g, b);
    }

    private static Bitmap roundCorners(
        Context context,
        Bitmap source,
        float radiusDp
    ) {
        if (source == null) return null;
        float radius = TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP,
            radiusDp,
            context.getResources().getDisplayMetrics()
        );
        Bitmap output = Bitmap.createBitmap(
            source.getWidth(),
            source.getHeight(),
            Bitmap.Config.ARGB_8888
        );
        Canvas canvas = new Canvas(output);
        Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        Rect rect = new Rect(0, 0, source.getWidth(), source.getHeight());
        RectF rectF = new RectF(rect);
        canvas.drawARGB(0, 0, 0, 0);
        paint.setColor(Color.BLACK);
        canvas.drawRoundRect(rectF, radius, radius, paint);
        paint.setXfermode(new PorterDuffXfermode(PorterDuff.Mode.SRC_IN));
        canvas.drawBitmap(source, rect, rect, paint);
        if (output != source) source.recycle();
        return output;
    }

    private static Bitmap roundedCardBitmap(
        Context context,
        int color,
        float radiusDp,
        int widthDp,
        int heightDp
    ) {
        float density = context.getResources().getDisplayMetrics().density;
        int width = Math.max(1, Math.round(widthDp * density));
        int height = Math.max(1, Math.round(heightDp * density));
        float radius = radiusDp * density;
        int base = color | 0xFF000000;
        int top = lighten(base, 0.16f);
        int bottom = blendTowardBlack(base, 0.22f);

        Bitmap bitmap = Bitmap.createBitmap(
            width,
            height,
            Bitmap.Config.ARGB_8888
        );
        Canvas canvas = new Canvas(bitmap);
        Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        RectF rect = new RectF(0, 0, width, height);
        paint.setShader(
            new LinearGradient(
                0,
                0,
                width * 0.15f,
                height,
                top,
                bottom,
                Shader.TileMode.CLAMP
            )
        );
        canvas.drawRoundRect(rect, radius, radius, paint);

        // Soft top highlight for a glassier card edge.
        Paint shine = new Paint(Paint.ANTI_ALIAS_FLAG);
        shine.setShader(
            new LinearGradient(
                0,
                0,
                0,
                height * 0.45f,
                Color.argb(48, 255, 255, 255),
                Color.TRANSPARENT,
                Shader.TileMode.CLAMP
            )
        );
        canvas.drawRoundRect(rect, radius, radius, shine);

        // Subtle brand-green edge accent on the left.
        Paint accent = new Paint(Paint.ANTI_ALIAS_FLAG);
        accent.setColor(Color.argb(70, 46, 204, 113));
        canvas.drawRoundRect(
            new RectF(0, 0, Math.max(radius, density * 5f), height),
            radius,
            radius,
            accent
        );
        return bitmap;
    }
}
