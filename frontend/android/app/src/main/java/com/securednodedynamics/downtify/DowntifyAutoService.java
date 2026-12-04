package com.securednodedynamics.downtify;

import android.content.Intent;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import androidx.annotation.NonNull;
import androidx.annotation.Nullable;
import androidx.core.content.FileProvider;
import androidx.media3.common.C;
import androidx.media3.common.MediaItem;
import androidx.media3.common.MediaMetadata;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.session.DefaultMediaNotificationProvider;
import androidx.media3.session.LibraryResult;
import androidx.media3.session.MediaLibraryService;
import androidx.media3.session.MediaSession;
import com.google.common.collect.ImmutableList;
import com.google.common.util.concurrent.Futures;
import com.google.common.util.concurrent.ListenableFuture;
import com.google.common.util.concurrent.SettableFuture;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.text.Normalizer;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Native Android Auto / Automotive media surface for downloaded Downtify tracks.
 *
 * Android Auto renders its own UI from this browsable media tree, so this
 * service intentionally avoids phone-only Downtify actions like downloading.
 */
public class DowntifyAutoService extends MediaLibraryService {

    private static final String ROOT_ID = "downtify:auto:root";
    private static final String ARTISTS_ID = "downtify:auto:artists";
    private static final String ALBUMS_ID = "downtify:auto:albums";
    private static final String TRACKS_ID = "downtify:auto:tracks";
    private static final String GENRES_ID = "downtify:auto:genres";
    private static final String ARTIST_PREFIX = "downtify:auto:artist:";
    private static final String ALBUM_PREFIX = "downtify:auto:album:";
    private static final String GENRE_PREFIX = "downtify:auto:genre:";
    private static final String TRACK_PREFIX = "downtify:auto:track:";
    private static final long LIBRARY_CACHE_MS = 5 * 60 * 1000L;

    private static final String[] AUDIO_EXTENSIONS = {
        ".mp3",
        ".m4a",
        ".aac",
        ".flac",
        ".ogg",
        ".opus",
        ".wav",
        ".mp4",
    };

    private ExoPlayer player;
    private MediaLibrarySession session;
    private volatile LibrarySnapshot snapshot = LibrarySnapshot.empty();
    private final ExecutorService scanExecutor = Executors.newSingleThreadExecutor();
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final AtomicBoolean scanInFlight = new AtomicBoolean(false);

    @Override
    public void onCreate() {
        super.onCreate();
        setMediaNotificationProvider(new DefaultMediaNotificationProvider(this));
        player = new ExoPlayer.Builder(this)
            .setAudioAttributes(
                new androidx.media3.common.AudioAttributes.Builder()
                    .setUsage(C.USAGE_MEDIA)
                    .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC)
                    .build(),
                true
            )
            .build();
        session = new MediaLibrarySession.Builder(
            this,
            player,
            new AutoSessionCallback()
        )
            .setId("downtify-auto")
            .build();
        requestScan(true);
    }

    @Nullable
    @Override
    public MediaLibrarySession onGetSession(
        @NonNull MediaSession.ControllerInfo controllerInfo
    ) {
        return session;
    }

    @Override
    public void onTaskRemoved(@Nullable Intent rootIntent) {
        if (player != null && !player.getPlayWhenReady()) {
            stopSelf();
        }
    }

    @Override
    public void onDestroy() {
        scanExecutor.shutdownNow();
        if (session != null) {
            session.release();
            session = null;
        }
        if (player != null) {
            player.release();
            player = null;
        }
        super.onDestroy();
    }

    private LibrarySnapshot library() {
        LibrarySnapshot current = snapshot;
        long now = System.currentTimeMillis();
        if (now - current.createdAtMs > LIBRARY_CACHE_MS) {
            requestScan(false);
        }
        return current;
    }

    private void requestScan(boolean force) {
        if (!force && snapshot.createdAtMs > 0 && !isStale(snapshot)) {
            return;
        }
        if (!scanInFlight.compareAndSet(false, true)) return;
        final File root = new File(
            EmbeddedServerPlugin.activeDownloadDir(this)
        );
        scanExecutor.execute(() -> {
            try {
                LibrarySnapshot next = LibrarySnapshot.scan(root, this);
                snapshot = next;
                notifyLibraryUpdated();
            } finally {
                scanInFlight.set(false);
            }
        });
    }

    private boolean isStale(LibrarySnapshot current) {
        return System.currentTimeMillis() - current.createdAtMs >
        LIBRARY_CACHE_MS;
    }

    private void notifyLibraryUpdated() {
        mainHandler.post(() -> {
            MediaLibrarySession current = session;
            if (current == null) return;
            current.notifyChildrenChanged(ROOT_ID, Integer.MAX_VALUE, null);
            current.notifyChildrenChanged(ARTISTS_ID, Integer.MAX_VALUE, null);
            current.notifyChildrenChanged(ALBUMS_ID, Integer.MAX_VALUE, null);
            current.notifyChildrenChanged(GENRES_ID, Integer.MAX_VALUE, null);
            current.notifyChildrenChanged(TRACKS_ID, Integer.MAX_VALUE, null);
        });
    }

    Uri playbackUri(File file) {
        try {
            Uri uri = FileProvider.getUriForFile(
                this,
                getPackageName() + ".fileprovider",
                file
            );
            return uri;
        } catch (IllegalArgumentException ignored) {
            return Uri.fromFile(file);
        }
    }

    private final class AutoSessionCallback
        implements MediaLibrarySession.Callback {

        @NonNull
        @Override
        public ListenableFuture<LibraryResult<MediaItem>> onGetLibraryRoot(
            @NonNull MediaLibrarySession session,
            @NonNull MediaSession.ControllerInfo browser,
            @Nullable LibraryParams params
        ) {
            requestScan(false);
            return Futures.immediateFuture(LibraryResult.ofItem(rootItem(), params));
        }

        @NonNull
        @Override
        public ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> onGetChildren(
            @NonNull MediaLibrarySession session,
            @NonNull MediaSession.ControllerInfo browser,
            @NonNull String parentId,
            int page,
            int pageSize,
            @Nullable LibraryParams params
        ) {
            requestScan(false);
            if (snapshot.createdAtMs == 0) {
                SettableFuture<LibraryResult<ImmutableList<MediaItem>>> future =
                    SettableFuture.create();
                scanExecutor.execute(() -> {
                    try {
                        future.set(
                            LibraryResult.ofItemList(
                                paged(childrenFor(parentId), page, pageSize),
                                params
                            )
                        );
                    } catch (Exception error) {
                        future.setException(error);
                    }
                });
                return future;
            }
            List<MediaItem> children = childrenFor(parentId);
            return Futures.immediateFuture(
                LibraryResult.ofItemList(paged(children, page, pageSize), params)
            );
        }

        @NonNull
        @Override
        public ListenableFuture<LibraryResult<Void>> onSubscribe(
            @NonNull MediaLibrarySession session,
            @NonNull MediaSession.ControllerInfo browser,
            @NonNull String parentId,
            @Nullable LibraryParams params
        ) {
            requestScan(false);
            session.notifyChildrenChanged(
                browser,
                parentId,
                childrenFor(parentId).size(),
                params
            );
            return Futures.immediateFuture(LibraryResult.ofVoid(params));
        }

        @NonNull
        @Override
        public ListenableFuture<LibraryResult<MediaItem>> onGetItem(
            @NonNull MediaLibrarySession session,
            @NonNull MediaSession.ControllerInfo browser,
            @NonNull String mediaId
        ) {
            MediaItem item = itemFor(mediaId);
            if (item == null) {
                return Futures.immediateFuture(
                    LibraryResult.ofError(LibraryResult.RESULT_ERROR_BAD_VALUE)
                );
            }
            return Futures.immediateFuture(LibraryResult.ofItem(item, null));
        }

        @NonNull
        @Override
        public ListenableFuture<LibraryResult<Void>> onSearch(
            @NonNull MediaLibrarySession session,
            @NonNull MediaSession.ControllerInfo browser,
            @NonNull String query,
            @Nullable LibraryParams params
        ) {
            int count = searchTracks(query).size();
            session.notifySearchResultChanged(browser, query, count, params);
            return Futures.immediateFuture(LibraryResult.ofVoid(params));
        }

        @NonNull
        @Override
        public ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> onGetSearchResult(
            @NonNull MediaLibrarySession session,
            @NonNull MediaSession.ControllerInfo browser,
            @NonNull String query,
            int page,
            int pageSize,
            @Nullable LibraryParams params
        ) {
            List<MediaItem> matches = searchTracks(query);
            return Futures.immediateFuture(
                LibraryResult.ofItemList(paged(matches, page, pageSize), params)
            );
        }

        @NonNull
        @Override
        public ListenableFuture<List<MediaItem>> onAddMediaItems(
            @NonNull MediaSession session,
            @NonNull MediaSession.ControllerInfo controller,
            @NonNull List<MediaItem> mediaItems
        ) {
            List<MediaItem> playable = new ArrayList<>();
            LibrarySnapshot current = library();
            for (MediaItem item : mediaItems) {
                Track track = current.byId.get(item.mediaId);
                if (track != null) {
                    playable.add(track.toPlayableItem());
                } else if (item.mediaId.startsWith(ARTIST_PREFIX)) {
                    playable.addAll(playableTracks(current.byArtist.get(item.mediaId)));
                } else if (item.mediaId.startsWith(ALBUM_PREFIX)) {
                    playable.addAll(playableTracks(current.byAlbum.get(item.mediaId)));
                } else if (item.mediaId.startsWith(GENRE_PREFIX)) {
                    playable.addAll(playableTracks(current.byGenre.get(item.mediaId)));
                } else if (item.localConfiguration != null) {
                    playable.add(item);
                }
            }
            return Futures.immediateFuture(playable);
        }
    }

    private List<MediaItem> searchTracks(String query) {
        String needle = normalize(query);
        List<MediaItem> matches = new ArrayList<>();
        if (needle.isEmpty()) return matches;
        for (Track track : library().tracks) {
            if (
                normalize(track.title).contains(needle) ||
                normalize(track.artist).contains(needle) ||
                normalize(track.album).contains(needle) ||
                normalize(track.genre).contains(needle)
            ) {
                matches.add(track.toPlayableItem());
            }
        }
        return matches;
    }

    private MediaItem rootItem() {
        return browsable(
            ROOT_ID,
            getString(getApplicationInfo().labelRes),
            null,
            false,
            MediaMetadata.MEDIA_TYPE_FOLDER_MIXED
        );
    }

    private MediaItem itemFor(String mediaId) {
        if (ROOT_ID.equals(mediaId)) return rootItem();
        if (ARTISTS_ID.equals(mediaId)) {
            return browsable(
                ARTISTS_ID,
                "Artists",
                null,
                false,
                MediaMetadata.MEDIA_TYPE_FOLDER_ARTISTS
            );
        }
        if (ALBUMS_ID.equals(mediaId)) {
            return browsable(
                ALBUMS_ID,
                "Albums",
                null,
                false,
                MediaMetadata.MEDIA_TYPE_FOLDER_ALBUMS
            );
        }
        if (GENRES_ID.equals(mediaId)) {
            return browsable(
                GENRES_ID,
                "Genres",
                null,
                false,
                MediaMetadata.MEDIA_TYPE_FOLDER_GENRES
            );
        }
        if (TRACKS_ID.equals(mediaId)) {
            return browsable(
                TRACKS_ID,
                "Tracks",
                null,
                false,
                MediaMetadata.MEDIA_TYPE_FOLDER_MIXED
            );
        }

        LibrarySnapshot current = library();
        Track track = current.byId.get(mediaId);
        if (track != null) return track.toPlayableItem();

        if (mediaId.startsWith(ARTIST_PREFIX)) {
            String artist = current.artistNames.get(mediaId);
            if (artist != null) {
                return browsable(
                    mediaId,
                    artist,
                    null,
                    true,
                    MediaMetadata.MEDIA_TYPE_ARTIST
                );
            }
        }
        if (mediaId.startsWith(ALBUM_PREFIX)) {
            String album = current.albumNames.get(mediaId);
            if (album != null) {
                return browsable(
                    mediaId,
                    album,
                    null,
                    true,
                    MediaMetadata.MEDIA_TYPE_ALBUM
                );
            }
        }
        if (mediaId.startsWith(GENRE_PREFIX)) {
            String genre = current.genreNames.get(mediaId);
            if (genre != null) {
                return browsable(
                    mediaId,
                    genre,
                    null,
                    true,
                    MediaMetadata.MEDIA_TYPE_GENRE
                );
            }
        }
        return null;
    }

    private List<MediaItem> childrenFor(String parentId) {
        LibrarySnapshot current = library();
        if (ROOT_ID.equals(parentId)) {
            List<MediaItem> roots = new ArrayList<>();
            if (current.tracks.isEmpty()) {
                roots.add(
                    browsable(
                        TRACKS_ID,
                        "No local tracks yet",
                        "Android Auto reads on-device music. Use Downtify in On-device mode, or wait for a local scan to finish.",
                        false,
                        MediaMetadata.MEDIA_TYPE_FOLDER_MIXED
                    )
                );
                return roots;
            }
            roots.add(
                browsable(
                    ARTISTS_ID,
                    "Artists",
                    "Browse by artist",
                    false,
                    MediaMetadata.MEDIA_TYPE_FOLDER_ARTISTS
                )
            );
            roots.add(
                browsable(
                    ALBUMS_ID,
                    "Albums",
                    "Browse by album",
                    false,
                    MediaMetadata.MEDIA_TYPE_FOLDER_ALBUMS
                )
            );
            roots.add(
                browsable(
                    GENRES_ID,
                    "Genres",
                    "Browse by genre",
                    false,
                    MediaMetadata.MEDIA_TYPE_FOLDER_GENRES
                )
            );
            roots.add(
                browsable(
                    TRACKS_ID,
                    "Tracks",
                    "All downloaded tracks",
                    false,
                    MediaMetadata.MEDIA_TYPE_FOLDER_MIXED
                )
            );
            return roots;
        }
        if (ARTISTS_ID.equals(parentId)) {
            return new ArrayList<>(current.artistItems.values());
        }
        if (ALBUMS_ID.equals(parentId)) {
            return new ArrayList<>(current.albumItems.values());
        }
        if (GENRES_ID.equals(parentId)) {
            return new ArrayList<>(current.genreItems.values());
        }
        if (TRACKS_ID.equals(parentId)) {
            List<MediaItem> tracks = new ArrayList<>();
            for (Track track : current.tracks) tracks.add(track.toPlayableItem());
            return tracks;
        }
        if (parentId.startsWith(ARTIST_PREFIX)) {
            return playableTracks(current.byArtist.get(parentId));
        }
        if (parentId.startsWith(ALBUM_PREFIX)) {
            return playableTracks(current.byAlbum.get(parentId));
        }
        if (parentId.startsWith(GENRE_PREFIX)) {
            return playableTracks(current.byGenre.get(parentId));
        }
        return Collections.emptyList();
    }

    private List<MediaItem> playableTracks(List<Track> tracks) {
        if (tracks == null) return Collections.emptyList();
        List<MediaItem> items = new ArrayList<>();
        for (Track track : tracks) items.add(track.toPlayableItem());
        return items;
    }

    private ImmutableList<MediaItem> paged(
        List<MediaItem> items,
        int page,
        int pageSize
    ) {
        if (page < 0 || pageSize <= 0) {
            return ImmutableList.copyOf(items);
        }
        int from = page * pageSize;
        if (from >= items.size()) {
            return ImmutableList.of();
        }
        int to = Math.min(from + pageSize, items.size());
        return ImmutableList.copyOf(items.subList(from, to));
    }

    private static MediaItem browsable(
        String mediaId,
        String title,
        @Nullable String subtitle,
        boolean playable,
        int mediaType
    ) {
        MediaMetadata.Builder metadata = new MediaMetadata.Builder()
            .setTitle(title)
            .setIsBrowsable(true)
            .setIsPlayable(playable)
            .setMediaType(mediaType);
        if (subtitle != null) metadata.setSubtitle(subtitle);
        return new MediaItem.Builder()
            .setMediaId(mediaId)
            .setMediaMetadata(metadata.build())
            .build();
    }

    private static boolean isAudioFile(File file) {
        String name = file.getName().toLowerCase(Locale.US);
        for (String extension : AUDIO_EXTENSIONS) {
            if (name.endsWith(extension)) return true;
        }
        return false;
    }

    private static void collectAudioFiles(File dir, List<File> files) {
        File[] children = dir.listFiles();
        if (children == null) return;
        for (File child : children) {
            if (child.isDirectory()) {
                collectAudioFiles(child, files);
            } else if (child.isFile() && isAudioFile(child)) {
                files.add(child);
            }
        }
    }

    private static String normalize(String value) {
        String base = value == null ? "" : value;
        return Normalizer.normalize(base, Normalizer.Form.NFD)
            .replaceAll("\\p{InCombiningDiacriticalMarks}+", "")
            .toLowerCase(Locale.US)
            .trim();
    }

    private static String safeIdPart(String value) {
        String normalized = normalize(value);
        return normalized.replaceAll("[^a-z0-9]+", "-").replaceAll("(^-|-$)", "");
    }

    private static String trackMediaId(File file) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] hash = digest.digest(
                file.getAbsolutePath().getBytes(StandardCharsets.UTF_8)
            );
            StringBuilder hex = new StringBuilder(16);
            for (int i = 0; i < 8; i++) {
                hex.append(String.format(Locale.US, "%02x", hash[i]));
            }
            return TRACK_PREFIX + hex;
        } catch (Exception ignored) {
            return TRACK_PREFIX + Integer.toHexString(file.getAbsolutePath().hashCode());
        }
    }

    private static final class Track {

        final File file;
        final Uri uri;
        final String mediaId;
        final String title;
        final String artist;
        final String album;
        final String genre;

        Track(File file, File root, Uri uri) {
            this.file = file;
            this.uri = uri;
            this.mediaId = trackMediaId(file);

            String fileTitle = file.getName().replaceFirst("\\.[^.]+$", "");
            String foundTitle = fileTitle;
            if (fileTitle.contains(" - ")) {
                foundTitle = fileTitle.substring(fileTitle.indexOf(" - ") + 3).trim();
            }

            File parent = file.getParentFile();
            File grand = parent == null ? null : parent.getParentFile();
            String foundArtist = "Unknown artist";
            String foundAlbum = "Unknown album";
            try {
                File resolvedRoot = root.getCanonicalFile();
                if (grand != null && !grand.equals(resolvedRoot)) {
                    foundArtist = grand.getName();
                    foundAlbum = parent.getName();
                } else if (parent != null && !parent.equals(resolvedRoot)) {
                    foundArtist = parent.getName();
                }
            } catch (Exception ignored) {
                if (grand != null) {
                    foundArtist = grand.getName();
                    foundAlbum = parent.getName();
                }
            }

            title = foundTitle;
            artist = foundArtist;
            album = foundAlbum;
            genre = AutoLibraryTags.displayGenre(AutoLibraryTags.readGenre(file));
        }

        MediaItem toPlayableItem() {
            MediaMetadata metadata = new MediaMetadata.Builder()
                .setTitle(title)
                .setArtist(artist)
                .setAlbumTitle(album)
                .setGenre(genre)
                .setIsBrowsable(false)
                .setIsPlayable(true)
                .setMediaType(MediaMetadata.MEDIA_TYPE_MUSIC)
                .build();
            return new MediaItem.Builder()
                .setMediaId(mediaId)
                .setUri(uri)
                .setMediaMetadata(metadata)
                .build();
        }
    }

    private static final class LibrarySnapshot {

        final long createdAtMs;
        final List<Track> tracks;
        final Map<String, Track> byId;
        final Map<String, MediaItem> artistItems;
        final Map<String, MediaItem> albumItems;
        final Map<String, MediaItem> genreItems;
        final Map<String, String> artistNames;
        final Map<String, String> albumNames;
        final Map<String, String> genreNames;
        final Map<String, List<Track>> byArtist;
        final Map<String, List<Track>> byAlbum;
        final Map<String, List<Track>> byGenre;

        LibrarySnapshot(
            long createdAtMs,
            List<Track> tracks,
            Map<String, Track> byId,
            Map<String, MediaItem> artistItems,
            Map<String, MediaItem> albumItems,
            Map<String, MediaItem> genreItems,
            Map<String, String> artistNames,
            Map<String, String> albumNames,
            Map<String, String> genreNames,
            Map<String, List<Track>> byArtist,
            Map<String, List<Track>> byAlbum,
            Map<String, List<Track>> byGenre
        ) {
            this.createdAtMs = createdAtMs;
            this.tracks = tracks;
            this.byId = byId;
            this.artistItems = artistItems;
            this.albumItems = albumItems;
            this.genreItems = genreItems;
            this.artistNames = artistNames;
            this.albumNames = albumNames;
            this.genreNames = genreNames;
            this.byArtist = byArtist;
            this.byAlbum = byAlbum;
            this.byGenre = byGenre;
        }

        static LibrarySnapshot empty() {
            return new LibrarySnapshot(
                0L,
                Collections.emptyList(),
                Collections.emptyMap(),
                Collections.emptyMap(),
                Collections.emptyMap(),
                Collections.emptyMap(),
                Collections.emptyMap(),
                Collections.emptyMap(),
                Collections.emptyMap(),
                Collections.emptyMap(),
                Collections.emptyMap(),
                Collections.emptyMap()
            );
        }

        static LibrarySnapshot scan(File root, DowntifyAutoService service) {
            List<File> files = new ArrayList<>();
            if (root.isDirectory()) collectAudioFiles(root, files);
            files.sort(Comparator.comparing(File::getAbsolutePath));

            List<Track> tracks = new ArrayList<>();
            Map<String, Track> byId = new LinkedHashMap<>();
            Map<String, MediaItem> artistItems = new LinkedHashMap<>();
            Map<String, MediaItem> albumItems = new LinkedHashMap<>();
            Map<String, MediaItem> genreItems = new LinkedHashMap<>();
            Map<String, String> artistNames = new LinkedHashMap<>();
            Map<String, String> albumNames = new LinkedHashMap<>();
            Map<String, String> genreNames = new LinkedHashMap<>();
            Map<String, List<Track>> byArtist = new LinkedHashMap<>();
            Map<String, List<Track>> byAlbum = new LinkedHashMap<>();
            Map<String, List<Track>> byGenre = new LinkedHashMap<>();

            for (File file : files) {
                Track track = new Track(file, root, service.playbackUri(file));
                tracks.add(track);
                byId.put(track.mediaId, track);

                String artistId = ARTIST_PREFIX + safeIdPart(track.artist);
                String albumId =
                    ALBUM_PREFIX +
                    safeIdPart(track.album) +
                    ":" +
                    safeIdPart(track.artist);
                artistNames.putIfAbsent(artistId, track.artist);
                albumNames.putIfAbsent(albumId, track.album);
                byArtist.computeIfAbsent(artistId, ignored -> new ArrayList<>()).add(track);
                byAlbum.computeIfAbsent(albumId, ignored -> new ArrayList<>()).add(track);
                for (String genreName : AutoLibraryTags.splitGenres(track.genre)) {
                    String genreId = GENRE_PREFIX + safeIdPart(genreName);
                    if (genreId.equals(GENRE_PREFIX)) continue;
                    genreNames.putIfAbsent(genreId, genreName);
                    byGenre
                        .computeIfAbsent(genreId, ignored -> new ArrayList<>())
                        .add(track);
                }
            }

            List<String> artistIds = new ArrayList<>(artistNames.keySet());
            artistIds.sort(
                Comparator.comparing(id -> normalize(artistNames.get(id)))
            );
            for (String id : artistIds) {
                List<Track> artistTracks = byArtist.get(id);
                String subtitle =
                    artistTracks == null || artistTracks.size() == 1
                        ? "1 track"
                        : artistTracks.size() + " tracks";
                artistItems.put(
                    id,
                    browsable(
                        id,
                        artistNames.get(id),
                        subtitle,
                        true,
                        MediaMetadata.MEDIA_TYPE_ARTIST
                    )
                );
                sortTracks(artistTracks);
            }

            List<String> albumIds = new ArrayList<>(albumNames.keySet());
            albumIds.sort(Comparator.comparing(id -> normalize(albumNames.get(id))));
            for (String id : albumIds) {
                List<Track> albumTracks = byAlbum.get(id);
                String artist = albumTracks == null || albumTracks.isEmpty()
                    ? null
                    : albumTracks.get(0).artist;
                albumItems.put(
                    id,
                    browsable(
                        id,
                        albumNames.get(id),
                        artist,
                        true,
                        MediaMetadata.MEDIA_TYPE_ALBUM
                    )
                );
                sortTracks(albumTracks);
            }

            List<String> genreIds = new ArrayList<>(genreNames.keySet());
            genreIds.sort(Comparator.comparing(id -> normalize(genreNames.get(id))));
            for (String id : genreIds) {
                List<Track> genreTracks = byGenre.get(id);
                String subtitle =
                    genreTracks == null || genreTracks.size() == 1
                        ? "1 track"
                        : genreTracks.size() + " tracks";
                genreItems.put(
                    id,
                    browsable(
                        id,
                        genreNames.get(id),
                        subtitle,
                        true,
                        MediaMetadata.MEDIA_TYPE_GENRE
                    )
                );
                sortTracks(genreTracks);
            }

            sortTracks(tracks);
            return new LibrarySnapshot(
                System.currentTimeMillis(),
                tracks,
                byId,
                artistItems,
                albumItems,
                genreItems,
                artistNames,
                albumNames,
                genreNames,
                byArtist,
                byAlbum,
                byGenre
            );
        }

        private static void sortTracks(List<Track> tracks) {
            if (tracks == null) return;
            tracks.sort(
                Comparator.comparing((Track track) -> normalize(track.artist))
                    .thenComparing(track -> normalize(track.album))
                    .thenComparing(track -> normalize(track.title))
            );
        }
    }
}
