<template>
  <div class="library-view">
    <Navbar />

    <div class="library-page">
      <div class="library-chrome">
        <div
          v-if="error"
          class="surface mb-3 flex items-center gap-3 rounded-2xl p-4 text-sm text-error"
        >
          <Icon
            icon="clarity:exclamation-circle-line"
            class="h-5 w-5 shrink-0"
          />
          <span>{{ error }}</span>
        </div>

        <div v-if="files.length > 0" class="library-chrome-tools space-y-2">
          <form class="library-search" @submit.prevent="submitLibrarySearch">
            <SearchField
              root-class="w-full flex-1"
              v-model="librarySearchQuery"
              :placeholder="t('library.searchPlaceholder')"
              :aria-label="t('library.searchPlaceholder')"
              :submit-disabled="!librarySearchActive"
              @clear="clearLibrarySearch"
              @submit="submitLibrarySearch"
            />
          </form>

          <div class="library-tabs">
            <button
              class="library-tab-btn"
              :class="
                viewMode === 'artists'
                  ? 'library-tab-btn-active'
                  : 'library-tab-btn-inactive'
              "
              @click="showArtists"
            >
              {{ t('library.artists') }}
            </button>
            <button
              class="library-tab-btn"
              :class="
                viewMode === 'albums'
                  ? 'library-tab-btn-active'
                  : 'library-tab-btn-inactive'
              "
              @click="showAlbums"
            >
              {{ t('library.albums') }}
            </button>
            <button
              class="library-tab-btn"
              :class="
                viewMode === 'tracks'
                  ? 'library-tab-btn-active'
                  : 'library-tab-btn-inactive'
              "
              @click="showTracks"
            >
              {{ t('library.tracks') }}
            </button>
            <button
              class="library-tab-btn"
              :class="
                viewMode === 'genres'
                  ? 'library-tab-btn-active'
                  : 'library-tab-btn-inactive'
              "
              @click="showGenres"
            >
              {{ t('library.genres') }}
            </button>
          </div>
        </div>

        <div
          v-if="viewMode === 'artists' && selectedArtist && !selectedAlbum"
          class="library-drill-header"
        >
          <div class="library-drill-toolbar">
            <button class="library-drill-back" @click="closeArtist">
              <Icon icon="clarity:angle-line" class="h-4 w-4 rotate-[-90deg]" />
              {{ t('library.backToArtists') }}
            </button>
            <div class="library-drill-actions">
              <LibraryArtistMonitor :artist-name="selectedArtist.name" />
            </div>
          </div>
          <div class="library-drill-main library-drill-main-with-play">
            <div class="min-w-0">
              <h2 class="library-drill-title">
                {{ selectedArtist.name }}
              </h2>
              <p class="library-drill-meta">
                {{
                  t('library.artistMeta', {
                    tracks: selectedArtist.files.length,
                    albums: selectedArtist.albumCount,
                  })
                }}
              </p>
            </div>
            <button
              v-if="selectedArtist.files.length"
              type="button"
              class="library-drill-play"
              :title="t('player.playAll')"
              @click="playArtist(selectedArtist)"
            >
              <Icon icon="clarity:play-line" class="h-4 w-4 shrink-0" />
              <span>{{ t('player.playAll') }}</span>
            </button>
          </div>
          <div class="artist-detail-tabs" role="tablist">
            <button
              type="button"
              class="artist-detail-tab-btn"
              :class="
                selectedArtistDetailTab === 'albums'
                  ? 'library-tab-btn-active'
                  : 'library-tab-btn-inactive'
              "
              role="tab"
              :aria-selected="selectedArtistDetailTab === 'albums'"
              @click="showArtistAlbumsTab"
            >
              {{ t('library.artistAlbumsTab') }}
            </button>
            <button
              type="button"
              class="artist-detail-tab-btn"
              :class="
                selectedArtistDetailTab === 'download'
                  ? 'library-tab-btn-active'
                  : 'library-tab-btn-inactive'
              "
              role="tab"
              :aria-selected="selectedArtistDetailTab === 'download'"
              @click="showArtistDownloadTab"
            >
              {{ t('library.artistDownloadTab') }}
            </button>
          </div>
        </div>

        <div
          v-if="viewMode === 'genres' && selectedGenreName"
          class="library-drill-header"
        >
          <button class="library-drill-back" @click="closeGenre">
            <Icon icon="clarity:angle-line" class="h-4 w-4 rotate-[-90deg]" />
            {{ t('library.backToGenres') }}
          </button>
          <div class="library-drill-main">
            <h2 class="library-drill-title">
              {{ selectedGenreName }}
            </h2>
            <p class="library-drill-meta">
              {{
                t('library.genreMeta', {
                  tracks: selectedGenreFiles.length,
                })
              }}
            </p>
          </div>
        </div>

        <div v-if="selectedAlbum" class="library-drill-header">
          <button class="library-drill-back" @click="closeAlbum">
            <Icon icon="clarity:angle-line" class="h-4 w-4 rotate-[-90deg]" />
            {{
              selectedArtist ? t('library.backToAlbums') : t('library.albums')
            }}
          </button>
          <div class="library-drill-main">
            <h2 class="library-drill-title">
              {{ selectedAlbum.name }}
            </h2>
            <p class="library-drill-meta">
              {{ albumArtistsLabel(selectedAlbum) }} -
              {{
                t('library.albumMeta', { tracks: selectedAlbum.files.length })
              }}
            </p>
          </div>
        </div>
      </div>

      <div class="library-browse-slot">
        <div
          v-if="loading && files.length === 0"
          class="panel-glow-shell panel-glow-shell-grow surface min-h-0 rounded-3xl"
        >
          <div class="library-browse panel-glow-inner p-3 sm:p-5">
            <div class="library-browse-body">
              <div class="library-browse-grid">
                <div
                  v-for="n in 6"
                  :key="n"
                  class="skeleton aspect-square rounded-2xl"
                />
              </div>
            </div>
          </div>
        </div>

        <div
          v-else-if="files.length === 0"
          class="panel-glow-shell panel-glow-shell-grow surface min-h-0 rounded-3xl"
        >
          <div
            class="library-browse panel-glow-inner flex flex-col p-12 text-center"
          >
            <div
              class="library-browse-body flex flex-col items-center justify-center"
            >
              <Icon
                icon="clarity:library-line"
                class="mb-4 h-12 w-12 text-base-content/20"
              />
              <p class="text-sm text-base-content/50">
                {{ t('library.empty') }}
              </p>
              <p class="mt-1 text-xs text-base-content/40">
                {{ t('library.emptyHint') }}
              </p>
            </div>
          </div>
        </div>

        <div
          v-else
          class="panel-glow-shell panel-glow-shell-grow surface min-h-0 rounded-3xl"
        >
          <div class="library-browse panel-glow-inner p-3 sm:p-5">
            <div
              ref="browseBodyRef"
              class="library-browse-body"
              @scroll.passive="onBrowseScroll"
            >
              <div v-if="showLibraryNoSearchResults">
                <div
                  v-if="librarySearchIsUrl"
                  class="flex flex-col items-center gap-4 px-4 py-10 text-center"
                >
                  <Icon
                    icon="clarity:link-line"
                    class="h-10 w-10 text-base-content/20"
                  />
                  <div>
                    <p class="text-sm font-semibold">
                      {{ t('library.notInLibrary') }}
                    </p>
                    <p class="mt-1 text-xs text-base-content/50">
                      {{ t('library.downloadFromLinkHint') }}
                    </p>
                  </div>
                  <button
                    type="button"
                    class="btn btn-primary rounded-full"
                    @click="downloadFromLibrarySearchUrl"
                  >
                    <Icon icon="clarity:download-line" class="h-4 w-4" />
                    {{ t('library.downloadFromLink') }}
                  </button>
                </div>
                <template v-else>
                  <div
                    class="mb-1 flex flex-col items-center px-4 py-6 text-center"
                  >
                    <Icon
                      icon="clarity:search-line"
                      class="mb-3 h-10 w-10 text-base-content/20"
                    />
                    <p class="text-sm text-base-content/50">
                      {{ t('library.noSearchResults') }}
                    </p>
                  </div>
                  <ServerConnectionPrompt v-if="needsServerConnection()" />
                  <LibraryDownloadOffers
                    v-else
                    :items="onlineResults"
                    :loading="onlineLoading"
                    :error="onlineError"
                    @download="queueOnlineDownload"
                  />
                </template>
              </div>

              <ul
                v-else-if="viewMode === 'artists' && !selectedArtist"
                class="library-browse-grid"
                :style="virtualGridStyle"
              >
                <li
                  v-for="artist in renderedArtists"
                  :key="artist.name"
                  class="browse-tile-shell"
                >
                  <article
                    class="library-browse-card"
                    role="button"
                    tabindex="0"
                    @click="openArtist(artist.name)"
                    @keydown.enter="openArtist(artist.name)"
                    @keydown.space.prevent="openArtist(artist.name)"
                  >
                    <div class="library-browse-card-cover">
                      <CoverImage
                        v-if="
                          artistCoverProps(artist).src ||
                          artistCoverProps(artist).fallbacks.length
                        "
                        :key="`artist:${artist.name}`"
                        :src="artistCoverProps(artist).src"
                        :fallbacks="artistCoverProps(artist).fallbacks"
                        :alt="artist.name"
                        img-class="absolute inset-0 h-full w-full object-cover"
                      >
                        <template #fallback>
                          <Icon
                            icon="clarity:user-line"
                            class="absolute left-1/2 top-1/2 h-8 w-8 -translate-x-1/2 -translate-y-1/2 text-base-content/40"
                          />
                        </template>
                      </CoverImage>
                      <Icon
                        v-else
                        icon="clarity:user-line"
                        class="absolute left-1/2 top-1/2 h-8 w-8 -translate-x-1/2 -translate-y-1/2 text-base-content/40"
                      />
                      <button
                        type="button"
                        class="library-browse-card-play"
                        :title="t('library.playArtist')"
                        @click.stop="playArtist(artist)"
                      >
                        <Icon icon="clarity:play-line" class="h-4 w-4" />
                      </button>
                      <LibraryArtistMonitorBadge :artist-name="artist.name" />
                    </div>
                    <div class="library-browse-card-body">
                      <p class="library-browse-card-title">{{ artist.name }}</p>
                      <p class="library-browse-card-sub">
                        {{
                          t('library.artistMeta', {
                            tracks: artist.files.length,
                            albums: artist.albumCount,
                          })
                        }}
                      </p>
                    </div>
                  </article>
                </li>
              </ul>

              <ul
                v-else-if="
                  (viewMode === 'albums' ||
                    (viewMode === 'artists' &&
                      selectedArtist &&
                      selectedArtistDetailTab === 'albums')) &&
                  !selectedAlbum
                "
                class="library-browse-grid"
                :style="virtualGridStyle"
              >
                <li
                  v-for="album in renderedVisibleAlbums"
                  :key="album.key"
                  class="browse-tile-shell"
                >
                  <article
                    class="library-browse-card"
                    role="button"
                    tabindex="0"
                    @click="openAlbum(album)"
                    @keydown.enter="openAlbum(album)"
                    @keydown.space.prevent="openAlbum(album)"
                  >
                    <div class="library-browse-card-cover">
                      <CoverImage
                        :key="album.coverFile"
                        :src="albumCoverSourcesFor(album.coverFile).src"
                        :fallbacks="
                          albumCoverSourcesFor(album.coverFile).fallbacks
                        "
                        :alt="album.name"
                        img-class="absolute inset-0 h-full w-full object-cover"
                      >
                        <template #fallback>
                          <Icon
                            icon="clarity:album-line"
                            class="absolute left-1/2 top-1/2 h-8 w-8 -translate-x-1/2 -translate-y-1/2 text-base-content/40"
                          />
                        </template>
                      </CoverImage>
                      <button
                        type="button"
                        class="library-browse-card-play"
                        :title="t('library.playAlbum')"
                        @click.stop="playAlbum(album)"
                      >
                        <Icon icon="clarity:play-line" class="h-4 w-4" />
                      </button>
                    </div>
                    <div class="library-browse-card-body">
                      <p class="library-browse-card-title">{{ album.name }}</p>
                      <p class="library-browse-card-sub">
                        {{ albumArtistsLabel(album) }}
                      </p>
                      <p class="library-browse-card-meta">
                        {{
                          t('library.albumMeta', { tracks: album.files.length })
                        }}
                      </p>
                    </div>
                  </article>
                </li>
              </ul>

              <LibraryDownloadOffers
                v-else-if="
                  viewMode === 'artists' &&
                  selectedArtist &&
                  selectedArtistDetailTab === 'download' &&
                  !selectedAlbum
                "
                :items="filteredArtistDownloadAlbums"
                :loading="artistDownloadLoading"
                :error="artistDownloadError"
                :limit="20"
                @download="queueOnlineDownload"
              />

              <template v-else-if="viewMode === 'genres' && !selectedGenreName">
                <div v-if="showGenreUpdateBar" class="library-genre-update">
                  <div class="min-w-0 flex-1">
                    <p class="library-genre-update-copy">
                      {{ genreUpdateMessage }}
                    </p>
                    <div
                      v-if="genreWarmupRunning && genreProgressPercent > 0"
                      class="library-genre-update-meter"
                    >
                      <div
                        class="library-genre-update-meter-fill"
                        :style="{ width: `${genreProgressPercent}%` }"
                      />
                    </div>
                  </div>
                  <div class="flex shrink-0 items-center gap-2">
                    <button
                      v-if="genreWarmupRunning"
                      type="button"
                      class="btn btn-sm btn-ghost"
                      @click="stopLibraryGenreUpdate"
                    >
                      {{ t('library.cancelGenreUpdate') }}
                    </button>
                    <button
                      type="button"
                      class="btn btn-sm btn-primary"
                      :disabled="genreWarmupRunning"
                      @click="updateLibraryGenres"
                    >
                      <span
                        v-if="genreWarmupRunning"
                        class="loading loading-spinner loading-xs"
                      />
                      {{
                        genreWarmupRunning
                          ? t('library.updatingGenres')
                          : t('library.updateGenres')
                      }}
                    </button>
                  </div>
                </div>
                <ul class="library-browse-grid" :style="virtualGridStyle">
                  <li
                    v-for="genre in renderedGenres"
                    :key="genre.name"
                    class="browse-tile-shell"
                  >
                    <article
                      class="library-browse-card"
                      role="button"
                      tabindex="0"
                      @click="openGenre(genre.name)"
                      @keydown.enter="openGenre(genre.name)"
                      @keydown.space.prevent="openGenre(genre.name)"
                    >
                      <div class="library-browse-card-cover">
                        <GenreCover
                          :name="genre.name"
                          :files="genre.coverFiles"
                        />
                        <button
                          type="button"
                          class="library-browse-card-play"
                          :title="t('library.playGenre')"
                          @click.stop="playGenre(genre)"
                        >
                          <Icon icon="clarity:play-line" class="h-4 w-4" />
                        </button>
                      </div>
                      <div class="library-browse-card-body">
                        <p class="library-browse-card-title">
                          {{ genre.name }}
                        </p>
                        <p
                          v-if="genre.subgenres?.length"
                          class="library-browse-card-sub truncate"
                        >
                          {{ genre.subgenres.slice(0, 3).join(' · ') }}
                        </p>
                        <p class="library-browse-card-meta">
                          {{
                            t('library.genreMeta', {
                              tracks: genre.files.length,
                            })
                          }}
                        </p>
                      </div>
                    </article>
                  </li>
                </ul>
              </template>

              <ul
                v-else-if="
                  viewMode === 'tracks' ||
                  selectedAlbum ||
                  (selectedArtist && selectedArtistAlbums.length === 0) ||
                  selectedGenreName
                "
                class="library-track-list space-y-2"
                :style="virtualListPadStyle"
              >
                <li
                  v-for="file in renderedVisibleFiles"
                  :key="file"
                  class="browse-tile-shell"
                >
                  <div
                    class="library-track-row rounded-2xl border border-primary/20 bg-base-100/90 p-3 flex items-center gap-3"
                  >
                    <!-- Cover thumb -->
                    <div
                      class="relative h-11 w-11 shrink-0 overflow-hidden rounded-xl bg-base-200/80"
                    >
                      <CoverImage
                        :key="file"
                        :src="coverSourcesFor(file).src"
                        :fallbacks="coverSourcesFor(file).fallbacks"
                        :alt="file"
                        img-class="absolute inset-0 h-full w-full object-cover"
                      >
                        <template #fallback>
                          <div
                            class="flex h-full w-full items-center justify-center text-base-content/35"
                          >
                            <Icon
                              icon="clarity:music-note-line"
                              class="h-5 w-5"
                            />
                          </div>
                        </template>
                      </CoverImage>
                    </div>

                    <!-- Filename -->
                    <div class="flex-1 min-w-0">
                      <span class="text-sm font-medium truncate block">{{
                        displayName(file)
                      }}</span>
                      <span class="text-xs text-base-content/40">
                        <span
                          v-if="folderOf(file)"
                          class="mr-2 text-primary/70"
                        >
                          <Icon
                            icon="clarity:folder-line"
                            class="inline h-3 w-3 mr-0.5 align-text-top"
                          />{{ folderOf(file) }}
                        </span>
                        {{ formatExt(file) }}
                      </span>
                    </div>

                    <!-- Actions -->
                    <div class="flex items-center gap-1 shrink-0">
                      <button
                        class="icon-btn text-primary hover:bg-primary/10"
                        @click="playFile(file)"
                        :title="t('library.play')"
                      >
                        <Icon icon="clarity:play-line" class="h-4 w-4" />
                      </button>
                      <template v-if="showTrackFileActions">
                        <a
                          class="icon-btn"
                          :href="API.downloadFileURL(file)"
                          download
                          :title="t('library.downloadToDevice')"
                        >
                          <Icon icon="clarity:download-line" class="h-4 w-4" />
                        </a>
                        <button
                          class="icon-btn icon-btn-danger"
                          :disabled="deleting[file] === true"
                          @click="onDelete(file)"
                          :title="t('library.deleteFile')"
                        >
                          <span
                            v-if="deleting[file] === true"
                            class="loading loading-spinner loading-xs"
                          />
                          <Icon
                            v-else
                            icon="clarity:trash-line"
                            class="h-4 w-4"
                          />
                        </button>
                      </template>
                    </div>
                  </div>
                </li>
              </ul>
              <div
                v-if="hasMoreRenderedItems"
                class="flex justify-center px-4 py-4"
              >
                <span class="loading loading-spinner loading-sm text-primary" />
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import {
  ref,
  computed,
  watch,
  nextTick,
  onMounted,
  onActivated,
  onDeactivated,
  onUnmounted,
} from 'vue'
import { Icon } from '@iconify/vue'
import { useRouter } from 'vue-router'
import Navbar from '/src/components/Navbar.vue'
import CoverImage from '/src/components/CoverImage.vue'
import GenreCover from '/src/components/GenreCover.vue'
import LibraryDownloadOffers from '/src/components/LibraryDownloadOffers.vue'
import LibraryArtistMonitor from '/src/components/LibraryArtistMonitor.vue'
import LibraryArtistMonitorBadge from '/src/components/LibraryArtistMonitorBadge.vue'
import SearchField from '/src/components/SearchField.vue'
import ServerConnectionPrompt from '/src/components/ServerConnectionPrompt.vue'
import API from '/src/model/api'
import { beginAppLoading, endAppLoading } from '/src/model/appLoading'
import { useDownloadManager, scanDeviceLibraryPath } from '/src/model/download'
import {
  albumArtistsLabel,
  displayNameFromFile,
  groupAlbums,
  groupArtists,
  groupGenres,
  itemMap,
  libraryItemsEqual,
  libraryGenreName,
  matchesLibraryAlbumEntry,
  matchesLibraryArtistName,
  matchesLibraryField,
  matchesLibraryGenreName,
  matchesLibraryTrackItem,
  compareCatalogSearch,
  normalizeLibraryItem,
  pathParts,
} from '/src/model/library'
import {
  fetchLibraryItems,
  getInitialLibrarySnapshot,
  onLibraryChanged,
} from '/src/model/librarySession'
import { buildApiBaseUrl, getServerConfig } from '/src/model/serverConnection'
import { useI18n } from '/src/i18n'
import { useAuthSession } from '/src/model/authSession'
import { usePlayer } from '/src/model/player'
import { nextGenrePlaylistStart } from '/src/model/playerQueue.js'
import {
  cancelLibraryGenreLookup,
  ensureLibraryGenreLookup,
  genreWarmupPercent,
  genreWarmupStatus,
  isGenreWarmupRunning,
  isGenreWarmupStalled,
  startLibraryGenreLookup,
} from '/src/model/genreRefresh.js'
import { consumeLibraryNavigation } from '/src/model/libraryNavigation'
import { useLibraryRefresh } from '/src/model/libraryRefresh'
import {
  onlineArtistsLabel,
  useLibraryOnlineSearch,
} from '/src/model/libraryOnlineSearch'
import { useSearchManager } from '/src/model/search'
import { needsServerConnection } from '/src/model/serverConnection'
import { refreshMonitoredArtists } from '/src/model/monitoredArtists'
import {
  preloadCoverSourcesBatch,
  setCoverWarmPaused,
} from '/src/model/imageLoader'
import {
  LIBRARY_GRID_BODY_PX,
  LIBRARY_GRID_GAP_PX,
  LIBRARY_TRACK_ROW_PITCH_PX,
  libraryGridColumns,
  libraryGridRowSize,
  virtualBrowseWindow,
} from '/src/model/libraryBrowseWindow'

defineOptions({ name: 'List' })

const libraryServerKey = buildApiBaseUrl(getServerConfig())
const initialLibrarySnapshot = getInitialLibrarySnapshot(libraryServerKey)

const { t } = useI18n()
const player = usePlayer()
const router = useRouter()
const { canUseAdminPages } = useAuthSession()
const libraryRefresh = useLibraryRefresh()
const dm = useDownloadManager()
const sm = useSearchManager()

const libraryItems = ref(initialLibrarySnapshot.items)
const files = ref(initialLibrarySnapshot.paths)
const loading = ref(!initialLibrarySnapshot.ready)
const error = ref('')
const deleting = ref({})
const viewMode = ref('artists')
const selectedArtistName = ref('')
const selectedAlbumKey = ref('')
const selectedGenreName = ref('')
const selectedArtistDetailTab = ref('albums')
const librarySearchQuery = ref('')
const browseBodyRef = ref(null)
const browseScrollPositions = new Map()
const browseRenderLimits = new Map()
const artistDownloadAlbums = ref([])
const artistDownloadLoading = ref(false)
const artistDownloadError = ref('')
let artistDownloadRequestSeq = 0

const GRID_RENDER_INITIAL = 32
const GRID_RENDER_STEP = 32
const TRACK_RENDER_INITIAL = 60
const TRACK_RENDER_STEP = 60
const renderLimit = ref(GRID_RENDER_INITIAL)
const virtualStart = ref(0)
const virtualEnd = ref(TRACK_RENDER_INITIAL)
const virtualPadTop = ref(0)
const virtualPadBottom = ref(0)
const browseLayoutColumns = ref(2)

function currentBrowseScrollKey() {
  if (selectedAlbumKey.value) {
    return `album:${selectedAlbumKey.value}`
  }
  if (selectedGenreName.value) {
    return `genre:${selectedGenreName.value}`
  }
  if (selectedArtistName.value) {
    return `artist:${selectedArtistName.value}:${selectedArtistDetailTab.value}`
  }
  return `tab:${viewMode.value}`
}

function initialRenderLimitForCurrentView() {
  return viewMode.value === 'tracks' ||
    selectedAlbumKey.value ||
    selectedGenreName.value
    ? TRACK_RENDER_INITIAL
    : GRID_RENDER_INITIAL
}

function renderStepForCurrentView() {
  return viewMode.value === 'tracks' ||
    selectedAlbumKey.value ||
    selectedGenreName.value
    ? TRACK_RENDER_STEP
    : GRID_RENDER_STEP
}

function saveBrowseRenderLimit() {
  browseRenderLimits.set(currentBrowseScrollKey(), renderLimit.value)
}

function restoreBrowseRenderLimit(key) {
  renderLimit.value =
    browseRenderLimits.get(key) ?? initialRenderLimitForCurrentView()
}

function saveBrowseScrollPosition() {
  const el = browseBodyRef.value
  if (!el) return
  browseScrollPositions.set(currentBrowseScrollKey(), el.scrollTop)
  saveBrowseRenderLimit()
}

function restoreBrowseScrollPosition(key) {
  const top = browseScrollPositions.get(key) ?? 0
  restoreBrowseRenderLimit(key)
  const apply = () => {
    const el = browseBodyRef.value
    if (!el) return
    el.scrollTop = top
    updateVirtualWindow(el)
  }
  nextTick(() => {
    apply()
    requestAnimationFrame(apply)
  })
}

function resetBrowseScrollPosition() {
  renderLimit.value = initialRenderLimitForCurrentView()
  virtualStart.value = 0
  virtualPadTop.value = 0
  nextTick(() => {
    const el = browseBodyRef.value
    if (el) el.scrollTop = 0
    updateVirtualWindow(el)
  })
}

const unknownGenreLabel = computed(() => t('player.unknownGenre'))
const unknownGenreCount = computed(() => countUnknownGenres(libraryItems.value))
const genreWarmupRunning = computed(() =>
  isGenreWarmupRunning(genreWarmupStatus.value)
)
const genreProgressPercent = computed(() =>
  genreWarmupPercent(genreWarmupStatus.value)
)
const showGenreUpdateBar = computed(() => {
  if (!canUseAdminPages.value) return false
  if (viewMode.value !== 'genres' || selectedGenreName.value) return false
  const status = genreWarmupStatus.value?.status
  return (
    unknownGenreCount.value > 0 ||
    status === 'running' ||
    status === 'error' ||
    status === 'cancelled'
  )
})
const genreUpdateMessage = computed(() => {
  const st = genreWarmupStatus.value
  if (st.status === 'running') {
    const current = Number(st.current) || 0
    const total = Number(st.total) || 0
    if (isGenreWarmupStalled(st)) {
      return t('library.updatingGenresStalled')
    }
    if (st.phase === 'library') {
      return t('library.updatingGenresLibrary')
    }
    if ((st.phase === 'artists' || st.phase === 'albums') && total > 0) {
      return t('library.updatingGenresProgress', { current, total })
    }
    return t('library.updatingGenres')
  }
  if (st.status === 'error') {
    return st.error || t('library.genreUpdateFailed')
  }
  if (st.status === 'cancelled') {
    return t('library.genreUpdateCancelled')
  }
  if (st.status === 'complete' && Number(st.total_tracks) > 0) {
    return t('library.genreUpdateComplete', {
      tagged: Number(st.tagged_tracks) || 0,
      total: Number(st.total_tracks) || 0,
    })
  }
  if (unknownGenreCount.value > 0) {
    return t('library.unknownGenreHint', { count: unknownGenreCount.value })
  }
  return t('library.genresUpdated')
})
const libraryGroupOptions = computed(() => ({
  unknownArtist: t('common.unknownArtist'),
}))

const artists = computed(() =>
  groupArtists(libraryItems.value, libraryGroupOptions.value)
)

const albums = computed(() =>
  groupAlbums(libraryItems.value, libraryGroupOptions.value)
)

const genres = computed(() =>
  groupGenres(libraryItems.value, unknownGenreLabel.value, {
    ...libraryGroupOptions.value,
    includeUnknown: false,
    // Skip sparse buckets — genres are for browsing many tracks/albums.
    minTracks: 5,
    minAlbums: 2,
  })
)

const artistCoverMap = computed(() => {
  const map = new Map()
  for (const artist of artists.value) {
    map.set(
      artist.name,
      API.coverSourcesForArtist(artist.name, artist.previewFiles)
    )
  }
  return map
})

const selectedArtist = computed(() =>
  artists.value.find((artist) => artist.name === selectedArtistName.value)
)

const selectedArtistAlbums = computed(() => {
  if (!selectedArtist.value) return []
  return albums.value.filter(
    (album) => album.artist === selectedArtist.value.name
  )
})

const selectedArtistDownloadedAlbumKeys = computed(() => {
  const keys = new Set()
  for (const album of selectedArtistAlbums.value) {
    const name = String(album?.name || '')
      .trim()
      .toLocaleLowerCase()
    if (name) keys.add(name)
  }
  return keys
})

const filteredArtistDownloadAlbums = computed(() => {
  const downloaded = selectedArtistDownloadedAlbumKeys.value
  const artistName = String(selectedArtist.value?.name || '')
    .trim()
    .toLocaleLowerCase()
  return artistDownloadAlbums.value.filter((item) => {
    const name = String(item?.name || item?.album_name || '')
      .trim()
      .toLocaleLowerCase()
    if (!name || downloaded.has(name)) return false

    const artists = onlineArtistsLabel(item).toLocaleLowerCase()
    if (!artistName || !artists) return true
    return artists.includes(artistName) || artistName.includes(artists)
  })
})

const visibleAlbums = computed(() =>
  selectedArtist.value ? selectedArtistAlbums.value : albums.value
)

const selectedAlbum = computed(() =>
  visibleAlbums.value.find((album) => album.key === selectedAlbumKey.value)
)

const selectedGenreFiles = computed(() => {
  if (!selectedGenreName.value) return []
  const unknown = unknownGenreLabel.value
  return libraryItems.value
    .filter(
      (item) =>
        libraryGenreName(item, unknown, libraryGroupOptions.value) ===
        selectedGenreName.value
    )
    .map((item) => item.file)
})

const visibleFiles = computed(() => {
  if (selectedAlbum.value) return selectedAlbum.value.files
  if (selectedArtist.value) return selectedArtist.value.files
  if (selectedGenreName.value) return selectedGenreFiles.value
  if (viewMode.value === 'tracks') return files.value
  return files.value
})

const libraryItemByFile = computed(() => itemMap(libraryItems.value))

const librarySearchActive = computed(() =>
  Boolean(librarySearchQuery.value.trim())
)

const filteredArtists = computed(() => {
  const q = librarySearchQuery.value
  if (!librarySearchActive.value) return artists.value
  return artists.value
    .filter((artist) => matchesLibraryArtistName(artist.name, q))
    .slice()
    .sort((left, right) => compareCatalogSearch(left.name, right.name, q))
})

const filteredVisibleAlbums = computed(() => {
  const q = librarySearchQuery.value
  const source = visibleAlbums.value
  if (!librarySearchActive.value) return source
  return source
    .filter((album) => matchesLibraryAlbumEntry(album, q))
    .slice()
    .sort((left, right) => {
      const artistCmp = compareCatalogSearch(
        left.artist || '',
        right.artist || '',
        q
      )
      if (artistCmp) return artistCmp
      return compareCatalogSearch(left.name, right.name, q)
    })
})

const filteredGenres = computed(() => {
  const q = librarySearchQuery.value
  const source = genres.value
  const filtered = librarySearchActive.value
    ? source.filter((genre) => matchesLibraryGenreName(genre.name, q))
    : source
  const unknown = unknownGenreLabel.value
  const tagged = filtered.filter((genre) => genre.name !== unknown)
  return tagged.length > 0 ? tagged : filtered
})

const filteredVisibleFiles = computed(() => {
  const q = librarySearchQuery.value
  if (!librarySearchActive.value) return visibleFiles.value
  return visibleFiles.value.filter((file) => {
    const item = libraryItemByFile.value.get(file)
    if (item) return matchesLibraryTrackItem(item, q)
    return matchesLibraryField(displayNameFromFile(file), q)
  })
})

const currentRenderableItems = computed(() => {
  if (viewMode.value === 'artists' && !selectedArtist.value) {
    return filteredArtists.value
  }

  const inAlbumBrowse =
    (viewMode.value === 'albums' ||
      (viewMode.value === 'artists' &&
        selectedArtist.value &&
        selectedArtistDetailTab.value === 'albums')) &&
    !selectedAlbum.value
  if (inAlbumBrowse) return filteredVisibleAlbums.value

  if (viewMode.value === 'genres' && !selectedGenreName.value) {
    return filteredGenres.value
  }

  if (
    viewMode.value === 'tracks' ||
    selectedAlbum.value ||
    selectedGenreName.value ||
    (selectedArtist.value && selectedArtistAlbums.value.length === 0)
  ) {
    return filteredVisibleFiles.value
  }

  return []
})

const renderedArtists = computed(() =>
  filteredArtists.value.slice(virtualStart.value, virtualEnd.value)
)

const renderedVisibleAlbums = computed(() =>
  filteredVisibleAlbums.value.slice(virtualStart.value, virtualEnd.value)
)

const renderedGenres = computed(() =>
  filteredGenres.value.slice(virtualStart.value, virtualEnd.value)
)

const renderedVisibleFiles = computed(() =>
  filteredVisibleFiles.value.slice(virtualStart.value, virtualEnd.value)
)

const virtualListPadStyle = computed(() => ({
  paddingTop: `${virtualPadTop.value}px`,
  paddingBottom: `${virtualPadBottom.value}px`,
}))

const virtualGridStyle = computed(() => ({
  ...virtualListPadStyle.value,
  gridTemplateColumns: `repeat(${Math.max(1, browseLayoutColumns.value)}, minmax(0, 1fr))`,
}))

const isLibraryTrackList = computed(
  () =>
    viewMode.value === 'tracks' ||
    Boolean(selectedAlbum.value) ||
    Boolean(selectedGenreName.value) ||
    (Boolean(selectedArtist.value) && selectedArtistAlbums.value.length === 0)
)

function browseContainerWidth(el = browseBodyRef.value) {
  if (el?.clientWidth) return el.clientWidth
  if (typeof window === 'undefined') return 375
  // Library page is max-w-4xl; prefer that over full viewport width.
  return Math.min(window.innerWidth, 896)
}

function browseGridColumnCount(width = browseContainerWidth()) {
  return libraryGridColumns(width)
}

function browseItemSize(el, track) {
  if (track) return LIBRARY_TRACK_ROW_PITCH_PX
  const width = browseContainerWidth(el)
  const columns = browseGridColumnCount(width)
  return libraryGridRowSize({
    containerWidth: width,
    columns,
    bodyHeight: LIBRARY_GRID_BODY_PX,
    gap: LIBRARY_GRID_GAP_PX,
  })
}

let lastBrowseItemSize = 0
let lastBrowseColumns = 0
let lastBrowseWidth = 0
let virtualFrame = 0
let scrollIdleTimer = 0

function applyVirtualWindow(win) {
  if (
    virtualStart.value === win.start &&
    virtualEnd.value === Math.max(win.end, win.start) &&
    virtualPadTop.value === win.padTop &&
    virtualPadBottom.value === win.padBottom
  ) {
    return false
  }
  virtualStart.value = win.start
  virtualEnd.value = Math.max(win.end, win.start)
  virtualPadTop.value = win.padTop
  virtualPadBottom.value = win.padBottom
  return true
}

function updateVirtualWindow(el = browseBodyRef.value) {
  const track = isLibraryTrackList.value
  const width = browseContainerWidth(el)
  const columns = track ? 1 : browseGridColumnCount(width)
  const itemSize = browseItemSize(el, track)
  // Only rescale scroll when the layout pitch actually changes (resize /
  // orientation). Never remeasure live tile height — cover loads used to
  // thrash itemSize and bounce the list on Android WebView.
  if (
    el &&
    lastBrowseItemSize > 0 &&
    itemSize > 0 &&
    itemSize !== lastBrowseItemSize &&
    (columns !== lastBrowseColumns || Math.abs(width - lastBrowseWidth) > 1)
  ) {
    el.scrollTop = (el.scrollTop / lastBrowseItemSize) * itemSize
  }
  lastBrowseItemSize = itemSize
  lastBrowseColumns = columns
  lastBrowseWidth = width
  if (!track) browseLayoutColumns.value = columns
  const win = virtualBrowseWindow({
    count: currentRenderableItems.value.length,
    columns,
    itemSize,
    scrollTop: el?.scrollTop || 0,
    viewportHeight: el?.clientHeight || 640,
  })
  applyVirtualWindow(win)
}

function markBrowseScrolling() {
  setCoverWarmPaused(true)
  if (scrollIdleTimer) clearTimeout(scrollIdleTimer)
  scrollIdleTimer = window.setTimeout(() => {
    scrollIdleTimer = 0
    setCoverWarmPaused(false)
    warmVisibleCoversForCurrentView()
  }, 180)
}

function onBrowseScroll(event) {
  const el = event.currentTarget
  markBrowseScrolling()
  if (virtualFrame) return
  virtualFrame = requestAnimationFrame(() => {
    virtualFrame = 0
    updateVirtualWindow(el)
  })
}

watch(
  () => [
    currentRenderableItems.value.length,
    viewMode.value,
    selectedArtistName.value,
    selectedAlbumKey.value,
    selectedGenreName.value,
  ],
  () => {
    nextTick(() => updateVirtualWindow())
  }
)

const hasMoreRenderedItems = computed(
  () => currentRenderableItems.value.length > virtualEnd.value
)

const showLibraryNoSearchResults = computed(() => {
  if (!librarySearchActive.value) return false
  if (viewMode.value === 'artists' && !selectedArtist.value) {
    return filteredArtists.value.length === 0
  }
  if (
    (viewMode.value === 'albums' ||
      (viewMode.value === 'artists' &&
        selectedArtist.value &&
        selectedArtistDetailTab.value === 'albums')) &&
    !selectedAlbum.value
  ) {
    return filteredVisibleAlbums.value.length === 0
  }
  if (viewMode.value === 'genres' && !selectedGenreName.value) {
    return filteredGenres.value.length === 0
  }
  return filteredVisibleFiles.value.length === 0
})

const libraryOnlineViewMode = computed(() => {
  if (selectedAlbum.value) return 'tracks'
  if (selectedGenreName.value) return 'tracks'
  if (viewMode.value === 'artists' && selectedArtist.value) return 'albums'
  return viewMode.value
})

const showTrackFileActions = computed(
  () => viewMode.value !== 'tracks' && !selectedAlbum.value
)

const librarySearchIsUrl = computed(() =>
  sm.isValidURL(librarySearchQuery.value.trim())
)

const libraryOnlineSearchEnabled = computed(
  () =>
    librarySearchActive.value &&
    showLibraryNoSearchResults.value &&
    !needsServerConnection() &&
    !librarySearchIsUrl.value
)

const {
  results: onlineResults,
  loading: onlineLoading,
  error: onlineError,
} = useLibraryOnlineSearch(
  librarySearchQuery,
  libraryOnlineViewMode,
  libraryOnlineSearchEnabled
)

watch(selectedArtist, (artist) => {
  if (selectedArtistName.value && !artist) {
    selectedArtistName.value = ''
  }
})

watch(
  () => selectedArtist.value?.name || '',
  () => {
    selectedArtistDetailTab.value = 'albums'
    artistDownloadAlbums.value = []
    artistDownloadError.value = ''
    artistDownloadLoading.value = false
    artistDownloadRequestSeq += 1
  }
)

watch(selectedAlbum, (album) => {
  if (selectedAlbumKey.value && !album) {
    selectedAlbumKey.value = ''
  }
})

function coverSourcesFor(file) {
  return API.coverSourcesForFile(file)
}

function albumCoverSourcesFor(file) {
  return API.coverSourcesForAlbumFile(file)
}

function artistCoverFor(artist) {
  return artistCoverMap.value.get(artist?.name) || API.coverSourcesForArtist('')
}

function artistCoverProps(artist) {
  const sources = artistCoverFor(artist)
  return {
    src: sources.src,
    fallbacks: sources.fallbacks,
  }
}

let visibleCoverWarmTimer = null

function scheduleVisibleCoverWarm(callback) {
  if (visibleCoverWarmTimer !== null) {
    clearTimeout(visibleCoverWarmTimer)
  }
  visibleCoverWarmTimer = setTimeout(() => {
    visibleCoverWarmTimer = null
    callback()
  }, 180)
}

function warmVisibleArtistCovers(artistList = []) {
  const entries = artistList
    .slice(0, 32)
    .map((artist) => artistCoverFor(artist))
    .filter((entry) => entry.src || entry.fallbacks?.length)
  preloadCoverSourcesBatch(entries, { limit: 32, concurrency: 2 })
}

function warmVisibleAlbumCovers(albumList = []) {
  const entries = albumList
    .slice(0, 32)
    .map((album) => albumCoverSourcesFor(album.coverFile))
    .filter((entry) => entry.src || entry.fallbacks?.length)
  preloadCoverSourcesBatch(entries, { limit: 32, concurrency: 2 })
}

function warmVisibleTrackCovers(trackList = []) {
  const entries = trackList
    .slice(0, 32)
    .map((file) => coverSourcesFor(file))
    .filter((entry) => entry.src || entry.fallbacks?.length)
  preloadCoverSourcesBatch(entries, { limit: 32, concurrency: 2 })
}

function warmVisibleGenreCovers(genreList = []) {
  const entries = []
  for (const genre of genreList.slice(0, 20)) {
    for (const file of genre.coverFiles || []) {
      const entry = API.coverSourcesForGenreFile(file)
      if (entry.src || entry.fallbacks?.length) entries.push(entry)
    }
  }
  preloadCoverSourcesBatch(entries, { limit: 32, concurrency: 2 })
}

function warmVisibleCoversForCurrentView() {
  if (viewMode.value === 'artists' && !selectedArtist.value) {
    warmVisibleArtistCovers(renderedArtists.value)
    return
  }

  const inAlbumBrowse =
    viewMode.value === 'albums' ||
    (viewMode.value === 'artists' &&
      selectedArtist.value &&
      selectedArtistDetailTab.value === 'albums')
  if (inAlbumBrowse && !selectedAlbum.value) {
    warmVisibleAlbumCovers(renderedVisibleAlbums.value)
    return
  }

  if (viewMode.value === 'genres' && !selectedGenreName.value) {
    warmVisibleGenreCovers(renderedGenres.value)
    return
  }

  if (
    viewMode.value === 'tracks' ||
    selectedAlbum.value ||
    selectedGenreName.value
  ) {
    warmVisibleTrackCovers(renderedVisibleFiles.value)
  }
}

function growRenderedItems() {
  updateVirtualWindow()
}

async function loadArtistDownloadAlbums() {
  const artist = selectedArtist.value
  if (!artist?.name || artistDownloadLoading.value) return
  if (artistDownloadAlbums.value.length || artistDownloadError.value) return

  const seq = ++artistDownloadRequestSeq
  artistDownloadLoading.value = true
  artistDownloadError.value = ''
  try {
    const res = await API.search(artist.name)
    if (seq !== artistDownloadRequestSeq) return
    const items = Array.isArray(res.data) ? res.data : []
    artistDownloadAlbums.value = items.filter(
      (item) => item?.media_type === 'album'
    )
  } catch {
    if (seq === artistDownloadRequestSeq) {
      artistDownloadAlbums.value = []
      artistDownloadError.value = 'failed'
    }
  } finally {
    if (seq === artistDownloadRequestSeq) {
      artistDownloadLoading.value = false
    }
  }
}

function showArtistAlbumsTab() {
  selectedArtistDetailTab.value = 'albums'
  resetBrowseScrollPosition()
}

function showArtistDownloadTab() {
  selectedArtistDetailTab.value = 'download'
  resetBrowseScrollPosition()
  void loadArtistDownloadAlbums()
}

watch(
  () =>
    viewMode.value === 'artists' && !selectedArtist.value
      ? filteredArtists.value.map((artist) => artist.name).join('\0')
      : '',
  () => {
    if (viewMode.value !== 'artists' || selectedArtist.value) return
    scheduleVisibleCoverWarm(() =>
      warmVisibleArtistCovers(renderedArtists.value)
    )
  },
  { immediate: true }
)

watch(
  () => {
    const inAlbumBrowse =
      (viewMode.value === 'albums' ||
        (viewMode.value === 'artists' &&
          selectedArtist.value &&
          selectedArtistDetailTab.value === 'albums')) &&
      !selectedAlbum.value
    return inAlbumBrowse
      ? filteredVisibleAlbums.value.map((album) => album.key).join('\0')
      : ''
  },
  () => {
    if (selectedAlbum.value) return
    const inAlbumBrowse =
      viewMode.value === 'albums' ||
      (viewMode.value === 'artists' &&
        selectedArtist.value &&
        selectedArtistDetailTab.value === 'albums')
    if (!inAlbumBrowse) return
    scheduleVisibleCoverWarm(() =>
      warmVisibleAlbumCovers(renderedVisibleAlbums.value)
    )
  },
  { immediate: true }
)

watch(
  () =>
    viewMode.value === 'genres' && !selectedGenreName.value
      ? filteredGenres.value
          .map((genre) => `${genre.name}:${genre.coverFiles.join('\0')}`)
          .join('\u0001')
      : '',
  () => {
    if (viewMode.value !== 'genres' || selectedGenreName.value) return
    scheduleVisibleCoverWarm(() => warmVisibleGenreCovers(renderedGenres.value))
  },
  { immediate: true }
)

watch(
  () =>
    viewMode.value === 'tracks' ||
    selectedAlbum.value ||
    selectedGenreName.value
      ? filteredVisibleFiles.value.join('\0')
      : '',
  () => {
    if (
      viewMode.value !== 'tracks' &&
      !selectedAlbum.value &&
      !selectedGenreName.value
    ) {
      return
    }
    scheduleVisibleCoverWarm(() =>
      warmVisibleTrackCovers(renderedVisibleFiles.value)
    )
  },
  { immediate: true }
)

watch(
  () => currentBrowseScrollKey(),
  (key) => {
    lastBrowseItemSize = 0
    lastBrowseColumns = 0
    lastBrowseWidth = 0
    restoreBrowseRenderLimit(key)
  }
)

watch(
  () => currentRenderableItems.value.length,
  (length) => {
    if (renderLimit.value > length) {
      renderLimit.value = Math.max(length, initialRenderLimitForCurrentView())
    }
  }
)

function applyLibraryData(items) {
  const options = libraryGroupOptions.value
  const normalized = items.map((item) => normalizeLibraryItem(item, options))
  if (libraryItemsEqual(libraryItems.value, normalized)) return
  libraryItems.value = normalized
  files.value = libraryItems.value.map((item) => item.file)
  warmVisibleCoversForCurrentView()
  scheduleGenreRefresh(libraryItems.value)
  applyPendingLibraryNavigation()
}

function applyPendingLibraryNavigation() {
  const intent = consumeLibraryNavigation()
  if (!intent) return
  viewMode.value = intent.browseMode || 'artists'
  selectedArtistName.value = intent.selectedArtistName || ''
  selectedAlbumKey.value = intent.selectedAlbumKey || ''
  selectedGenreName.value = intent.selectedGenreName || ''
}

function countUnknownGenres(items) {
  const label = unknownGenreLabel.value
  return (items || []).filter((item) => {
    const genre = String(item?.genre || '').trim()
    return !genre || genre === label
  }).length
}

function scheduleGenreRefresh(items) {
  void ensureLibraryGenreLookup(countUnknownGenres(items), {
    allowed: canUseAdminPages.value,
  })
}

async function updateLibraryGenres() {
  if (!canUseAdminPages.value) return
  try {
    await startLibraryGenreLookup()
  } catch {
    // Status polling still shows whatever the server reports.
  }
}

async function stopLibraryGenreUpdate() {
  if (!canUseAdminPages.value) return
  try {
    await cancelLibraryGenreLookup()
  } catch {
    // Keep the current status if cancel cannot be reached.
  }
}

function pathsToLibraryItems(paths) {
  const options = libraryGroupOptions.value
  return (paths || []).map((file) => normalizeLibraryItem({ file }, options))
}

function hydrateLibraryFromSession() {
  const snapshot = getInitialLibrarySnapshot(libraryServerKey)
  if (!snapshot.ready) return false
  libraryItems.value = snapshot.items.map((item) =>
    normalizeLibraryItem(item, libraryGroupOptions.value)
  )
  files.value = snapshot.paths
  warmVisibleCoversForCurrentView()
  return true
}

async function refreshFromHeader() {
  // The shared library-refresh store owns the header spinner (including a
  // minimum visible duration); this handler only fetches fresh data and reports
  // failure so the two never fight over the loading flag.
  libraryRefresh.setFailed(false)
  error.value = ''
  try {
    const items = await API.refreshLibraryInBackground(true, { refresh: true })
    if (items.length > 0) {
      applyLibraryData(items)
      return
    }

    const res = await API.listDownloads()
    applyLibraryData(pathsToLibraryItems(res.data || []))
  } catch {
    libraryRefresh.setFailed(true)
    error.value = t('library.failedLoad')
  }
}

async function refresh({ background = false, force = false } = {}) {
  const hadCache = files.value.length > 0 || hydrateLibraryFromSession()
  if (!background) {
    loading.value = !hadCache
    if (!hadCache) beginAppLoading()
  }
  error.value = ''
  try {
    if (background) {
      const items = await API.refreshLibraryInBackground(force)
      if (items.length) applyLibraryData(items)
      return
    }

    let items = await fetchLibraryItems(
      () => API.getLibraryFiles().then((res) => res.data || []),
      { preferPrefetch: true }
    )
    if (items.length === 0) {
      items = await API.waitForLibraryFiles()
    }
    if (items.length > 0) {
      applyLibraryData(items)
      return
    }

    const res = await API.listDownloads()
    applyLibraryData(pathsToLibraryItems(res.data || []))
  } catch {
    if (!hadCache) {
      error.value = t('library.failedLoad')
    }
  } finally {
    loading.value = false
    if (!background && !hadCache) endAppLoading()
  }
}

async function onDelete(file) {
  if (!confirm(t('library.deletePrompt', { file }))) return
  deleting.value = { ...deleting.value, [file]: true }
  try {
    await API.deleteDownload(file)
    scanDeviceLibraryPath(file)
    files.value = files.value.filter((f) => f !== file)
    libraryItems.value = libraryItems.value.filter((item) => item.file !== file)
  } catch {
    error.value = t('library.failedDelete', { file })
  } finally {
    deleting.value = { ...deleting.value, [file]: false }
  }
}

function formatExt(file) {
  const dot = file.lastIndexOf('.')
  return dot > 0 ? file.slice(dot + 1).toUpperCase() : ''
}

function displayName(file) {
  return displayNameFromFile(file)
}

function folderOf(file) {
  const parts = pathParts(file)
  if (parts.length <= 1) return ''
  return parts.slice(0, -1).join('/')
}

function switchLibraryTab(mode) {
  saveBrowseScrollPosition()
  viewMode.value = mode
  selectedArtistName.value = ''
  selectedAlbumKey.value = ''
  selectedGenreName.value = ''
  selectedArtistDetailTab.value = 'albums'
  restoreBrowseScrollPosition(`tab:${mode}`)
}

function showArtists() {
  switchLibraryTab('artists')
}

function showAlbums() {
  switchLibraryTab('albums')
}

function showTracks() {
  switchLibraryTab('tracks')
}

function showGenres() {
  switchLibraryTab('genres')
}

function openArtist(name) {
  saveBrowseScrollPosition()
  selectedArtistName.value = name
  selectedAlbumKey.value = ''
  selectedGenreName.value = ''
  selectedArtistDetailTab.value = 'albums'
  resetBrowseScrollPosition()
}

function closeArtist() {
  const restoreKey = `tab:${viewMode.value}`
  saveBrowseScrollPosition()
  selectedArtistName.value = ''
  selectedAlbumKey.value = ''
  selectedArtistDetailTab.value = 'albums'
  restoreBrowseScrollPosition(restoreKey)
}

function openAlbum(album) {
  saveBrowseScrollPosition()
  selectedAlbumKey.value = album.key
  selectedGenreName.value = ''
  resetBrowseScrollPosition()
}

function closeAlbum() {
  const restoreKey = selectedArtistName.value
    ? `artist:${selectedArtistName.value}`
    : `tab:${viewMode.value}`
  saveBrowseScrollPosition()
  selectedAlbumKey.value = ''
  restoreBrowseScrollPosition(restoreKey)
}

function openGenre(name) {
  saveBrowseScrollPosition()
  selectedGenreName.value = name
  selectedArtistName.value = ''
  selectedAlbumKey.value = ''
  resetBrowseScrollPosition()
}

function closeGenre() {
  const restoreKey = 'tab:genres'
  saveBrowseScrollPosition()
  selectedGenreName.value = ''
  restoreBrowseScrollPosition(restoreKey)
}

function playFile(file) {
  saveBrowseScrollPosition()
  const playlist = visibleFiles.value
  player.setPlaylist(playlist, {
    startIndex: playlist.indexOf(file),
    context: selectedGenreName.value
      ? { type: 'genre', name: selectedGenreName.value }
      : null,
  })
  router.push({ name: 'Player' })
}

function playArtist(artist) {
  saveBrowseScrollPosition()
  player.setPlaylist(artist.files, {
    startIndex: 0,
    context: { type: 'artist', name: artist.name },
  })
  router.push({ name: 'Player' })
}

function playAlbum(album) {
  saveBrowseScrollPosition()
  player.setPlaylist(album.files, {
    startIndex: 0,
    context: { type: 'album', name: album.name, artist: album.artist },
  })
  router.push({ name: 'Player' })
}

function playGenre(genre) {
  saveBrowseScrollPosition()
  const files = genre.files || []
  const startIndex = nextGenrePlaylistStart(files, [
    player.currentTrack.value?.file,
  ])
  player.setPlaylist(files, {
    startIndex,
    context: { type: 'genre', name: genre.name },
  })
  router.push({ name: 'Player' })
}

function clearLibrarySearch() {
  librarySearchQuery.value = ''
}

function submitLibrarySearch() {
  if (librarySearchIsUrl.value) {
    downloadFromLibrarySearchUrl()
  }
}

function downloadFromLibrarySearchUrl() {
  const url = librarySearchQuery.value.trim()
  if (!url || !sm.isValidURL(url)) return
  dm.fromURL(url)
  router.push({ name: 'Download' })
}

function queueOnlineDownload(song, feedback) {
  dm.queue(song)
    .then((result) => {
      if (result?.skipped) {
        feedback?.added?.()
        return
      }
      if (result?.failed) {
        feedback?.failed?.()
        return
      }
      feedback?.queued?.()
    })
    .catch(() => {
      feedback?.failed?.()
    })
}

let stopLibraryListener = null
let browseResizeObserver = null

function onBrowseViewportResize() {
  updateVirtualWindow()
}

onMounted(() => {
  libraryRefresh.register(refreshFromHeader)
  if (libraryItems.value.length) {
    warmVisibleCoversForCurrentView()
  }
  void refreshMonitoredArtists()
  void refresh()
  stopLibraryListener = onLibraryChanged(() => {
    void refresh({ background: true, force: true })
  })
  window.addEventListener('resize', onBrowseViewportResize, { passive: true })
  if (typeof ResizeObserver !== 'undefined') {
    browseResizeObserver = new ResizeObserver(() => onBrowseViewportResize())
    if (browseBodyRef.value) browseResizeObserver.observe(browseBodyRef.value)
    else {
      nextTick(() => {
        if (browseBodyRef.value) {
          browseResizeObserver?.observe(browseBodyRef.value)
        }
      })
    }
  }
  nextTick(() => updateVirtualWindow())
})

onActivated(() => {
  libraryRefresh.register(refreshFromHeader)
  restoreBrowseScrollPosition(currentBrowseScrollKey())
  requestAnimationFrame(() => {
    updateVirtualWindow()
    if (files.value.length > 0) warmVisibleCoversForCurrentView()
  })
})

onDeactivated(() => {
  saveBrowseScrollPosition()
  libraryRefresh.unregister()
})

onUnmounted(() => {
  stopLibraryListener?.()
  window.removeEventListener('resize', onBrowseViewportResize)
  browseResizeObserver?.disconnect()
  browseResizeObserver = null
  if (visibleCoverWarmTimer !== null) {
    clearTimeout(visibleCoverWarmTimer)
    visibleCoverWarmTimer = null
  }
  if (virtualFrame) {
    cancelAnimationFrame(virtualFrame)
    virtualFrame = 0
  }
  if (scrollIdleTimer) {
    clearTimeout(scrollIdleTimer)
    scrollIdleTimer = 0
  }
  setCoverWarmPaused(false)
  libraryRefresh.unregister()
})
</script>

<style scoped>
.library-view {
  @apply flex min-h-0 flex-col overflow-hidden;
  height: var(--app-view-height);
  max-height: var(--app-view-height);
}

@media (min-width: 1024px) {
  .library-view {
    height: var(--app-view-height);
    max-height: var(--app-view-height);
    overflow: hidden;
  }

  .library-page {
    overflow: hidden;
  }
}

.library-page {
  @apply mx-auto flex w-full max-w-4xl flex-1 flex-col gap-2 min-h-0 px-4 py-3 sm:px-6 lg:py-8;
}

.library-chrome {
  @apply shrink-0 space-y-3;
}

.library-search {
  @apply flex w-full items-center;
}

.library-tabs {
  @apply flex w-full min-w-0 gap-1 rounded-full border border-white/10 bg-base-100/75 p-1;
}

.library-tab-btn {
  @apply min-w-0 flex-1 truncate rounded-full px-2 py-2.5 text-center text-xs font-medium transition-colors sm:px-3 sm:text-sm;
  font-size: clamp(0.75rem, 2.6vw, 0.875rem);
}

.library-tab-btn-active {
  @apply bg-primary text-primary-content shadow-glow-sm;
}

.library-tab-btn-inactive {
  @apply text-base-content/60 hover:text-base-content;
}

.artist-detail-tabs {
  @apply flex w-full min-w-0 gap-1 rounded-full border border-white/10 bg-base-100/75 p-1 sm:max-w-xs;
}

.artist-detail-tab-btn {
  @apply min-w-0 flex-1 truncate rounded-full px-3 py-2 text-center text-xs font-medium transition-colors sm:text-sm;
}

.library-drill-header {
  @apply flex flex-col items-stretch gap-3;
}

.library-drill-toolbar {
  @apply flex w-full flex-wrap items-center justify-between gap-2;
}

.library-drill-back {
  @apply btn btn-sm inline-flex h-10 min-w-0 shrink items-center gap-1.5 rounded-full border-white/10 bg-base-100/85 px-3 hover:bg-base-100 sm:px-4;
}

.library-drill-main {
  @apply min-w-0 w-full;
}

.library-drill-main-with-play {
  @apply flex items-center justify-between gap-3;
}

.library-drill-title {
  @apply text-base font-semibold leading-snug sm:text-lg;
}

.library-drill-meta {
  @apply mt-0.5 text-xs text-base-content/50;
}

.library-drill-play {
  @apply btn btn-primary btn-sm inline-flex h-10 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-3 sm:px-4;
}

.library-drill-actions {
  @apply flex shrink-0 flex-wrap items-start justify-end gap-2;
}

.library-drill-header :deep(.library-artist-monitor .btn) {
  @apply h-10 whitespace-nowrap px-3 sm:px-4;
}

.library-browse-slot {
  @apply flex min-h-0 flex-1 flex-col;
}

.library-browse {
  @apply flex min-h-0 flex-1 flex-col;
}

.library-browse-body {
  @apply min-h-0 flex-1 overflow-x-hidden overflow-y-auto;
  -webkit-overflow-scrolling: touch;
  overscroll-behavior-y: contain;
  scrollbar-width: none;
  -ms-overflow-style: none;
}

.library-browse-body::-webkit-scrollbar {
  display: none;
  width: 0;
  height: 0;
}

.library-browse-grid {
  display: grid;
  /* Column count comes from virtualGridStyle so it always matches
     libraryGridColumns(containerWidth) used by the virtual window. */
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.75rem;
}

.library-genre-update {
  @apply mb-3 flex items-start justify-between gap-3 rounded-2xl border border-primary/20 bg-base-100/90 px-3 py-2.5;
}

.library-genre-update-copy {
  @apply min-w-0 text-xs leading-5 text-base-content/70;
}

.library-genre-update-meter {
  @apply mt-2 h-1 overflow-hidden rounded-full bg-base-content/10;
}

.library-genre-update-meter-fill {
  @apply h-full rounded-full bg-primary transition-[width] duration-300;
}

.browse-tile-shell {
  min-height: 0;
}

.library-track-list .browse-tile-shell {
  min-height: 0;
}

.library-browse-card {
  @apply flex h-full w-full cursor-pointer flex-col overflow-hidden rounded-2xl border border-white/10 bg-white/5 text-left transition-colors hover:border-primary/25 hover:bg-white/[0.07] active:bg-white/10;
}

.library-track-row {
  /* Fixed height keeps virtual pitch stable (see LIBRARY_TRACK_ROW_PITCH_PX). */
  @apply box-border h-[4.25rem] backdrop-blur-md;
}

.library-browse-card-cover {
  @apply relative aspect-square w-full shrink-0 overflow-hidden bg-primary/10;
}

.library-browse-card-play {
  @apply absolute bottom-2 right-2 z-10 flex h-11 w-11 items-center justify-center rounded-full bg-primary text-primary-content shadow-glow-sm transition-transform active:scale-95;
}

.library-browse-card-body {
  @apply box-border flex min-h-[5.75rem] shrink-0 flex-col justify-center overflow-hidden p-2.5;
}

.library-browse-card-title {
  @apply truncate text-sm font-semibold leading-snug;
}

.library-browse-card-sub {
  @apply mt-0.5 line-clamp-2 min-h-8 text-[11px] leading-4 text-base-content/50;
}

.library-browse-card-meta {
  @apply mt-0.5 text-[11px] text-base-content/40;
}

.library-track-list {
  @apply min-w-0;
}
</style>
