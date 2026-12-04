package com.securednodedynamics.downtify;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Typeface;
import androidx.annotation.Nullable;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.util.Locale;

/**
 * Binder-safe cover art helpers for Android Auto MediaMetadata.artworkData.
 *
 * Remote Auto UIs often cannot load FileProvider artworkUri values; embedding
 * scaled JPEG bytes is the reliable path used by Spotify-style media apps.
 */
final class AutoArtwork {

    static final int MAX_EDGE_PX = 512;
    static final int JPEG_QUALITY = 82;
    /** Keep artwork payloads small enough for binder MediaItem lists. */
    static final int MAX_BYTES = 180_000;
    static final int LETTER_TILE_PX = 256;

    private AutoArtwork() {}

    @Nullable
    static byte[] loadScaledJpeg(@Nullable File file) {
        if (file == null || !file.isFile()) return null;
        try (FileInputStream in = new FileInputStream(file)) {
            return scaleToJpeg(readAll(in));
        } catch (IOException ignored) {
            return null;
        }
    }

    /**
     * Placeholder tile for A–Z / # letter buckets so Auto never shows a broken
     * image glyph when the parent folder is rendered as a grid.
     */
    @Nullable
    static byte[] letterTileJpeg(@Nullable String letter) {
        String label =
            (letter == null || letter.isEmpty())
                ? "#"
                : letter.substring(0, 1).toUpperCase(Locale.US);
        Bitmap bitmap = Bitmap.createBitmap(
            LETTER_TILE_PX,
            LETTER_TILE_PX,
            Bitmap.Config.ARGB_8888
        );
        try {
            Canvas canvas = new Canvas(bitmap);
            canvas.drawColor(0xFF2C2C2C);
            Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
            paint.setColor(0xFFFFFFFF);
            paint.setTextAlign(Paint.Align.CENTER);
            paint.setTypeface(Typeface.create(Typeface.DEFAULT, Typeface.BOLD));
            paint.setTextSize(label.equals("#") ? 150f : 160f);
            Paint.FontMetrics fm = paint.getFontMetrics();
            float x = LETTER_TILE_PX / 2f;
            float y = LETTER_TILE_PX / 2f - (fm.ascent + fm.descent) / 2f;
            canvas.drawText(label, x, y, paint);

            ByteArrayOutputStream out = new ByteArrayOutputStream();
            if (!bitmap.compress(Bitmap.CompressFormat.JPEG, JPEG_QUALITY, out)) {
                return null;
            }
            byte[] bytes = out.toByteArray();
            return bytes.length == 0 ? null : bytes;
        } finally {
            bitmap.recycle();
        }
    }

    @Nullable
    static byte[] scaleToJpeg(@Nullable byte[] raw) {
        if (raw == null || raw.length == 0) return null;
        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(raw, 0, raw.length, bounds);
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null;

        BitmapFactory.Options opts = new BitmapFactory.Options();
        opts.inSampleSize = sampleSize(bounds.outWidth, bounds.outHeight, MAX_EDGE_PX);
        Bitmap decoded = BitmapFactory.decodeByteArray(raw, 0, raw.length, opts);
        if (decoded == null) return null;

        Bitmap scaled = decoded;
        int longest = Math.max(decoded.getWidth(), decoded.getHeight());
        if (longest > MAX_EDGE_PX) {
            float ratio = MAX_EDGE_PX / (float) longest;
            int w = Math.max(1, Math.round(decoded.getWidth() * ratio));
            int h = Math.max(1, Math.round(decoded.getHeight() * ratio));
            scaled = Bitmap.createScaledBitmap(decoded, w, h, true);
            if (scaled != decoded) decoded.recycle();
        }

        try {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            int quality = JPEG_QUALITY;
            scaled.compress(Bitmap.CompressFormat.JPEG, quality, out);
            while (out.size() > MAX_BYTES && quality > 40) {
                out.reset();
                quality -= 10;
                scaled.compress(Bitmap.CompressFormat.JPEG, quality, out);
            }
            byte[] bytes = out.toByteArray();
            return bytes.length == 0 || bytes.length > MAX_BYTES ? null : bytes;
        } finally {
            scaled.recycle();
        }
    }

    static int sampleSize(int width, int height, int maxEdge) {
        int sample = 1;
        int longest = Math.max(width, height);
        while ((longest / sample) > maxEdge * 2) {
            sample *= 2;
        }
        return Math.max(1, sample);
    }

    private static byte[] readAll(FileInputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buffer = new byte[16 * 1024];
        int read;
        while ((read = in.read(buffer)) >= 0) {
            out.write(buffer, 0, read);
            if (out.size() > 8 * 1024 * 1024) break;
        }
        return out.toByteArray();
    }
}
