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
import android.graphics.Matrix;
import android.graphics.Paint;
import android.graphics.PorterDuff;
import android.graphics.PorterDuffXfermode;
import android.graphics.RadialGradient;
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
import java.io.File;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Spotify-style now-playing home widget.
 *
 * Metadata/cover are pushed from the WebView via {@link WidgetBridgePlugin}.
 * Active tracks use a blurred album-art background that crossfades on change.
 */
public class DowntifyAppWidget extends AppWidgetProvider {

    /** Sharp tile size; also feeds the blur path so backgrounds stay clean. */
    private static final int COVER_SIZE_PX = 720;
    private static final float COVER_RADIUS_DP = 14f;
    private static final float CARD_RADIUS_DP = 24f;
    private static final int BG_WIDTH_DP = 560;
    private static final int BG_HEIGHT_DP = 240;
    private static final int CROSSFADE_STEPS = 8;
    private static final long CROSSFADE_FRAME_MS = 42L;

    private static final ExecutorService COVER_EXEC =
        Executors.newSingleThreadExecutor();
    private static final AtomicInteger BG_GEN = new AtomicInteger(0);

    private static volatile Bitmap lastBackground;
    private static volatile String lastBackgroundKey = "";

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

            if (MainActivity.dispatchWidgetActionIfAlive(cmd, "player")) {
                return;
            }

            dispatchMediaButton(context, mediaAction, keyCode);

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

        bindClicks(context, views, appWidgetId);

        Bitmap coverBitmap = null;
        Bitmap coverSource = null;
        if (hasCoverFile) {
            coverSource = loadScaledCover(WidgetSnapshot.coverFile(context));
            if (coverSource != null) {
                coverBitmap = roundCorners(
                    context,
                    coverSource.copy(Bitmap.Config.ARGB_8888, false),
                    COVER_RADIUS_DP
                );
            }
        }

        String bgKey;
        Bitmap targetBg;
        if (coverBitmap != null && coverSource != null) {
            views.setImageViewBitmap(R.id.widget_cover, coverBitmap);
            bgKey = backgroundKey(title, artist, coverUrl, true);
            targetBg = blurredArtBackground(context, coverSource);
        } else {
            Bitmap fallback = roundedLauncherFallback(context);
            if (fallback != null) {
                views.setImageViewBitmap(R.id.widget_cover, fallback);
            } else {
                views.setImageViewResource(R.id.widget_cover, R.mipmap.ic_launcher);
            }
            bgKey = hasTrack
                ? backgroundKey(title, artist, coverUrl, false)
                : "idle";
            targetBg = brandedIdleBackground(context);
        }

        // Keep the previous art on screen while the crossfade runs.
        Bitmap immediateBg = lastBackground != null ? lastBackground : targetBg;
        if (immediateBg != null) {
            views.setImageViewBitmap(R.id.widget_bg, immediateBg);
        }
        manager.updateAppWidget(appWidgetId, views);

        if (targetBg != null) {
            transitionBackground(context, targetBg, bgKey);
        }

        if (
            coverBitmap == null &&
            hasTrack &&
            coverUrl != null &&
            coverUrl.startsWith("http")
        ) {
            final String url = coverUrl;
            final String trackTitle = title;
            final String trackArtist = artist;
            COVER_EXEC.execute(() -> {
                Bitmap source = downloadCoverSource(url);
                if (source == null) return;
                Bitmap rounded = roundCorners(
                    context,
                    source.copy(Bitmap.Config.ARGB_8888, false),
                    COVER_RADIUS_DP
                );
                Bitmap artBg = blurredArtBackground(context, source);
                String key = backgroundKey(trackTitle, trackArtist, url, true);
                if (rounded != null) {
                    RemoteViews coverViews = new RemoteViews(
                        context.getPackageName(),
                        R.layout.widget_downtify
                    );
                    coverViews.setImageViewBitmap(R.id.widget_cover, rounded);
                    pushCoverToAll(context, coverViews);
                }
                if (artBg != null) {
                    transitionBackground(context, artBg, key);
                }
            });
        }
    }

    private static void bindClicks(
        Context context,
        RemoteViews views,
        int appWidgetId
    ) {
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
    }

    private static String backgroundKey(
        String title,
        String artist,
        String coverUrl,
        boolean hasArt
    ) {
        return (hasArt ? "art:" : "plain:") +
        String.valueOf(title) +
        "|" +
        String.valueOf(artist) +
        "|" +
        String.valueOf(coverUrl);
    }

    private static void transitionBackground(
        Context context,
        Bitmap nextBg,
        String nextKey
    ) {
        if (nextBg == null) return;
        Bitmap from = lastBackground;
        if (from == null || nextKey.equals(lastBackgroundKey)) {
            lastBackground = nextBg;
            lastBackgroundKey = nextKey;
            pushBackgroundToAll(context, nextBg);
            return;
        }

        final int generation = BG_GEN.incrementAndGet();
        final Bitmap start = from;
        final Bitmap end = nextBg;
        COVER_EXEC.execute(() -> {
            Bitmap previousFrame = null;
            for (int step = 1; step <= CROSSFADE_STEPS; step++) {
                if (generation != BG_GEN.get()) {
                    if (previousFrame != null && previousFrame != start && previousFrame != end) {
                        previousFrame.recycle();
                    }
                    return;
                }
                float t = step / (float) CROSSFADE_STEPS;
                float eased = t * t * (3f - 2f * t);
                Bitmap frame = blendBitmaps(start, end, eased);
                if (frame == null) continue;
                pushBackgroundToAll(context, frame);
                if (
                    previousFrame != null &&
                    previousFrame != start &&
                    previousFrame != end &&
                    previousFrame != frame
                ) {
                    previousFrame.recycle();
                }
                previousFrame = frame;
                try {
                    Thread.sleep(CROSSFADE_FRAME_MS);
                } catch (InterruptedException ignored) {
                    Thread.currentThread().interrupt();
                    return;
                }
            }
            if (generation != BG_GEN.get()) return;
            lastBackground = end;
            lastBackgroundKey = nextKey;
            pushBackgroundToAll(context, end);
            if (
                previousFrame != null &&
                previousFrame != start &&
                previousFrame != end
            ) {
                previousFrame.recycle();
            }
        });
    }

    private static void pushBackgroundToAll(Context context, Bitmap bg) {
        if (bg == null) return;
        AppWidgetManager manager = AppWidgetManager.getInstance(context);
        ComponentName name = new ComponentName(context, DowntifyAppWidget.class);
        int[] ids = manager.getAppWidgetIds(name);
        if (ids == null || ids.length == 0) return;
        RemoteViews views = new RemoteViews(
            context.getPackageName(),
            R.layout.widget_downtify
        );
        views.setImageViewBitmap(R.id.widget_bg, bg);
        for (int id : ids) {
            manager.partiallyUpdateAppWidget(id, views);
        }
    }

    private static void pushCoverToAll(Context context, RemoteViews coverViews) {
        AppWidgetManager manager = AppWidgetManager.getInstance(context);
        ComponentName name = new ComponentName(context, DowntifyAppWidget.class);
        int[] ids = manager.getAppWidgetIds(name);
        if (ids == null) return;
        for (int id : ids) {
            manager.partiallyUpdateAppWidget(id, coverViews);
        }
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

    private static Bitmap loadScaledCover(File file) {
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
            return scaled;
        } catch (Exception ignored) {
            return null;
        }
    }

    private static Bitmap downloadCoverSource(String coverUrl) {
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
                return scaled;
            }
        } catch (Exception ignored) {
            return null;
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private static Bitmap blurredArtBackground(Context context, Bitmap cover) {
        if (cover == null) return brandedIdleBackground(context);
        float density = context.getResources().getDisplayMetrics().density;
        int width = Math.max(1, Math.round(BG_WIDTH_DP * density));
        int height = Math.max(1, Math.round(BG_HEIGHT_DP * density));
        float radius = CARD_RADIUS_DP * density;

        // 1) Center-crop into the wide widget aspect — never stretch square art.
        Bitmap cropped = centerCropToSize(cover, width, height);

        // 2) Soft blur at a higher working resolution so upscaling stays clean.
        Bitmap soft = softBlur(cropped, width, height);
        if (soft != cropped) cropped.recycle();

        Bitmap output = Bitmap.createBitmap(
            width,
            height,
            Bitmap.Config.ARGB_8888
        );
        Canvas canvas = new Canvas(output);
        RectF rect = new RectF(0, 0, width, height);

        // Clip to rounded card.
        Bitmap clipped = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888);
        Canvas clipCanvas = new Canvas(clipped);
        Paint clipPaint = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG);
        clipPaint.setColor(Color.BLACK);
        clipCanvas.drawRoundRect(rect, radius, radius, clipPaint);
        clipPaint.setXfermode(new PorterDuffXfermode(PorterDuff.Mode.SRC_IN));
        clipCanvas.drawBitmap(soft, null, rect, clipPaint);
        if (soft != cover) soft.recycle();

        canvas.drawBitmap(clipped, 0, 0, null);
        clipped.recycle();

        // Soft dark veil — keep art visible, keep text readable.
        Paint veil = new Paint(Paint.ANTI_ALIAS_FLAG);
        veil.setShader(
            new LinearGradient(
                0,
                0,
                width * 0.35f,
                height,
                Color.argb(120, 8, 12, 14),
                Color.argb(160, 4, 8, 10),
                Shader.TileMode.CLAMP
            )
        );
        canvas.drawRoundRect(rect, radius, radius, veil);

        Paint glow = new Paint(Paint.ANTI_ALIAS_FLAG);
        glow.setShader(
            new RadialGradient(
                width * 0.18f,
                height * 0.2f,
                Math.max(width, height) * 0.5f,
                Color.argb(36, 46, 204, 113),
                Color.TRANSPARENT,
                Shader.TileMode.CLAMP
            )
        );
        canvas.drawRoundRect(rect, radius, radius, glow);
        return output;
    }

    /** Scale source to fill width×height, cropping overflow (no stretch). */
    private static Bitmap centerCropToSize(Bitmap source, int width, int height) {
        Bitmap out = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(out);
        Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG);
        float scale = Math.max(
            width / (float) source.getWidth(),
            height / (float) source.getHeight()
        );
        float dx = (width - source.getWidth() * scale) * 0.5f;
        float dy = (height - source.getHeight() * scale) * 0.5f;
        Matrix matrix = new Matrix();
        matrix.setScale(scale, scale);
        matrix.postTranslate(dx, dy);
        canvas.drawBitmap(source, matrix, paint);
        return out;
    }

    /**
     * Smooth downscale → light box blur → filtered upscale. Looks soft without
     * the blocky 28×28 crush that made backgrounds grainy/pixelated.
     */
    private static Bitmap softBlur(Bitmap source, int width, int height) {
        // Work near half-res, then blur a modestly reduced plate so the final
        // upscale stays silky instead of blocky.
        int workW = Math.max(160, (width * 2) / 3);
        int workH = Math.max(80, (height * 2) / 3);
        Bitmap work = source.getWidth() == workW && source.getHeight() == workH
            ? source
            : Bitmap.createScaledBitmap(source, workW, workH, true);

        int blurW = Math.max(80, workW / 2);
        int blurH = Math.max(40, workH / 2);
        Bitmap small = Bitmap.createScaledBitmap(work, blurW, blurH, true);
        if (work != source) work.recycle();

        Bitmap blurred = boxBlur(small, 3);
        if (blurred != small) small.recycle();

        // Intermediate upscale reduces ringing before the final size.
        int midW = Math.max(blurW, (width * 3) / 4);
        int midH = Math.max(blurH, (height * 3) / 4);
        Bitmap mid = Bitmap.createScaledBitmap(blurred, midW, midH, true);
        if (mid != blurred) blurred.recycle();

        Bitmap soft = Bitmap.createScaledBitmap(mid, width, height, true);
        if (soft != mid) mid.recycle();
        return soft;
    }

    /** Separable box blur — fast enough for the reduced working bitmap. */
    private static Bitmap boxBlur(Bitmap src, int radius) {
        if (src == null || radius < 1) return src;
        int w = src.getWidth();
        int h = src.getHeight();
        int[] pix = new int[w * h];
        int[] out = new int[w * h];
        src.getPixels(pix, 0, w, 0, 0, w, h);

        int div = radius * 2 + 1;
        for (int y = 0; y < h; y++) {
            int r = 0, g = 0, b = 0;
            int row = y * w;
            for (int i = -radius; i <= radius; i++) {
                int p = pix[row + clamp(i, 0, w - 1)];
                r += (p >> 16) & 0xff;
                g += (p >> 8) & 0xff;
                b += p & 0xff;
            }
            for (int x = 0; x < w; x++) {
                out[row + x] =
                    (0xff << 24) |
                    ((r / div) << 16) |
                    ((g / div) << 8) |
                    (b / div);
                int p1 = pix[row + clamp(x + radius + 1, 0, w - 1)];
                int p2 = pix[row + clamp(x - radius, 0, w - 1)];
                r += ((p1 >> 16) & 0xff) - ((p2 >> 16) & 0xff);
                g += ((p1 >> 8) & 0xff) - ((p2 >> 8) & 0xff);
                b += (p1 & 0xff) - (p2 & 0xff);
            }
        }

        for (int x = 0; x < w; x++) {
            int r = 0, g = 0, b = 0;
            for (int i = -radius; i <= radius; i++) {
                int p = out[clamp(i, 0, h - 1) * w + x];
                r += (p >> 16) & 0xff;
                g += (p >> 8) & 0xff;
                b += p & 0xff;
            }
            for (int y = 0; y < h; y++) {
                pix[y * w + x] =
                    (0xff << 24) |
                    ((r / div) << 16) |
                    ((g / div) << 8) |
                    (b / div);
                int p1 = out[clamp(y + radius + 1, 0, h - 1) * w + x];
                int p2 = out[clamp(y - radius, 0, h - 1) * w + x];
                r += ((p1 >> 16) & 0xff) - ((p2 >> 16) & 0xff);
                g += ((p1 >> 8) & 0xff) - ((p2 >> 8) & 0xff);
                b += (p1 & 0xff) - (p2 & 0xff);
            }
        }

        Bitmap result = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888);
        result.setPixels(pix, 0, w, 0, 0, w, h);
        return result;
    }

    private static int clamp(int value, int min, int max) {
        return Math.max(min, Math.min(max, value));
    }

    private static Bitmap brandedIdleBackground(Context context) {
        float density = context.getResources().getDisplayMetrics().density;
        int width = Math.max(1, Math.round(BG_WIDTH_DP * density));
        int height = Math.max(1, Math.round(BG_HEIGHT_DP * density));
        float radius = CARD_RADIUS_DP * density;

        Bitmap bitmap = Bitmap.createBitmap(
            width,
            height,
            Bitmap.Config.ARGB_8888
        );
        Canvas canvas = new Canvas(bitmap);
        RectF rect = new RectF(0, 0, width, height);

        Paint base = new Paint(Paint.ANTI_ALIAS_FLAG);
        base.setShader(
            new LinearGradient(
                0,
                0,
                width,
                height,
                Color.rgb(16, 24, 32),
                Color.rgb(7, 20, 12),
                Shader.TileMode.CLAMP
            )
        );
        canvas.drawRoundRect(rect, radius, radius, base);

        Paint glow = new Paint(Paint.ANTI_ALIAS_FLAG);
        glow.setShader(
            new RadialGradient(
                width * 0.78f,
                height * 0.2f,
                Math.max(width, height) * 0.62f,
                Color.argb(70, 46, 204, 113),
                Color.TRANSPARENT,
                Shader.TileMode.CLAMP
            )
        );
        canvas.drawRoundRect(rect, radius, radius, glow);

        Paint glow2 = new Paint(Paint.ANTI_ALIAS_FLAG);
        glow2.setShader(
            new RadialGradient(
                width * 0.12f,
                height * 0.85f,
                Math.max(width, height) * 0.45f,
                Color.argb(40, 46, 204, 113),
                Color.TRANSPARENT,
                Shader.TileMode.CLAMP
            )
        );
        canvas.drawRoundRect(rect, radius, radius, glow2);

        Paint sheen = new Paint(Paint.ANTI_ALIAS_FLAG);
        sheen.setShader(
            new LinearGradient(
                0,
                0,
                0,
                height * 0.5f,
                Color.argb(36, 255, 255, 255),
                Color.TRANSPARENT,
                Shader.TileMode.CLAMP
            )
        );
        canvas.drawRoundRect(rect, radius, radius, sheen);
        return bitmap;
    }

    private static Bitmap blendBitmaps(Bitmap from, Bitmap to, float amount) {
        if (from == null) return to;
        if (to == null) return from;
        float t = Math.max(0f, Math.min(1f, amount));
        int width = to.getWidth();
        int height = to.getHeight();
        Bitmap scaledFrom = from;
        if (from.getWidth() != width || from.getHeight() != height) {
            scaledFrom = Bitmap.createScaledBitmap(from, width, height, true);
        }
        Bitmap out = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(out);
        Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG);
        canvas.drawBitmap(scaledFrom, 0, 0, paint);
        paint.setAlpha(Math.round(255f * t));
        canvas.drawBitmap(to, 0, 0, paint);
        if (scaledFrom != from) scaledFrom.recycle();
        return out;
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
        return output;
    }
}
