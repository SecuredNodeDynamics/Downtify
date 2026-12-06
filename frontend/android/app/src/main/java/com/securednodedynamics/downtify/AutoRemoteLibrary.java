package com.securednodedynamics.downtify;

import androidx.annotation.NonNull;
import androidx.annotation.Nullable;
import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/** Fetches Downtify {@code /api/library/files} for Android Auto server mode. */
final class AutoRemoteLibrary {

    private static final long WAIT_TIMEOUT_MS = 90_000L;
    private static final long WAIT_POLL_MS = 1_500L;

    static final class RemoteTrack {

        final String file;
        final String title;
        final String artist;
        final String album;
        final String genre;
        final String browseGenre;
        final long mtimeMs;

        RemoteTrack(
            String file,
            String title,
            String artist,
            String album,
            String genre,
            String browseGenre,
            long mtimeMs
        ) {
            this.file = file == null ? "" : file;
            this.title = title == null ? "" : title;
            this.artist = artist == null ? "" : artist;
            this.album = album == null ? "" : album;
            this.genre = genre == null ? "" : genre;
            this.browseGenre = browseGenre == null ? "" : browseGenre;
            this.mtimeMs = mtimeMs;
        }
    }

    private AutoRemoteLibrary() {}

    static List<RemoteTrack> fetch(@NonNull AutoLibraryConfig config)
        throws Exception {
        if (!config.isServerMode()) return new ArrayList<>();
        List<RemoteTrack> tracks = fetchOnce(config, false);
        if (!tracks.isEmpty()) return tracks;

        // Cold start: API often returns [] while the library walk runs off-thread.
        fetchOnce(config, true);
        long deadline = System.currentTimeMillis() + WAIT_TIMEOUT_MS;
        while (System.currentTimeMillis() < deadline) {
            Thread.sleep(WAIT_POLL_MS);
            LibraryStatus status = fetchStatus(config);
            tracks = fetchOnce(config, false);
            if (!tracks.isEmpty()) return tracks;
            if (status != null && !status.building && status.count <= 0) {
                return tracks;
            }
        }
        return tracks;
    }

    private static List<RemoteTrack> fetchOnce(
        @NonNull AutoLibraryConfig config,
        boolean refresh
    ) throws Exception {
        HttpURLConnection conn = null;
        try {
            URL url = new URL(config.libraryFilesUrl(refresh));
            conn = (HttpURLConnection) url.openConnection();
            conn.setConnectTimeout(15000);
            conn.setReadTimeout(60000);
            conn.setRequestMethod("GET");
            conn.setRequestProperty("Accept", "application/json");
            if (!config.authToken.isEmpty()) {
                conn.setRequestProperty(
                    "Authorization",
                    "Bearer " + config.authToken
                );
            }
            int code = conn.getResponseCode();
            InputStream stream = code >= 400
                ? conn.getErrorStream()
                : conn.getInputStream();
            String body = readFully(stream);
            if (code >= 400) {
                throw new IllegalStateException(
                    "Library request failed (" + code + "): " + body
                );
            }
            return parseTracks(body);
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    @Nullable
    private static LibraryStatus fetchStatus(@NonNull AutoLibraryConfig config) {
        HttpURLConnection conn = null;
        try {
            URL url = new URL(config.libraryStatusUrl());
            conn = (HttpURLConnection) url.openConnection();
            conn.setConnectTimeout(10000);
            conn.setReadTimeout(10000);
            conn.setRequestMethod("GET");
            conn.setRequestProperty("Accept", "application/json");
            if (!config.authToken.isEmpty()) {
                conn.setRequestProperty(
                    "Authorization",
                    "Bearer " + config.authToken
                );
            }
            int code = conn.getResponseCode();
            if (code >= 400) return null;
            String body = readFully(conn.getInputStream());
            JSONObject json = new JSONObject(body == null ? "{}" : body);
            return new LibraryStatus(
                json.optBoolean("building", false) ||
                json.optBoolean("dirty", false),
                json.optInt("count", 0)
            );
        } catch (Exception ignored) {
            return null;
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    static List<RemoteTrack> parseTracks(String body) throws Exception {
        JSONArray array = new JSONArray(body == null ? "[]" : body);
        List<RemoteTrack> tracks = new ArrayList<>(array.length());
        for (int i = 0; i < array.length(); i++) {
            JSONObject item = array.optJSONObject(i);
            if (item == null) continue;
            String file = item.optString("file", "").trim();
            if (file.isEmpty()) continue;
            String title = firstNonEmpty(
                item.optString("title", ""),
                item.optString("name", ""),
                fileNameStem(file)
            );
            String artist = firstNonEmpty(
                item.optString("artist", ""),
                joinArtists(item.opt("artists")),
                pathArtist(file),
                "Unknown artist"
            );
            String album = firstNonEmpty(
                item.optString("album", ""),
                item.optString("album_name", ""),
                pathAlbum(file),
                "Unknown album"
            );
            String genre = item.optString("genre", "");
            String browseGenre = item.optString("browse_genre", "");
            long mtime = 0L;
            if (item.has("mtime")) {
                mtime = (long) (item.optDouble("mtime", 0) * 1000.0);
            } else if (item.has("mtime_ms")) {
                mtime = item.optLong("mtime_ms", 0L);
            } else if (item.has("modified")) {
                mtime = (long) (item.optDouble("modified", 0) * 1000.0);
            }
            tracks.add(
                new RemoteTrack(
                    file,
                    title,
                    artist,
                    album,
                    genre,
                    browseGenre,
                    mtime
                )
            );
        }
        return tracks;
    }

    private static String pathArtist(String file) {
        String[] parts = pathParts(file);
        return parts.length > 2 ? parts[0] : "";
    }

    private static String pathAlbum(String file) {
        String[] parts = pathParts(file);
        return parts.length > 2 ? parts[1] : "";
    }

    private static String[] pathParts(String file) {
        String raw = file == null ? "" : file.replace('\\', '/');
        List<String> parts = new ArrayList<>();
        for (String part : raw.split("/")) {
            if (!part.isEmpty()) parts.add(part);
        }
        return parts.toArray(new String[0]);
    }

    private static String joinArtists(@Nullable Object raw) {
        if (!(raw instanceof JSONArray)) return "";
        JSONArray artists = (JSONArray) raw;
        StringBuilder out = new StringBuilder();
        for (int i = 0; i < artists.length(); i++) {
            String name = String.valueOf(artists.opt(i)).trim();
            if (name.isEmpty() || "null".equals(name)) continue;
            if (out.length() > 0) out.append(", ");
            out.append(name);
        }
        return out.toString();
    }

    private static String fileNameStem(String file) {
        String name = file;
        int slash = Math.max(name.lastIndexOf('/'), name.lastIndexOf('\\'));
        if (slash >= 0) name = name.substring(slash + 1);
        int dot = name.lastIndexOf('.');
        if (dot > 0) name = name.substring(0, dot);
        return name;
    }

    private static String firstNonEmpty(String... values) {
        for (String value : values) {
            if (value != null && !value.trim().isEmpty()) return value.trim();
        }
        return "";
    }

    private static String readFully(@Nullable InputStream stream)
        throws Exception {
        if (stream == null) return "";
        StringBuilder out = new StringBuilder();
        try (
            BufferedReader reader = new BufferedReader(
                new InputStreamReader(stream, StandardCharsets.UTF_8)
            )
        ) {
            char[] buf = new char[8192];
            int n;
            while ((n = reader.read(buf)) >= 0) {
                out.append(buf, 0, n);
            }
        }
        return out.toString();
    }

    private static final class LibraryStatus {

        final boolean building;
        final int count;

        LibraryStatus(boolean building, int count) {
            this.building = building;
            this.count = count;
        }
    }
}
