package com.securednodedynamics.downtify;

import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import androidx.annotation.NonNull;
import androidx.annotation.Nullable;
import androidx.core.content.FileProvider;
import androidx.media3.common.C;
import androidx.media3.common.MediaItem;
import androidx.media3.common.MediaMetadata;
import androidx.media3.common.Player;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.session.CommandButton;
import androidx.media3.session.DefaultMediaNotificationProvider;
import androidx.media3.session.LibraryResult;
import androidx.media3.session.MediaLibraryService;
import androidx.media3.session.MediaSession;
import androidx.media3.session.SessionCommands;
import com.google.common.collect.ImmutableList;
import com.google.common.util.concurrent.Futures;
import com.google.common.util.concurrent.ListenableFuture;
import com.google.common.util.concurrent.SettableFuture;
import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;
import java.lang.ref.WeakReference;

/**
 * Native Android Auto / Automotive media surface for Downtify tracks.
 *
 * Uses the same connection mode as the APK UI: on-device download folder in
 * device mode, or the configured Downtify server library in server mode.
 */
@UnstableApi
public class DowntifyAutoService extends MediaLibraryService {

    private static final String ROOT_ID = "downtify:auto:root";
    private static final String LISTEN_ID = "downtify:auto:listen";
    private static final String ARTISTS_ID = "downtify:auto:artists";
    private static final String ALBUMS_ID = "downtify:auto:albums";
    private static final String GENRES_ID = "downtify:auto:genres";
    private static final String SHUFFLE_ID = "downtify:auto:shuffle";
    private static final String SHUFFLE_CONTEXT_PREFIX = "downtify:auto:shuffle:";
    private static final String RECENT_PLAYED_ID = "downtify:auto:recent-played";
    private static final String RECENT_ADDED_ID = "downtify:auto:recent-added";
    private static final String ARTIST_PREFIX = "downtify:auto:artist:";
    private static final String ALBUM_PREFIX = "downtify:auto:album:";
    private static final String GENRE_PREFIX = "downtify:auto:genre:";
    private static final String ARTIST_LETTER_PREFIX = "downtify:auto:artist-letter:";
    private static final String ALBUM_LETTER_PREFIX = "downtify:auto:album-letter:";
    private static final String PAGE_MARKER = ":p";
    private static final String MORE_PREFIX = "downtify:auto:more:";
    private static final String TRACK_PREFIX = "downtify:auto:track:";
    private static final String PREFS_NAME = "downtify_auto";
    private static final String PREFS_RECENTS = "recent_media_ids";
    private static final long LIBRARY_CACHE_MS = 5 * 60 * 1000L;

    private static final int CONTENT_STYLE_LIST = 1;
    private static final int CONTENT_STYLE_GRID = 2;
    private static final String CONTENT_STYLE_SUPPORTED =
        "android.media.browse.CONTENT_STYLE_SUPPORTED";
    private static final String CONTENT_STYLE_BROWSABLE_HINT =
        "android.media.browse.CONTENT_STYLE_BROWSABLE_HINT";
    private static final String CONTENT_STYLE_PLAYABLE_HINT =
        "android.media.browse.CONTENT_STYLE_PLAYABLE_HINT";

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
    private static final String[] COVER_NAMES = {
        "cover.jpg",
        "cover.jpeg",
        "cover.png",
        "folder.jpg",
        "folder.jpeg",
        "folder.png",
        "AlbumArt.jpg",
        "AlbumArt.jpeg",
        "album.jpg",
        "album.jpeg",
        "album.png",
        "Artist.jpg",
        "Artist.jpeg",
        "Artist.png",
        "artist.jpg",
        "artist.jpeg",
        "artist.png",
        "front.jpg",
        "front.jpeg",
        "front.png",
    };

    private ExoPlayer player;
    private MediaLibrarySession session;
    private volatile LibrarySnapshot snapshot = LibrarySnapshot.empty();
    private final ExecutorService scanExecutor = Executors.newSingleThreadExecutor();
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final AtomicBoolean scanInFlight = new AtomicBoolean(false);
    private static WeakReference<DowntifyAutoService> liveInstance =
        new WeakReference<>(null);

    /** Ask a running Auto service (or start one) to rescan after mode sync. */
    public static void requestLibraryRescan(android.content.Context context) {
        DowntifyAutoService live = liveInstance.get();
        if (live != null) {
            live.requestScan(true);
            return;
        }
        try {
            context
                .getApplicationContext()
                .startService(
                    new Intent(context, DowntifyAutoService.class)
                );
        } catch (Exception ignored) {
            // Auto hosts bind the service; start may be restricted in background.
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        liveInstance = new WeakReference<>(this);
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
        player.addListener(
            new Player.Listener() {
                @Override
                public void onMediaItemTransition(
                    @Nullable MediaItem mediaItem,
                    int reason
                ) {
                    if (mediaItem == null || mediaItem.mediaId == null) return;
                    if (!mediaItem.mediaId.startsWith(TRACK_PREFIX)) return;
                    rememberRecent(mediaItem.mediaId);
                }

                @Override
                public void onShuffleModeEnabledChanged(boolean shuffleModeEnabled) {
                    updateTransportButtons();
                }

                @Override
                public void onRepeatModeChanged(int repeatMode) {
                    updateTransportButtons();
                }
            }
        );
        session = new MediaLibrarySession.Builder(
            this,
            player,
            new AutoSessionCallback()
        )
            .setId("downtify-auto")
            .setCustomLayout(transportButtons())
            .setMediaButtonPreferences(transportButtons())
            .build();
        requestScan(true);
    }

    private void updateTransportButtons() {
        MediaLibrarySession current = session;
        if (current == null || player == null) return;
        ImmutableList<CommandButton> buttons = transportButtons();
        current.setCustomLayout(buttons);
        current.setMediaButtonPreferences(buttons);
    }

    private ImmutableList<CommandButton> transportButtons() {
        boolean shuffleOn = player != null && player.getShuffleModeEnabled();
        int repeatMode =
            player == null ? Player.REPEAT_MODE_OFF : player.getRepeatMode();

        CommandButton shuffle = new CommandButton.Builder(
            shuffleOn ? CommandButton.ICON_SHUFFLE_ON : CommandButton.ICON_SHUFFLE_OFF
        )
            .setDisplayName(shuffleOn ? "Shuffle on" : "Shuffle off")
            .setPlayerCommand(Player.COMMAND_SET_SHUFFLE_MODE, !shuffleOn)
            .build();

        int repeatIcon;
        String repeatName;
        int nextRepeat;
        if (repeatMode == Player.REPEAT_MODE_ONE) {
            repeatIcon = CommandButton.ICON_REPEAT_ONE;
            repeatName = "Repeat one";
            nextRepeat = Player.REPEAT_MODE_OFF;
        } else if (repeatMode == Player.REPEAT_MODE_ALL) {
            repeatIcon = CommandButton.ICON_REPEAT_ALL;
            repeatName = "Repeat all";
            nextRepeat = Player.REPEAT_MODE_ONE;
        } else {
            repeatIcon = CommandButton.ICON_REPEAT_OFF;
            repeatName = "Repeat off";
            nextRepeat = Player.REPEAT_MODE_ALL;
        }
        CommandButton repeat = new CommandButton.Builder(repeatIcon)
            .setDisplayName(repeatName)
            .setPlayerCommand(Player.COMMAND_SET_REPEAT_MODE, nextRepeat)
            .build();

        return ImmutableList.of(shuffle, repeat);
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
        DowntifyAutoService current = liveInstance.get();
        if (current == this) {
            liveInstance = new WeakReference<>(null);
        }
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
        final AutoLibraryConfig config = AutoLibraryConfig.read(this);
        final File root = new File(
            EmbeddedServerPlugin.activeDownloadDir(this)
        );
        scanExecutor.execute(() -> {
            try {
                LibrarySnapshot next;
                if (config.needsUiSync()) {
                    next = LibrarySnapshot.emptyWithError(
                        "Open Downtify on this phone once so Android Auto can use your Local or Server connection."
                    );
                } else if (config.isBrokenServerMode()) {
                    next = LibrarySnapshot.emptyWithError(
                        "Server mode is selected but no server URL is saved. Open Downtify → Settings and connect to your server."
                    );
                } else if (config.isServerMode()) {
                    next = LibrarySnapshot.scanRemote(config, this);
                } else {
                    next = LibrarySnapshot.scanLocal(root, this);
                }
                snapshot = next;
                notifyLibraryUpdated();
            } catch (Exception error) {
                if (
                    snapshot.createdAtMs == 0 ||
                    config.isServerMode() ||
                    config.isBrokenServerMode() ||
                    config.needsUiSync()
                ) {
                    snapshot = LibrarySnapshot.emptyWithError(
                        config.isServerMode() || config.isBrokenServerMode()
                            ? "Could not load server library. Open Downtify, confirm Server mode, and stay signed in."
                            : config.needsUiSync()
                                ? "Open Downtify on this phone once so Android Auto can use your Local or Server connection."
                                : "Could not scan on-device library."
                    );
                    notifyLibraryUpdated();
                }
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
            current.notifyChildrenChanged(LISTEN_ID, Integer.MAX_VALUE, null);
            current.notifyChildrenChanged(ARTISTS_ID, Integer.MAX_VALUE, null);
            current.notifyChildrenChanged(ALBUMS_ID, Integer.MAX_VALUE, null);
            current.notifyChildrenChanged(GENRES_ID, Integer.MAX_VALUE, null);
            current.notifyChildrenChanged(
                RECENT_PLAYED_ID,
                Integer.MAX_VALUE,
                null
            );
            current.notifyChildrenChanged(
                RECENT_ADDED_ID,
                Integer.MAX_VALUE,
                null
            );
        });
    }

    Uri playbackUri(File file) {
        try {
            return FileProvider.getUriForFile(
                this,
                getPackageName() + ".fileprovider",
                file
            );
        } catch (IllegalArgumentException ignored) {
            return Uri.fromFile(file);
        }
    }

    @Nullable
    Uri artworkUriFor(@Nullable File artFile) {
        if (artFile == null || !artFile.isFile()) return null;
        try {
            return FileProvider.getUriForFile(
                this,
                getPackageName() + ".fileprovider",
                artFile
            );
        } catch (IllegalArgumentException ignored) {
            return null;
        }
    }

    private SharedPreferences prefs() {
        return getSharedPreferences(PREFS_NAME, MODE_PRIVATE);
    }

    private void rememberRecent(String mediaId) {
        LinkedHashSet<String> ids = new LinkedHashSet<>();
        ids.add(mediaId);
        for (String existing : loadRecentIds()) {
            if (!mediaId.equals(existing)) ids.add(existing);
            if (ids.size() >= AutoBrowseHelpers.RECENTS_MAX) break;
        }
        prefs()
            .edit()
            .putString(PREFS_RECENTS, String.join("\n", ids))
            .apply();
        mainHandler.post(() -> {
            MediaLibrarySession current = session;
            if (current != null) {
                current.notifyChildrenChanged(
                    RECENT_PLAYED_ID,
                    Integer.MAX_VALUE,
                    null
                );
                current.notifyChildrenChanged(
                    LISTEN_ID,
                    Integer.MAX_VALUE,
                    null
                );
            }
        });
    }

    private List<String> loadRecentIds() {
        String raw = prefs().getString(PREFS_RECENTS, "");
        List<String> ids = new ArrayList<>();
        if (raw == null || raw.isEmpty()) return ids;
        for (String line : raw.split("\n")) {
            String id = line.trim();
            if (!id.isEmpty()) ids.add(id);
        }
        return ids;
    }

    private final class AutoSessionCallback
        implements MediaLibrarySession.Callback {

        @NonNull
        @Override
        public MediaSession.ConnectionResult onConnect(
            @NonNull MediaSession session,
            @NonNull MediaSession.ControllerInfo controller
        ) {
            SessionCommands sessionCommands = MediaSession.ConnectionResult
                .DEFAULT_SESSION_AND_LIBRARY_COMMANDS;
            Player.Commands playerCommands = new Player.Commands.Builder()
                .addAllCommands()
                .build();
            ImmutableList<CommandButton> buttons = transportButtons();
            return new MediaSession.ConnectionResult.AcceptedResultBuilder(session)
                .setAvailableSessionCommands(sessionCommands)
                .setAvailablePlayerCommands(playerCommands)
                .setCustomLayout(buttons)
                .setMediaButtonPreferences(buttons)
                .build();
        }

        @NonNull
        @Override
        public ListenableFuture<LibraryResult<MediaItem>> onGetLibraryRoot(
            @NonNull MediaLibrarySession session,
            @NonNull MediaSession.ControllerInfo browser,
            @Nullable LibraryParams params
        ) {
            requestScan(false);
            // Default: grids for art-forward browsables, lists for tracks.
            Bundle extras = new Bundle();
            extras.putBoolean(CONTENT_STYLE_SUPPORTED, true);
            extras.putInt(CONTENT_STYLE_BROWSABLE_HINT, CONTENT_STYLE_GRID);
            extras.putInt(CONTENT_STYLE_PLAYABLE_HINT, CONTENT_STYLE_LIST);
            LibraryParams.Builder builder = new LibraryParams.Builder()
                .setExtras(extras)
                .setOffline(true);
            if (params != null) {
                builder
                    .setRecent(params.isRecent)
                    .setSuggested(params.isSuggested);
                if (params.isOffline) {
                    builder.setOffline(true);
                }
                if (params.isRecent) {
                    return Futures.immediateFuture(
                        LibraryResult.ofItem(
                            browsable(
                                RECENT_PLAYED_ID,
                                "Recently played",
                                null,
                                true,
                                MediaMetadata.MEDIA_TYPE_FOLDER_MIXED,
                                CONTENT_STYLE_LIST
                            ),
                            builder.build()
                        )
                    );
                }
            }
            return Futures.immediateFuture(
                LibraryResult.ofItem(rootItem(), builder.build())
            );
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
                                ImmutableList.copyOf(childrenFor(parentId)),
                                params
                            )
                        );
                    } catch (Exception error) {
                        future.setException(error);
                    }
                });
                return future;
            }
            return Futures.immediateFuture(
                LibraryResult.ofItemList(
                    ImmutableList.copyOf(childrenFor(parentId)),
                    params
                )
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
            int from = Math.max(0, page) * Math.max(1, pageSize);
            if (pageSize <= 0) {
                return Futures.immediateFuture(
                    LibraryResult.ofItemList(ImmutableList.copyOf(matches), params)
                );
            }
            if (from >= matches.size()) {
                return Futures.immediateFuture(
                    LibraryResult.ofItemList(ImmutableList.of(), params)
                );
            }
            int to = Math.min(from + pageSize, matches.size());
            return Futures.immediateFuture(
                LibraryResult.ofItemList(
                    ImmutableList.copyOf(matches.subList(from, to)),
                    params
                )
            );
        }

        @NonNull
        @Override
        public ListenableFuture<MediaSession.MediaItemsWithStartPosition> onSetMediaItems(
            @NonNull MediaSession session,
            @NonNull MediaSession.ControllerInfo controller,
            @NonNull List<MediaItem> mediaItems,
            int startIndex,
            long startPositionMs
        ) {
            List<MediaItem> resolved = resolvePlayableMediaItems(mediaItems);
            int index = startIndex;
            if (index < 0 || index >= resolved.size()) index = 0;
            return Futures.immediateFuture(
                new MediaSession.MediaItemsWithStartPosition(
                    resolved,
                    index,
                    startPositionMs
                )
            );
        }

        @NonNull
        @Override
        public ListenableFuture<List<MediaItem>> onAddMediaItems(
            @NonNull MediaSession session,
            @NonNull MediaSession.ControllerInfo controller,
            @NonNull List<MediaItem> mediaItems
        ) {
            return Futures.immediateFuture(resolvePlayableMediaItems(mediaItems));
        }
    }

    private List<MediaItem> resolvePlayableMediaItems(List<MediaItem> mediaItems) {
        List<MediaItem> playable = new ArrayList<>();
        LibrarySnapshot current = library();
        boolean enableShuffle = false;
        for (MediaItem item : mediaItems) {
            String id = item.mediaId;
            if (id == null) continue;
            String shuffleTarget = shuffleTargetFor(id);
            if (
                shuffleTarget == null &&
                item.localConfiguration != null
            ) {
                shuffleTarget = shuffleTargetFromUri(item.localConfiguration.uri);
            }
            if (shuffleTarget != null) {
                List<Track> source = SHUFFLE_ID.equals(shuffleTarget)
                    ? current.tracks
                    : tracksForBrowseId(current, shuffleTarget);
                List<Track> shuffled = new ArrayList<>(source);
                Collections.shuffle(shuffled);
                playable.addAll(playableTracks(shuffled));
                enableShuffle = true;
                continue;
            }
            Track track = current.byId.get(id);
            if (track != null) {
                playable.add(track.toPlayableItem());
                continue;
            }
            if (RECENT_PLAYED_ID.equals(id)) {
                playable.addAll(recentPlayedItems());
                continue;
            }
            List<Track> contextTracks = tracksForBrowseId(current, id);
            if (!contextTracks.isEmpty()) {
                // Playing an album / artist / genre folder should shuffle that
                // collection — not only the global "Shuffle all" action.
                boolean scoped =
                    id.startsWith(ARTIST_PREFIX) ||
                    id.startsWith(ALBUM_PREFIX) ||
                    id.startsWith(GENRE_PREFIX);
                List<Track> ordered = new ArrayList<>(contextTracks);
                if (scoped) {
                    Collections.shuffle(ordered);
                    enableShuffle = true;
                }
                playable.addAll(playableTracks(ordered));
            } else if (
                item.localConfiguration != null &&
                !isShuffleActionUri(item.localConfiguration.uri)
            ) {
                playable.add(item);
            }
        }
        final boolean shuffle = enableShuffle;
        mainHandler.post(() -> {
            ExoPlayer currentPlayer = player;
            if (currentPlayer != null) {
                currentPlayer.setShuffleModeEnabled(shuffle);
            }
        });
        return playable;
    }

    /**
     * @return {@link #SHUFFLE_ID} for library-wide shuffle, a browse id for
     * scoped shuffle, or null when the media id is not a shuffle action.
     */
    @Nullable
    private static String shuffleTargetFor(String mediaId) {
        if (SHUFFLE_ID.equals(mediaId)) return SHUFFLE_ID;
        if (mediaId != null && mediaId.startsWith(SHUFFLE_CONTEXT_PREFIX)) {
            return mediaId.substring(SHUFFLE_CONTEXT_PREFIX.length());
        }
        return null;
    }

    @Nullable
    private static String shuffleTargetFromUri(@Nullable Uri uri) {
        if (!isShuffleActionUri(uri)) return null;
        String path = uri.getLastPathSegment();
        if (path == null || path.isEmpty() || "all".equals(path)) {
            return SHUFFLE_ID;
        }
        return Uri.decode(path);
    }

    private static boolean isShuffleActionUri(@Nullable Uri uri) {
        return uri != null &&
        "downtify".equals(uri.getScheme()) &&
        "shuffle".equals(uri.getHost());
    }

    private static Uri shuffleActionUri(@Nullable String browseId) {
        if (browseId == null || browseId.isEmpty()) {
            return Uri.parse("downtify://shuffle/all");
        }
        return Uri.parse("downtify://shuffle/" + Uri.encode(browseId));
    }

    private static List<Track> tracksForBrowseId(
        LibrarySnapshot current,
        String id
    ) {
        if (id == null || id.isEmpty()) return Collections.emptyList();
        if (id.startsWith(ARTIST_PREFIX)) {
            List<Track> tracks = current.byArtist.get(id);
            return tracks == null ? Collections.emptyList() : tracks;
        }
        if (id.startsWith(ALBUM_PREFIX)) {
            List<Track> tracks = current.byAlbum.get(id);
            return tracks == null ? Collections.emptyList() : tracks;
        }
        if (id.startsWith(GENRE_PREFIX)) {
            List<Track> tracks = current.byGenre.get(id);
            return tracks == null ? Collections.emptyList() : tracks;
        }
        if (id.startsWith(ARTIST_LETTER_PREFIX)) {
            String base = AutoBrowseHelpers.stripPageSuffix(id, PAGE_MARKER);
            return current.tracksForArtistLetter(base);
        }
        if (id.startsWith(ALBUM_LETTER_PREFIX)) {
            String base = AutoBrowseHelpers.stripPageSuffix(id, PAGE_MARKER);
            return current.tracksForAlbumLetter(base);
        }
        if (RECENT_ADDED_ID.equals(id)) {
            return current.recentlyAdded;
        }
        return Collections.emptyList();
    }

    private List<MediaItem> searchTracks(String query) {
        String needle = AutoBrowseHelpers.normalize(query);
        List<MediaItem> matches = new ArrayList<>();
        if (needle.isEmpty()) return matches;
        for (Track track : library().tracks) {
            if (
                AutoBrowseHelpers.normalize(track.title).contains(needle) ||
                AutoBrowseHelpers.normalize(track.artist).contains(needle) ||
                AutoBrowseHelpers.normalize(track.album).contains(needle) ||
                AutoBrowseHelpers.normalize(track.genre).contains(needle)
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
            MediaMetadata.MEDIA_TYPE_FOLDER_MIXED,
            CONTENT_STYLE_LIST
        );
    }

    private MediaItem itemFor(String mediaId) {
        if (ROOT_ID.equals(mediaId)) return rootItem();
        if (LISTEN_ID.equals(mediaId)) {
            return browsable(
                LISTEN_ID,
                "Listen",
                null,
                false,
                MediaMetadata.MEDIA_TYPE_FOLDER_MIXED,
                CONTENT_STYLE_LIST,
                firstLibraryArt(library()),
                firstLibraryArtData(library())
            );
        }
        if (ARTISTS_ID.equals(mediaId)) {
            // Letter index is a list; grids are for real artist/album tiles.
            return browsable(
                ARTISTS_ID,
                "Artists",
                null,
                false,
                MediaMetadata.MEDIA_TYPE_FOLDER_ARTISTS,
                CONTENT_STYLE_LIST,
                firstLibraryArt(library()),
                firstLibraryArtData(library())
            );
        }
        if (ALBUMS_ID.equals(mediaId)) {
            return browsable(
                ALBUMS_ID,
                "Albums",
                null,
                false,
                MediaMetadata.MEDIA_TYPE_FOLDER_ALBUMS,
                CONTENT_STYLE_LIST,
                firstLibraryArt(library()),
                firstLibraryArtData(library())
            );
        }
        if (GENRES_ID.equals(mediaId)) {
            return browsable(
                GENRES_ID,
                "Genres",
                null,
                false,
                MediaMetadata.MEDIA_TYPE_FOLDER_GENRES,
                CONTENT_STYLE_LIST,
                firstLibraryArt(library()),
                firstLibraryArtData(library())
            );
        }
        if (SHUFFLE_ID.equals(mediaId)) {
            return playableAction(
                SHUFFLE_ID,
                "Shuffle all",
                "Play everything shuffled",
                firstLibraryArt(library()),
                firstLibraryArtData(library())
            );
        }
        if (mediaId.startsWith(SHUFFLE_CONTEXT_PREFIX)) {
            String target = mediaId.substring(SHUFFLE_CONTEXT_PREFIX.length());
            MediaItem action = shuffleActionFor(target, library());
            // Preserve the exact media id (includes shuffle prefix).
            return playableAction(
                mediaId,
                action.mediaMetadata.title == null
                    ? "Shuffle"
                    : action.mediaMetadata.title.toString(),
                action.mediaMetadata.subtitle == null
                    ? null
                    : action.mediaMetadata.subtitle.toString(),
                artUriForBrowseId(library(), target),
                artDataForBrowseId(library(), target)
            );
        }
        if (RECENT_PLAYED_ID.equals(mediaId)) {
            return browsable(
                RECENT_PLAYED_ID,
                "Recently played",
                null,
                true,
                MediaMetadata.MEDIA_TYPE_FOLDER_MIXED,
                CONTENT_STYLE_LIST,
                firstRecentArtUri(),
                firstRecentArtData()
            );
        }
        if (RECENT_ADDED_ID.equals(mediaId)) {
            LibrarySnapshot current = library();
            Uri art =
                current.recentlyAdded.isEmpty()
                    ? null
                    : current.recentlyAdded.get(0).artworkUri;
            byte[] artData =
                current.recentlyAdded.isEmpty()
                    ? null
                    : current.recentlyAdded.get(0).artworkData;
            return browsable(
                RECENT_ADDED_ID,
                "Recently added",
                null,
                true,
                MediaMetadata.MEDIA_TYPE_FOLDER_MIXED,
                CONTENT_STYLE_LIST,
                art,
                artData
            );
        }

        LibrarySnapshot current = library();
        Track track = current.byId.get(mediaId);
        if (track != null) return track.toPlayableItem();

        String baseId = AutoBrowseHelpers.stripPageSuffix(mediaId, PAGE_MARKER);
        if (baseId.startsWith(ARTIST_LETTER_PREFIX)) {
            MediaItem cached = current.artistLetterItems.get(baseId);
            if (cached != null) return cached;
            String letter = baseId.substring(ARTIST_LETTER_PREFIX.length());
            return browsable(
                mediaId,
                letter,
                "Artists",
                false,
                MediaMetadata.MEDIA_TYPE_FOLDER_ARTISTS,
                CONTENT_STYLE_GRID,
                null,
                AutoArtwork.letterTileJpeg(letter)
            );
        }
        if (baseId.startsWith(ALBUM_LETTER_PREFIX)) {
            MediaItem cached = current.albumLetterItems.get(baseId);
            if (cached != null) return cached;
            String letter = baseId.substring(ALBUM_LETTER_PREFIX.length());
            return browsable(
                mediaId,
                letter,
                "Albums",
                false,
                MediaMetadata.MEDIA_TYPE_FOLDER_ALBUMS,
                CONTENT_STYLE_GRID,
                null,
                AutoArtwork.letterTileJpeg(letter)
            );
        }
        if (mediaId.startsWith(ARTIST_PREFIX)) {
            String artist = current.artistNames.get(mediaId);
            if (artist != null) {
                return browsable(
                    mediaId,
                    artist,
                    null,
                    true,
                    MediaMetadata.MEDIA_TYPE_ARTIST,
                    CONTENT_STYLE_GRID,
                    current.artUriForArtist(mediaId),
                    current.artDataForArtist(mediaId)
                );
            }
        }
        if (mediaId.startsWith(ALBUM_PREFIX)) {
            String album = current.albumNames.get(mediaId);
            if (album != null) {
                List<Track> albumTracks = current.byAlbum.get(mediaId);
                String artist =
                    albumTracks == null || albumTracks.isEmpty()
                        ? null
                        : albumTracks.get(0).artist;
                return browsable(
                    mediaId,
                    album,
                    artist,
                    true,
                    MediaMetadata.MEDIA_TYPE_ALBUM,
                    CONTENT_STYLE_GRID,
                    current.artUriForAlbum(mediaId),
                    current.artDataForAlbum(mediaId)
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
                    MediaMetadata.MEDIA_TYPE_GENRE,
                    CONTENT_STYLE_LIST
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
                AutoLibraryConfig cfg = AutoLibraryConfig.read(this);
                String title;
                String subtitle;
                if (current.errorMessage != null) {
                    title = "Library unavailable";
                    subtitle = current.errorMessage;
                } else if (cfg.needsUiSync()) {
                    title = "Connect Downtify";
                    subtitle =
                        "Open Downtify on this phone once so Android Auto can use your Local or Server connection.";
                } else if (cfg.isServerMode()) {
                    title = "No server tracks yet";
                    subtitle =
                        "Android Auto uses your Downtify Server connection. Open the app, stay signed in, and wait for the library to load.";
                } else {
                    title = "No on-device tracks yet";
                    subtitle =
                        "Android Auto uses On-device mode music from this phone. Switch connection mode in Downtify settings, or wait for a local scan.";
                }
                roots.add(
                    browsable(
                        LISTEN_ID,
                        title,
                        subtitle,
                        false,
                        MediaMetadata.MEDIA_TYPE_FOLDER_MIXED,
                        CONTENT_STYLE_LIST
                    )
                );
                return roots;
            }
            roots.add(
                browsable(
                    LISTEN_ID,
                    "Listen",
                    "Shuffle, recents, newly added",
                    false,
                    MediaMetadata.MEDIA_TYPE_FOLDER_MIXED,
                    CONTENT_STYLE_LIST
                )
            );
            roots.add(
                browsable(
                    ARTISTS_ID,
                    "Artists",
                    "Browse by artist",
                    false,
                    MediaMetadata.MEDIA_TYPE_FOLDER_ARTISTS,
                    CONTENT_STYLE_LIST,
                    firstLibraryArt(current),
                    firstLibraryArtData(current)
                )
            );
            roots.add(
                browsable(
                    ALBUMS_ID,
                    "Albums",
                    "Browse by album",
                    false,
                    MediaMetadata.MEDIA_TYPE_FOLDER_ALBUMS,
                    CONTENT_STYLE_LIST,
                    firstLibraryArt(current),
                    firstLibraryArtData(current)
                )
            );
            roots.add(
                browsable(
                    GENRES_ID,
                    "Genres",
                    "Browse by genre",
                    false,
                    MediaMetadata.MEDIA_TYPE_FOLDER_GENRES,
                    CONTENT_STYLE_LIST,
                    firstLibraryArt(current),
                    firstLibraryArtData(current)
                )
            );
            return roots;
        }
        if (LISTEN_ID.equals(parentId)) {
            List<MediaItem> items = new ArrayList<>();
            items.add(
                playableAction(
                    SHUFFLE_ID,
                    "Shuffle all",
                    "Play everything shuffled",
                    firstLibraryArt(current),
                    firstLibraryArtData(current)
                )
            );
            List<MediaItem> recent = recentPlayedItems();
            items.add(
                browsable(
                    RECENT_PLAYED_ID,
                    "Recently played",
                    recent.isEmpty()
                        ? "Nothing played yet"
                        : recent.size() + " tracks",
                    true,
                    MediaMetadata.MEDIA_TYPE_FOLDER_MIXED,
                    CONTENT_STYLE_LIST,
                    firstRecentArtUri(),
                    firstRecentArtData()
                )
            );
            Uri addedArt =
                current.recentlyAdded.isEmpty()
                    ? null
                    : current.recentlyAdded.get(0).artworkUri;
            byte[] addedArtData =
                current.recentlyAdded.isEmpty()
                    ? null
                    : current.recentlyAdded.get(0).artworkData;
            items.add(
                browsable(
                    RECENT_ADDED_ID,
                    "Recently added",
                    current.recentlyAdded.isEmpty()
                        ? "No files yet"
                        : current.recentlyAdded.size() + " tracks",
                    true,
                    MediaMetadata.MEDIA_TYPE_FOLDER_MIXED,
                    CONTENT_STYLE_LIST,
                    addedArt,
                    addedArtData
                )
            );
            return items;
        }
        if (RECENT_PLAYED_ID.equals(parentId)) {
            return recentPlayedItems();
        }
        if (RECENT_ADDED_ID.equals(parentId)) {
            return playableTracks(current.recentlyAdded);
        }
        if (ARTISTS_ID.equals(parentId)) {
            return new ArrayList<>(current.artistLetterItems.values());
        }
        if (ALBUMS_ID.equals(parentId)) {
            return new ArrayList<>(current.albumLetterItems.values());
        }
        if (GENRES_ID.equals(parentId)) {
            return cappedWithMore(
                new ArrayList<>(current.genreItems.values()),
                GENRES_ID,
                0
            );
        }

        String baseId = AutoBrowseHelpers.stripPageSuffix(parentId, PAGE_MARKER);
        int page = AutoBrowseHelpers.pageIndexFromId(parentId, PAGE_MARKER);

        if (baseId.startsWith(ARTIST_LETTER_PREFIX)) {
            List<MediaItem> artists = current.artistsForLetter(baseId);
            return cappedWithMore(artists, baseId, page);
        }
        if (baseId.startsWith(ALBUM_LETTER_PREFIX)) {
            List<MediaItem> albums = current.albumsForLetter(baseId);
            return cappedWithMore(albums, baseId, page);
        }
        if (baseId.startsWith(ARTIST_PREFIX)) {
            List<MediaItem> tracks = new ArrayList<>();
            if (page == 0) {
                tracks.add(shuffleActionFor(baseId, current));
            }
            tracks.addAll(
                cappedWithMore(
                    playableTracks(current.byArtist.get(baseId)),
                    baseId,
                    page
                )
            );
            return tracks;
        }
        if (baseId.startsWith(ALBUM_PREFIX)) {
            List<MediaItem> tracks = new ArrayList<>();
            tracks.add(shuffleActionFor(baseId, current));
            tracks.addAll(playableTracks(current.byAlbum.get(baseId)));
            return tracks;
        }
        if (baseId.startsWith(GENRE_PREFIX)) {
            List<MediaItem> tracks = new ArrayList<>();
            if (page == 0) {
                tracks.add(shuffleActionFor(baseId, current));
            }
            tracks.addAll(
                cappedWithMore(
                    playableTracks(current.byGenre.get(baseId)),
                    baseId,
                    page
                )
            );
            return tracks;
        }
        if (parentId.startsWith(MORE_PREFIX)) {
            String target = parentId.substring(MORE_PREFIX.length());
            return childrenFor(target);
        }
        return Collections.emptyList();
    }

    private List<MediaItem> cappedWithMore(
        List<MediaItem> items,
        String baseId,
        int page
    ) {
        if (items == null || items.isEmpty()) return Collections.emptyList();
        List<MediaItem> slice = AutoBrowseHelpers.pageSlice(items, page);
        List<MediaItem> out = new ArrayList<>(slice);
        if (AutoBrowseHelpers.hasMorePage(items.size(), page)) {
            String nextId = AutoBrowseHelpers.withPage(
                baseId,
                PAGE_MARKER,
                page + 1
            );
            out.add(
                browsable(
                    MORE_PREFIX + nextId,
                    "More…",
                    "Next " + AutoBrowseHelpers.MAX_CHILDREN,
                    false,
                    MediaMetadata.MEDIA_TYPE_FOLDER_MIXED,
                    CONTENT_STYLE_LIST
                )
            );
        }
        return out;
    }

    private List<MediaItem> recentPlayedItems() {
        LibrarySnapshot current = library();
        List<MediaItem> items = new ArrayList<>();
        for (String id : loadRecentIds()) {
            Track track = current.byId.get(id);
            if (track != null) items.add(track.toPlayableItem());
            if (items.size() >= AutoBrowseHelpers.RECENTS_MAX) break;
        }
        return items;
    }

    private List<MediaItem> playableTracks(List<Track> tracks) {
        if (tracks == null) return Collections.emptyList();
        List<MediaItem> items = new ArrayList<>();
        for (Track track : tracks) items.add(track.toPlayableItem());
        return items;
    }

    private MediaItem shuffleActionFor(String browseId, LibrarySnapshot current) {
        String title = "Shuffle";
        String subtitle = "Shuffle this collection";
        if (browseId.startsWith(ALBUM_PREFIX)) {
            title = "Shuffle album";
            subtitle = "Play this album shuffled";
        } else if (browseId.startsWith(ARTIST_PREFIX)) {
            title = "Shuffle artist";
            subtitle = "Play this artist's tracks shuffled";
        } else if (browseId.startsWith(GENRE_PREFIX)) {
            title = "Shuffle genre";
            subtitle = "Play this genre shuffled";
        }
        return playableAction(
            SHUFFLE_CONTEXT_PREFIX + browseId,
            title,
            subtitle,
            artUriForBrowseId(current, browseId),
            artDataForBrowseId(current, browseId)
        );
    }

    @Nullable
    private static Uri firstLibraryArt(LibrarySnapshot current) {
        for (Track track : current.tracks) {
            if (track.artworkUri != null) return track.artworkUri;
        }
        return null;
    }

    @Nullable
    private static byte[] firstLibraryArtData(LibrarySnapshot current) {
        for (Track track : current.tracks) {
            if (track.artworkData != null && track.artworkData.length > 0) {
                return track.artworkData;
            }
        }
        return null;
    }

    @Nullable
    private Uri firstRecentArtUri() {
        for (String id : loadRecentIds()) {
            Track track = library().byId.get(id);
            if (track != null && track.artworkUri != null) return track.artworkUri;
        }
        return null;
    }

    @Nullable
    private byte[] firstRecentArtData() {
        for (String id : loadRecentIds()) {
            Track track = library().byId.get(id);
            if (track != null && track.artworkData != null && track.artworkData.length > 0) {
                return track.artworkData;
            }
        }
        return null;
    }

    @Nullable
    private static Uri artUriForBrowseId(LibrarySnapshot current, String id) {
        if (id.startsWith(ARTIST_PREFIX)) return current.artUriForArtist(id);
        if (id.startsWith(ALBUM_PREFIX)) return current.artUriForAlbum(id);
        if (id.startsWith(GENRE_PREFIX)) {
            List<Track> tracks = current.byGenre.get(id);
            if (tracks != null) {
                for (Track track : tracks) {
                    if (track.artworkUri != null) return track.artworkUri;
                }
            }
        }
        return null;
    }

    @Nullable
    private static byte[] artDataForBrowseId(LibrarySnapshot current, String id) {
        if (id.startsWith(ARTIST_PREFIX)) return current.artDataForArtist(id);
        if (id.startsWith(ALBUM_PREFIX)) return current.artDataForAlbum(id);
        if (id.startsWith(GENRE_PREFIX)) {
            List<Track> tracks = current.byGenre.get(id);
            if (tracks != null) {
                for (Track track : tracks) {
                    if (track.artworkData != null && track.artworkData.length > 0) {
                        return track.artworkData;
                    }
                }
            }
        }
        return null;
    }

    private static MediaItem playableAction(
        String mediaId,
        String title,
        @Nullable String subtitle
    ) {
        return playableAction(mediaId, title, subtitle, null, null);
    }

    private static MediaItem playableAction(
        String mediaId,
        String title,
        @Nullable String subtitle,
        @Nullable Uri artworkUri,
        @Nullable byte[] artworkData
    ) {
        Bundle extras = new Bundle();
        extras.putBoolean(CONTENT_STYLE_SUPPORTED, true);
        extras.putInt(CONTENT_STYLE_PLAYABLE_HINT, CONTENT_STYLE_LIST);
        MediaMetadata.Builder metadata = new MediaMetadata.Builder()
            .setTitle(title)
            .setIsBrowsable(false)
            .setIsPlayable(true)
            .setMediaType(MediaMetadata.MEDIA_TYPE_MUSIC)
            .setExtras(extras);
        if (subtitle != null) metadata.setSubtitle(subtitle);
        applyArtwork(metadata, artworkUri, artworkData);
        String shuffleTarget = shuffleTargetFor(mediaId);
        Uri actionUri = shuffleActionUri(
            shuffleTarget == null || SHUFFLE_ID.equals(shuffleTarget)
                ? null
                : shuffleTarget
        );
        return new MediaItem.Builder()
            .setMediaId(mediaId)
            .setUri(actionUri)
            .setMediaMetadata(metadata.build())
            .build();
    }

    private static MediaItem browsable(
        String mediaId,
        String title,
        @Nullable String subtitle,
        boolean playable,
        int mediaType,
        int styleHint
    ) {
        return browsable(
            mediaId,
            title,
            subtitle,
            playable,
            mediaType,
            styleHint,
            null,
            null
        );
    }

    private static MediaItem browsable(
        String mediaId,
        String title,
        @Nullable String subtitle,
        boolean playable,
        int mediaType,
        int styleHint,
        @Nullable Uri artworkUri
    ) {
        return browsable(
            mediaId,
            title,
            subtitle,
            playable,
            mediaType,
            styleHint,
            artworkUri,
            null
        );
    }

    private static MediaItem browsable(
        String mediaId,
        String title,
        @Nullable String subtitle,
        boolean playable,
        int mediaType,
        int styleHint,
        @Nullable Uri artworkUri,
        @Nullable byte[] artworkData
    ) {
        Bundle extras = new Bundle();
        extras.putBoolean(CONTENT_STYLE_SUPPORTED, true);
        extras.putInt(CONTENT_STYLE_BROWSABLE_HINT, styleHint);
        extras.putInt(CONTENT_STYLE_PLAYABLE_HINT, CONTENT_STYLE_LIST);
        MediaMetadata.Builder metadata = new MediaMetadata.Builder()
            .setTitle(title)
            .setIsBrowsable(true)
            .setIsPlayable(playable)
            .setMediaType(mediaType)
            .setExtras(extras);
        if (subtitle != null) metadata.setSubtitle(subtitle);
        applyArtwork(metadata, artworkUri, artworkData);
        return new MediaItem.Builder()
            .setMediaId(mediaId)
            .setMediaMetadata(metadata.build())
            .build();
    }

    private static void applyArtwork(
        MediaMetadata.Builder metadata,
        @Nullable Uri artworkUri,
        @Nullable byte[] artworkData
    ) {
        if (artworkData != null && artworkData.length > 0) {
            metadata.setArtworkData(
                artworkData,
                MediaMetadata.PICTURE_TYPE_FRONT_COVER
            );
        }
        if (artworkUri != null) metadata.setArtworkUri(artworkUri);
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

    private static String trackMediaId(String key) {
        String source = key == null ? "" : key;
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] hash = digest.digest(
                source.getBytes(StandardCharsets.UTF_8)
            );
            StringBuilder hex = new StringBuilder(16);
            for (int i = 0; i < 8; i++) {
                hex.append(String.format(Locale.US, "%02x", hash[i]));
            }
            return TRACK_PREFIX + hex;
        } catch (Exception ignored) {
            return TRACK_PREFIX + Integer.toHexString(source.hashCode());
        }
    }

    private static String trackMediaId(File file) {
        return trackMediaId(file.getAbsolutePath());
    }

    @Nullable
    private static File folderCover(File audioFile) {
        File parent = audioFile.getParentFile();
        File cover = coverInDir(parent);
        if (cover != null) return cover;
        File grand = parent == null ? null : parent.getParentFile();
        return coverInDir(grand);
    }

    @Nullable
    private static File coverInDir(@Nullable File dir) {
        if (dir == null || !dir.isDirectory()) return null;
        for (String name : COVER_NAMES) {
            File candidate = new File(dir, name);
            if (candidate.isFile()) return candidate;
        }
        return null;
    }

    @Nullable
    private File cacheEmbeddedArt(File audioFile, byte[] bytes) {
        if (bytes == null || bytes.length == 0) return null;
        try {
            File dir = new File(getCacheDir(), "auto-art");
            if (!dir.exists() && !dir.mkdirs()) return null;
            String id = trackMediaId(audioFile).substring(TRACK_PREFIX.length());
            File out = new File(dir, id + ".jpg");
            if (!out.exists() || out.length() != bytes.length) {
                try (FileOutputStream fos = new FileOutputStream(out)) {
                    fos.write(bytes);
                }
            }
            return out;
        } catch (Exception ignored) {
            return null;
        }
    }

    private static final class Track {

        @Nullable
        final File file;
        final Uri uri;
        final String mediaId;
        final String title;
        final String artist;
        final String album;
        final String genre;
        final long mtimeMs;
        @Nullable
        final Uri artworkUri;
        @Nullable
        final byte[] artworkData;

        Track(
            File file,
            File root,
            Uri uri,
            AutoLibraryTags.Tags tags,
            @Nullable Uri artworkUri,
            @Nullable byte[] artworkData
        ) {
            this.file = file;
            this.uri = uri;
            this.mediaId = trackMediaId(file);
            this.mtimeMs = file.lastModified();
            this.artworkUri = artworkUri;
            this.artworkData = artworkData;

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

            title = AutoLibraryTags.prefer(tags.title, foundTitle);
            artist = AutoLibraryTags.prefer(tags.artist, foundArtist);
            album = AutoLibraryTags.prefer(tags.album, foundAlbum);
            genre = AutoGenreBrowse.resolveBrowseGenre(
                "",
                AutoLibraryTags.displayGenre(tags.genre)
            );
        }

        Track(
            String relativeFile,
            Uri uri,
            String title,
            String artist,
            String album,
            String genre,
            long mtimeMs,
            @Nullable Uri artworkUri
        ) {
            this.file = null;
            this.uri = uri;
            this.mediaId = trackMediaId("remote:" + relativeFile);
            this.mtimeMs = mtimeMs;
            this.artworkUri = artworkUri;
            this.artworkData = null;
            this.title = title == null || title.trim().isEmpty()
                ? relativeFile
                : title.trim();
            this.artist = artist == null || artist.trim().isEmpty()
                ? "Unknown artist"
                : artist.trim();
            this.album = album == null || album.trim().isEmpty()
                ? "Unknown album"
                : album.trim();
            this.genre = genre == null || genre.trim().isEmpty()
                ? AutoGenreBrowse.OTHER_GENRE
                : genre.trim();
        }

        MediaItem toPlayableItem() {
            Bundle extras = new Bundle();
            extras.putBoolean(CONTENT_STYLE_SUPPORTED, true);
            extras.putInt(CONTENT_STYLE_PLAYABLE_HINT, CONTENT_STYLE_LIST);
            MediaMetadata.Builder metadata = new MediaMetadata.Builder()
                .setTitle(title)
                .setArtist(artist)
                .setAlbumTitle(album)
                .setGenre(genre)
                .setIsBrowsable(false)
                .setIsPlayable(true)
                .setMediaType(MediaMetadata.MEDIA_TYPE_MUSIC)
                .setExtras(extras);
            applyArtwork(metadata, artworkUri, artworkData);
            return new MediaItem.Builder()
                .setMediaId(mediaId)
                .setUri(uri)
                .setMediaMetadata(metadata.build())
                .build();
        }
    }

    private static final class LibrarySnapshot {

        final long createdAtMs;
        final List<Track> tracks;
        final List<Track> recentlyAdded;
        final Map<String, Track> byId;
        final Map<String, MediaItem> artistItems;
        final Map<String, MediaItem> albumItems;
        final Map<String, MediaItem> genreItems;
        final Map<String, MediaItem> artistLetterItems;
        final Map<String, MediaItem> albumLetterItems;
        final Map<String, String> artistNames;
        final Map<String, String> albumNames;
        final Map<String, String> genreNames;
        final Map<String, List<Track>> byArtist;
        final Map<String, List<Track>> byAlbum;
        final Map<String, List<Track>> byGenre;
        final Map<String, List<String>> artistIdsByLetter;
        final Map<String, List<String>> albumIdsByLetter;
        @Nullable
        final String errorMessage;

        LibrarySnapshot(
            long createdAtMs,
            List<Track> tracks,
            List<Track> recentlyAdded,
            Map<String, Track> byId,
            Map<String, MediaItem> artistItems,
            Map<String, MediaItem> albumItems,
            Map<String, MediaItem> genreItems,
            Map<String, MediaItem> artistLetterItems,
            Map<String, MediaItem> albumLetterItems,
            Map<String, String> artistNames,
            Map<String, String> albumNames,
            Map<String, String> genreNames,
            Map<String, List<Track>> byArtist,
            Map<String, List<Track>> byAlbum,
            Map<String, List<Track>> byGenre,
            Map<String, List<String>> artistIdsByLetter,
            Map<String, List<String>> albumIdsByLetter,
            @Nullable String errorMessage
        ) {
            this.createdAtMs = createdAtMs;
            this.tracks = tracks;
            this.recentlyAdded = recentlyAdded;
            this.byId = byId;
            this.artistItems = artistItems;
            this.albumItems = albumItems;
            this.genreItems = genreItems;
            this.artistLetterItems = artistLetterItems;
            this.albumLetterItems = albumLetterItems;
            this.artistNames = artistNames;
            this.albumNames = albumNames;
            this.genreNames = genreNames;
            this.byArtist = byArtist;
            this.byAlbum = byAlbum;
            this.byGenre = byGenre;
            this.artistIdsByLetter = artistIdsByLetter;
            this.albumIdsByLetter = albumIdsByLetter;
            this.errorMessage = errorMessage;
        }

        static LibrarySnapshot empty() {
            return emptyWithError(null);
        }

        static LibrarySnapshot emptyWithError(@Nullable String errorMessage) {
            return new LibrarySnapshot(
                errorMessage == null ? 0L : System.currentTimeMillis(),
                Collections.emptyList(),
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
                Collections.emptyMap(),
                Collections.emptyMap(),
                Collections.emptyMap(),
                Collections.emptyMap(),
                Collections.emptyMap(),
                errorMessage
            );
        }

        List<MediaItem> artistsForLetter(String letterId) {
            List<String> ids = artistIdsByLetter.get(letterId);
            if (ids == null) return Collections.emptyList();
            List<MediaItem> items = new ArrayList<>();
            for (String id : ids) {
                MediaItem item = artistItems.get(id);
                if (item != null) items.add(item);
            }
            return items;
        }

        List<MediaItem> albumsForLetter(String letterId) {
            List<String> ids = albumIdsByLetter.get(letterId);
            if (ids == null) return Collections.emptyList();
            List<MediaItem> items = new ArrayList<>();
            for (String id : ids) {
                MediaItem item = albumItems.get(id);
                if (item != null) items.add(item);
            }
            return items;
        }

        List<Track> tracksForArtistLetter(String letterId) {
            List<Track> out = new ArrayList<>();
            for (MediaItem artist : artistsForLetter(letterId)) {
                List<Track> tracks = byArtist.get(artist.mediaId);
                if (tracks != null) out.addAll(tracks);
            }
            return out;
        }

        List<Track> tracksForAlbumLetter(String letterId) {
            List<Track> out = new ArrayList<>();
            for (MediaItem album : albumsForLetter(letterId)) {
                List<Track> tracks = byAlbum.get(album.mediaId);
                if (tracks != null) out.addAll(tracks);
            }
            return out;
        }

        @Nullable
        Uri artUriForArtist(String artistId) {
            List<Track> tracks = byArtist.get(artistId);
            if (tracks == null) return null;
            for (Track track : tracks) {
                if (track.artworkUri != null) return track.artworkUri;
            }
            return null;
        }

        @Nullable
        byte[] artDataForArtist(String artistId) {
            List<Track> tracks = byArtist.get(artistId);
            if (tracks == null) return null;
            for (Track track : tracks) {
                if (track.artworkData != null && track.artworkData.length > 0) {
                    return track.artworkData;
                }
            }
            return null;
        }

        @Nullable
        Uri artUriForAlbum(String albumId) {
            List<Track> tracks = byAlbum.get(albumId);
            if (tracks == null || tracks.isEmpty()) return null;
            return tracks.get(0).artworkUri;
        }

        @Nullable
        byte[] artDataForAlbum(String albumId) {
            List<Track> tracks = byAlbum.get(albumId);
            if (tracks == null || tracks.isEmpty()) return null;
            return tracks.get(0).artworkData;
        }

        static LibrarySnapshot scanRemote(
            AutoLibraryConfig config,
            DowntifyAutoService service
        ) throws Exception {
            List<AutoRemoteLibrary.RemoteTrack> remote =
                AutoRemoteLibrary.fetch(config);
            List<Track> tracks = new ArrayList<>();
            for (AutoRemoteLibrary.RemoteTrack item : remote) {
                String genre = AutoGenreBrowse.resolveBrowseGenre(
                    item.browseGenre,
                    item.genre
                );
                Uri artUri = Uri.parse(config.coverUrl(item.file));
                tracks.add(
                    new Track(
                        item.file,
                        Uri.parse(config.downloadUrl(item.file)),
                        item.title,
                        item.artist,
                        item.album,
                        genre,
                        item.mtimeMs,
                        artUri
                    )
                );
            }
            return buildFromTracks(tracks);
        }

        static LibrarySnapshot scanLocal(File root, DowntifyAutoService service) {
            List<File> files = new ArrayList<>();
            if (root.isDirectory()) collectAudioFiles(root, files);
            files.sort(Comparator.comparing(File::getAbsolutePath));

            List<Track> tracks = new ArrayList<>();
            for (File file : files) {
                AutoLibraryTags.Tags tags = AutoLibraryTags.readTags(file);
                File cover = folderCover(file);
                byte[] artData = AutoArtwork.loadScaledJpeg(cover);
                if (artData == null && tags.embeddedArt != null) {
                    artData = AutoArtwork.scaleToJpeg(tags.embeddedArt);
                    if (cover == null) {
                        cover = service.cacheEmbeddedArt(file, tags.embeddedArt);
                    }
                } else if (cover == null && tags.embeddedArt != null) {
                    cover = service.cacheEmbeddedArt(file, tags.embeddedArt);
                }
                Uri artUri = service.artworkUriFor(cover);
                tracks.add(
                    new Track(
                        file,
                        root,
                        service.playbackUri(file),
                        tags,
                        artUri,
                        artData
                    )
                );
            }
            return buildFromTracks(tracks);
        }

        static LibrarySnapshot buildFromTracks(List<Track> sourceTracks) {
            List<Track> tracks = new ArrayList<>(sourceTracks);
            Map<String, Track> byId = new LinkedHashMap<>();
            Map<String, MediaItem> artistItems = new LinkedHashMap<>();
            Map<String, MediaItem> albumItems = new LinkedHashMap<>();
            Map<String, MediaItem> genreItems = new LinkedHashMap<>();
            Map<String, MediaItem> artistLetterItems = new LinkedHashMap<>();
            Map<String, MediaItem> albumLetterItems = new LinkedHashMap<>();
            Map<String, String> artistNames = new LinkedHashMap<>();
            Map<String, String> albumNames = new LinkedHashMap<>();
            Map<String, String> genreNames = new LinkedHashMap<>();
            Map<String, List<Track>> byArtist = new LinkedHashMap<>();
            Map<String, List<Track>> byAlbum = new LinkedHashMap<>();
            Map<String, List<Track>> byGenre = new LinkedHashMap<>();
            Map<String, List<String>> artistIdsByLetter = new LinkedHashMap<>();
            Map<String, List<String>> albumIdsByLetter = new LinkedHashMap<>();

            for (Track track : tracks) {
                byId.put(track.mediaId, track);

                String artistId =
                    ARTIST_PREFIX + AutoBrowseHelpers.safeIdPart(track.artist);
                String albumId =
                    ALBUM_PREFIX +
                    AutoBrowseHelpers.safeIdPart(track.album) +
                    ":" +
                    AutoBrowseHelpers.safeIdPart(track.artist);
                artistNames.putIfAbsent(artistId, track.artist);
                albumNames.putIfAbsent(albumId, track.album);
                byArtist
                    .computeIfAbsent(artistId, ignored -> new ArrayList<>())
                    .add(track);
                byAlbum
                    .computeIfAbsent(albumId, ignored -> new ArrayList<>())
                    .add(track);
                String genreName = track.genre == null || track.genre.trim().isEmpty()
                    ? AutoGenreBrowse.OTHER_GENRE
                    : track.genre.trim();
                String genreId =
                    GENRE_PREFIX + AutoBrowseHelpers.safeIdPart(genreName);
                if (!genreId.equals(GENRE_PREFIX)) {
                    genreNames.putIfAbsent(genreId, genreName);
                    byGenre
                        .computeIfAbsent(genreId, ignored -> new ArrayList<>())
                        .add(track);
                }
            }

            byGenre = AutoGenreBrowse.filterSparseGenres(
                byGenre,
                genreNames,
                GENRE_PREFIX + AutoBrowseHelpers.safeIdPart(AutoGenreBrowse.OTHER_GENRE)
            );

            List<String> artistIds = new ArrayList<>(artistNames.keySet());
            artistIds.sort(
                Comparator.comparing(id ->
                    AutoBrowseHelpers.normalize(artistNames.get(id))
                )
            );
            for (String id : artistIds) {
                List<Track> artistTracks = byArtist.get(id);
                String subtitle =
                    artistTracks == null || artistTracks.size() == 1
                        ? "1 track"
                        : artistTracks.size() + " tracks";
                Uri art = null;
                byte[] artData = null;
                if (artistTracks != null) {
                    for (Track t : artistTracks) {
                        if (art == null && t.artworkUri != null) art = t.artworkUri;
                        if (
                            artData == null &&
                            t.artworkData != null &&
                            t.artworkData.length > 0
                        ) {
                            artData = t.artworkData;
                        }
                        if (art != null && artData != null) break;
                    }
                }
                artistItems.put(
                    id,
                    browsable(
                        id,
                        artistNames.get(id),
                        subtitle,
                        true,
                        MediaMetadata.MEDIA_TYPE_ARTIST,
                        CONTENT_STYLE_GRID,
                        art,
                        artData
                    )
                );
                sortTracks(artistTracks);
                String letter = AutoBrowseHelpers.letterBucket(artistNames.get(id));
                String letterId = ARTIST_LETTER_PREFIX + letter;
                artistIdsByLetter
                    .computeIfAbsent(letterId, ignored -> new ArrayList<>())
                    .add(id);
            }

            List<String> albumIds = new ArrayList<>(albumNames.keySet());
            albumIds.sort(
                Comparator.comparing(id ->
                    AutoBrowseHelpers.normalize(albumNames.get(id))
                )
            );
            for (String id : albumIds) {
                List<Track> albumTracks = byAlbum.get(id);
                String artist =
                    albumTracks == null || albumTracks.isEmpty()
                        ? null
                        : albumTracks.get(0).artist;
                Uri art =
                    albumTracks == null || albumTracks.isEmpty()
                        ? null
                        : albumTracks.get(0).artworkUri;
                byte[] artData =
                    albumTracks == null || albumTracks.isEmpty()
                        ? null
                        : albumTracks.get(0).artworkData;
                albumItems.put(
                    id,
                    browsable(
                        id,
                        albumNames.get(id),
                        artist,
                        true,
                        MediaMetadata.MEDIA_TYPE_ALBUM,
                        CONTENT_STYLE_GRID,
                        art,
                        artData
                    )
                );
                sortTracks(albumTracks);
                String letter = AutoBrowseHelpers.letterBucket(albumNames.get(id));
                String letterId = ALBUM_LETTER_PREFIX + letter;
                albumIdsByLetter
                    .computeIfAbsent(letterId, ignored -> new ArrayList<>())
                    .add(id);
            }

            List<String> genreIds = new ArrayList<>(genreNames.keySet());
            genreIds.sort(
                Comparator.comparing(id ->
                    AutoBrowseHelpers.normalize(genreNames.get(id))
                )
            );
            for (String id : genreIds) {
                List<Track> genreTracks = byGenre.get(id);
                String subtitle =
                    genreTracks == null || genreTracks.size() == 1
                        ? "1 track"
                        : genreTracks.size() + " tracks";
                Uri genreArt = null;
                byte[] genreArtData = null;
                if (genreTracks != null) {
                    for (Track t : genreTracks) {
                        if (genreArt == null && t.artworkUri != null) {
                            genreArt = t.artworkUri;
                        }
                        if (
                            genreArtData == null &&
                            t.artworkData != null &&
                            t.artworkData.length > 0
                        ) {
                            genreArtData = t.artworkData;
                        }
                        if (genreArt != null && genreArtData != null) break;
                    }
                }
                genreItems.put(
                    id,
                    browsable(
                        id,
                        genreNames.get(id),
                        subtitle,
                        true,
                        MediaMetadata.MEDIA_TYPE_GENRE,
                        CONTENT_STYLE_LIST,
                        genreArt,
                        genreArtData
                    )
                );
                sortTracks(genreTracks);
            }

            List<String> artistLetters = new ArrayList<>(
                artistIdsByLetter.keySet()
            );
            artistLetters.sort(Comparator.comparing(id ->
                id.substring(ARTIST_LETTER_PREFIX.length())
            ));
            // Put '#' last
            artistLetters.sort((a, b) -> {
                String la = a.substring(ARTIST_LETTER_PREFIX.length());
                String lb = b.substring(ARTIST_LETTER_PREFIX.length());
                if ("#".equals(la) && !"#".equals(lb)) return 1;
                if ("#".equals(lb) && !"#".equals(la)) return -1;
                return la.compareTo(lb);
            });
            for (String letterId : artistLetters) {
                String letter = letterId.substring(ARTIST_LETTER_PREFIX.length());
                List<String> ids = artistIdsByLetter.get(letterId);
                int count = ids == null ? 0 : ids.size();
                Uri letterArt = null;
                byte[] letterArtData = null;
                if (ids != null) {
                    for (String artistId : ids) {
                        List<Track> artistTracks = byArtist.get(artistId);
                        if (artistTracks == null) continue;
                        for (Track track : artistTracks) {
                            if (letterArt == null && track.artworkUri != null) {
                                letterArt = track.artworkUri;
                            }
                            if (
                                letterArtData == null &&
                                track.artworkData != null &&
                                track.artworkData.length > 0
                            ) {
                                letterArtData = track.artworkData;
                            }
                            if (letterArt != null && letterArtData != null) break;
                        }
                        if (letterArt != null && letterArtData != null) break;
                    }
                }
                if (letterArtData == null) {
                    letterArtData = AutoArtwork.letterTileJpeg(letter);
                }
                artistLetterItems.put(
                    letterId,
                    browsable(
                        letterId,
                        letter,
                        count == 1 ? "1 artist" : count + " artists",
                        false,
                        MediaMetadata.MEDIA_TYPE_FOLDER_ARTISTS,
                        CONTENT_STYLE_GRID,
                        letterArt,
                        letterArtData
                    )
                );
            }

            List<String> albumLetters = new ArrayList<>(albumIdsByLetter.keySet());
            albumLetters.sort((a, b) -> {
                String la = a.substring(ALBUM_LETTER_PREFIX.length());
                String lb = b.substring(ALBUM_LETTER_PREFIX.length());
                if ("#".equals(la) && !"#".equals(lb)) return 1;
                if ("#".equals(lb) && !"#".equals(la)) return -1;
                return la.compareTo(lb);
            });
            for (String letterId : albumLetters) {
                String letter = letterId.substring(ALBUM_LETTER_PREFIX.length());
                List<String> ids = albumIdsByLetter.get(letterId);
                int count = ids == null ? 0 : ids.size();
                Uri letterArt = null;
                byte[] letterArtData = null;
                if (ids != null) {
                    for (String albumId : ids) {
                        List<Track> albumTracks = byAlbum.get(albumId);
                        if (albumTracks == null || albumTracks.isEmpty()) continue;
                        Track track = albumTracks.get(0);
                        if (letterArt == null && track.artworkUri != null) {
                            letterArt = track.artworkUri;
                        }
                        if (
                            letterArtData == null &&
                            track.artworkData != null &&
                            track.artworkData.length > 0
                        ) {
                            letterArtData = track.artworkData;
                        }
                        if (letterArt != null && letterArtData != null) break;
                    }
                }
                if (letterArtData == null) {
                    letterArtData = AutoArtwork.letterTileJpeg(letter);
                }
                albumLetterItems.put(
                    letterId,
                    browsable(
                        letterId,
                        letter,
                        count == 1 ? "1 album" : count + " albums",
                        false,
                        MediaMetadata.MEDIA_TYPE_FOLDER_ALBUMS,
                        CONTENT_STYLE_GRID,
                        letterArt,
                        letterArtData
                    )
                );
            }

            sortTracks(tracks);
            List<Track> recentlyAdded = new ArrayList<>(tracks);
            recentlyAdded.sort((a, b) -> Long.compare(b.mtimeMs, a.mtimeMs));
            if (recentlyAdded.size() > AutoBrowseHelpers.RECENTS_MAX) {
                recentlyAdded = new ArrayList<>(
                    recentlyAdded.subList(0, AutoBrowseHelpers.RECENTS_MAX)
                );
            }

            return new LibrarySnapshot(
                System.currentTimeMillis(),
                tracks,
                recentlyAdded,
                byId,
                artistItems,
                albumItems,
                genreItems,
                artistLetterItems,
                albumLetterItems,
                artistNames,
                albumNames,
                genreNames,
                byArtist,
                byAlbum,
                byGenre,
                artistIdsByLetter,
                albumIdsByLetter,
                null
            );
        }

        private static void sortTracks(List<Track> tracks) {
            if (tracks == null) return;
            tracks.sort(
                Comparator.comparing((Track track) ->
                    AutoBrowseHelpers.normalize(track.artist)
                )
                    .thenComparing(track ->
                        AutoBrowseHelpers.normalize(track.album)
                    )
                    .thenComparing(track ->
                        AutoBrowseHelpers.normalize(track.title)
                    )
            );
        }
    }
}
