package com.securednodedynamics.downtify;

import android.content.Context;
import android.content.SharedPreferences;
import androidx.annotation.NonNull;
import androidx.annotation.Nullable;
import java.io.UnsupportedEncodingException;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;

/**
 * Connection settings the WebView pushes so Android Auto can load either the
 * on-device library or the configured Downtify server library.
 */
final class AutoLibraryConfig {

    static final String PREFS = "downtify_auto_library";
    static final String PREF_MODE = "mode";
    static final String PREF_BASE_URL = "base_url";
    static final String PREF_AUTH_TOKEN = "auth_token";
    /** Remembered across device-mode switches so Auto can recover server mode. */
    static final String PREF_LAST_SERVER_URL = "last_server_url";
    /** True after the APK UI has pushed connection settings at least once. */
    static final String PREF_SYNCED = "synced";

    static final String MODE_DEVICE = "device";
    static final String MODE_SERVER = "server";
    static final String MODE_UNSET = "";

    final String mode;
    final String baseUrl;
    final String authToken;
    final boolean synced;

    AutoLibraryConfig(String mode, String baseUrl, String authToken) {
        this(mode, baseUrl, authToken, false);
    }

    AutoLibraryConfig(
        String mode,
        String baseUrl,
        String authToken,
        boolean synced
    ) {
        String trimmedUrl = trimTrailingSlash(baseUrl == null ? "" : baseUrl.trim());
        String normalizedMode = MODE_SERVER.equals(mode)
            ? MODE_SERVER
            : MODE_DEVICE.equals(mode) ? MODE_DEVICE : MODE_UNSET;
        this.mode = normalizedMode;
        this.baseUrl = trimmedUrl;
        this.authToken = authToken == null ? "" : authToken.trim();
        this.synced = synced;
    }

    static AutoLibraryConfig read(@NonNull Context ctx) {
        SharedPreferences prefs = prefs(ctx);
        String mode = prefs.getString(PREF_MODE, "");
        String baseUrl = prefs.getString(PREF_BASE_URL, "");
        String authToken = prefs.getString(PREF_AUTH_TOKEN, "");
        String lastServer = prefs.getString(PREF_LAST_SERVER_URL, "");
        boolean synced = prefs.getBoolean(PREF_SYNCED, false);
        if (
            MODE_SERVER.equals(mode) &&
            (baseUrl == null || baseUrl.trim().isEmpty()) &&
            lastServer != null &&
            !lastServer.trim().isEmpty()
        ) {
            baseUrl = lastServer;
        }
        if (
            (mode == null || mode.trim().isEmpty()) &&
            lastServer != null &&
            !lastServer.trim().isEmpty()
        ) {
            // Previously used a server; recover server mode instead of phone files.
            mode = MODE_SERVER;
            baseUrl = lastServer;
            synced = true;
        }
        return new AutoLibraryConfig(mode, baseUrl, authToken, synced);
    }

    static void write(
        @NonNull Context ctx,
        @Nullable String mode,
        @Nullable String baseUrl,
        @Nullable String authToken
    ) {
        AutoLibraryConfig next = new AutoLibraryConfig(mode, baseUrl, authToken, true);
        SharedPreferences.Editor editor = prefs(ctx)
            .edit()
            .putString(PREF_MODE, next.mode)
            .putString(PREF_BASE_URL, next.baseUrl)
            .putString(PREF_AUTH_TOKEN, next.authToken)
            .putBoolean(PREF_SYNCED, true);
        if (MODE_SERVER.equals(next.mode) && !next.baseUrl.isEmpty()) {
            editor.putString(PREF_LAST_SERVER_URL, next.baseUrl);
        }
        editor.apply();
    }

    static SharedPreferences prefs(@NonNull Context ctx) {
        return ctx.getApplicationContext()
            .getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    /**
     * True when Auto should stream from the Downtify server (not phone storage).
     * Requires both server mode and a usable base URL.
     */
    boolean isServerMode() {
        return MODE_SERVER.equals(mode) && !baseUrl.isEmpty();
    }

    /**
     * User asked for server mode but we have no URL to contact — do not fall
     * back to scanning on-device files.
     */
    boolean isBrokenServerMode() {
        return MODE_SERVER.equals(mode) && baseUrl.isEmpty();
    }

    boolean isDeviceMode() {
        return MODE_DEVICE.equals(mode);
    }

    /**
     * No APK sync yet and no remembered server — do not guess on-device music.
     */
    boolean needsUiSync() {
        return !synced && MODE_UNSET.equals(mode);
    }

    String libraryFilesUrl(boolean refresh) {
        String path = "/api/library/files";
        if (refresh) path += "?refresh=true";
        return baseUrl + path;
    }

    String libraryStatusUrl() {
        return baseUrl + "/api/library/files/status";
    }

    String downloadUrl(String relativeFile) {
        return baseUrl + "/downloads/" + encodePath(relativeFile);
    }

    String coverUrl(String relativeFile) {
        return baseUrl +
        "/cover?" +
        "file=" +
        encodeQuery(relativeFile) +
        "&size=256";
    }

    private static String trimTrailingSlash(String value) {
        String out = value;
        while (out.endsWith("/")) {
            out = out.substring(0, out.length() - 1);
        }
        return out;
    }

    static String encodePath(String fileName) {
        String raw = fileName == null ? "" : fileName.replace('\\', '/');
        StringBuilder out = new StringBuilder();
        for (String part : raw.split("/")) {
            if (part.isEmpty()) continue;
            if (out.length() > 0) out.append('/');
            out.append(encodeQuery(part));
        }
        return out.toString();
    }

    static String encodeQuery(String value) {
        try {
            return URLEncoder.encode(
                value == null ? "" : value,
                StandardCharsets.UTF_8.name()
            )
                .replace("+", "%20");
        } catch (UnsupportedEncodingException ignored) {
            return value == null ? "" : value;
        }
    }
}
