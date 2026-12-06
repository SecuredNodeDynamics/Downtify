<template>
  <div
    ref="settingsPanelRef"
    class="settings-panel surface-strong rounded-2xl sm:rounded-3xl"
  >
    <!-- Tabs: web keeps the row; the APK uses the app-bar hamburger only. -->
    <div v-if="!isNativeSettingsMenu" class="settings-tabs-wrap px-4 sm:px-6">
      <div class="settings-tab-measure-host" aria-hidden="true">
        <div ref="tabMeasureRef" class="settings-tab-measure">
          <span
            v-for="tab in settingsTabs"
            :key="`measure-${tab.id}`"
            class="settings-tab-btn"
          >
            {{ t(tab.labelKey) }}
          </span>
        </div>
      </div>
      <div
        ref="tabShellRef"
        class="settings-tab-shell tab-glow-shell"
        role="tablist"
        :aria-label="t('settings.title')"
      >
        <template v-if="showSettingsTabMenu">
          <span class="settings-tab-current">
            {{ t(activeSettingsTabLabel) }}
          </span>
          <div
            v-if="!useMobileAppBarMenu"
            ref="tabMenuRef"
            class="relative ml-auto shrink-0"
          >
            <button
              type="button"
              class="settings-tab-btn settings-tab-more"
              :aria-label="t('common.more')"
              :aria-expanded="tabMenuOpen"
              aria-haspopup="menu"
              @click.stop="tabMenuOpen = !tabMenuOpen"
            >
              <Icon icon="clarity:menu-line" class="h-5 w-5" />
            </button>
            <div
              v-if="tabMenuOpen"
              class="absolute right-0 z-40 mt-2 min-w-[12rem] rounded-2xl border border-white/10 bg-base-100 p-1.5 shadow-xl"
              role="menu"
            >
              <button
                v-for="tab in settingsTabs"
                :key="`menu-${tab.id}`"
                type="button"
                role="menuitem"
                class="flex w-full items-center rounded-xl px-3 py-2 text-left text-sm text-base-content/70 hover:bg-white/5 hover:text-base-content"
                :class="{
                  'bg-primary/15 font-semibold text-primary':
                    activeTab === tab.id,
                }"
                @click="setActiveTab(tab.id)"
              >
                {{ t(tab.labelKey) }}
              </button>
            </div>
          </div>
        </template>
        <template v-else>
          <button
            v-for="tab in settingsTabs"
            :key="tab.id"
            type="button"
            role="tab"
            class="settings-tab-btn"
            :class="{ 'settings-tab-btn-active': activeTab === tab.id }"
            :aria-selected="activeTab === tab.id"
            @click="setActiveTab(tab.id)"
          >
            {{ t(tab.labelKey) }}
          </button>
        </template>
      </div>
    </div>

    <div
      v-if="useMobileAppBarMenu && tabMenuOpen"
      class="settings-mobile-menu-backdrop"
      @click="tabMenuOpen = false"
    >
      <div class="settings-mobile-menu surface" role="menu" @click.stop>
        <button
          v-for="tab in settingsTabs"
          :key="`appbar-menu-${tab.id}`"
          type="button"
          role="menuitem"
          class="settings-mobile-menu-item"
          :class="{
            'settings-mobile-menu-item-active': activeTab === tab.id,
          }"
          @pointerup.stop.prevent="setActiveTab(tab.id)"
          @click.stop.prevent="setActiveTab(tab.id)"
        >
          {{ t(tab.labelKey) }}
        </button>
      </div>
    </div>

    <div
      v-if="mountedSettingsTabs.accounts"
      v-show="activeTab === 'accounts'"
      class="settings-tab-body space-y-6"
    >
      <div v-if="authUser">
        <label
          class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
        >
          {{ t('auth.signedInAs') }}
        </label>
        <p class="text-sm font-semibold">
          {{ authUser.display_name || authUser.username }}
        </p>
        <p class="text-[11px] text-base-content/40">{{ authUser.username }}</p>
      </div>

      <div>
        <label
          class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
        >
          {{ t('auth.displayName') }}
        </label>
        <input
          v-model.trim="accountDisplayName"
          class="input input-bordered w-full rounded-xl"
        />
        <label
          class="mt-3 block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
        >
          {{ t('auth.newPassword') }}
        </label>
        <SecretField
          v-model="accountPassword"
          autocomplete="new-password"
          :label="t('auth.newPassword')"
          :aria-label="t('auth.newPassword')"
        />
        <label
          class="mt-3 block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
        >
          {{ t('auth.pin') }}
        </label>
        <SecretField
          v-model="accountPin"
          autocomplete="new-password"
          inputmode="numeric"
          :maxlength="8"
          :label="t('auth.pin')"
          :aria-label="t('auth.pin')"
        />
        <p class="text-[11px] text-base-content/40 mt-1.5">
          {{ t('auth.credentialsHint') }}
        </p>
        <p v-if="accountSaveError" class="mt-2 text-sm text-error">
          {{ accountSaveError }}
        </p>
        <p v-else-if="accountSaveMessage" class="mt-2 text-sm text-success">
          {{ accountSaveMessage }}
        </p>
        <button
          type="button"
          class="btn btn-primary mt-3"
          :disabled="accountSaving"
          @click="saveOwnAccount"
        >
          {{ t('common.save') }}
        </button>
      </div>

      <div v-if="isAdmin">
        <label
          class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
        >
          {{ t('auth.familyAccounts') }}
        </label>
        <div class="space-y-3">
          <div
            v-for="profile in authProfiles"
            :key="profile.id"
            class="space-y-3 rounded-xl border border-white/10 px-3 py-3"
          >
            <div class="flex items-center justify-between gap-3">
              <div class="min-w-0">
                <p class="truncate text-sm font-semibold">
                  {{ profile.display_name || profile.username }}
                </p>
                <p class="truncate text-[11px] text-base-content/40">
                  {{ profile.username }}
                  <span v-if="profile.is_admin"> · {{ t('auth.admin') }}</span>
                  <span v-else-if="profile.has_pin && profile.has_password">
                    · {{ t('auth.password') }} · {{ t('auth.pin') }}
                  </span>
                  <span v-else-if="profile.has_pin">
                    · {{ t('auth.pin') }}
                  </span>
                  <span v-else-if="profile.has_password">
                    · {{ t('auth.password') }}
                  </span>
                </p>
              </div>
              <button
                v-if="authUser && profile.id !== authUser.id"
                type="button"
                class="btn btn-ghost btn-sm text-error"
                @click="removeAccount(profile)"
              >
                {{ t('common.delete') }}
              </button>
            </div>
            <div
              v-if="authUser && profile.id !== authUser.id && !profile.is_admin"
              class="space-y-2"
            >
              <p class="text-[11px] text-base-content/45">
                {{ t('auth.resetLoginHint') }}
              </p>
              <SecretField
                v-model="familyDraft(profile.id).password"
                autocomplete="new-password"
                :placeholder="t('auth.newPassword')"
                :label="t('auth.newPassword')"
                :aria-label="t('auth.newPassword')"
              />
              <SecretField
                v-model="familyDraft(profile.id).pin"
                autocomplete="new-password"
                inputmode="numeric"
                :maxlength="8"
                :placeholder="t('auth.pin')"
                :label="t('auth.pin')"
                :aria-label="t('auth.pin')"
              />
              <p v-if="familySaveError[profile.id]" class="text-sm text-error">
                {{ familySaveError[profile.id] }}
              </p>
              <p
                v-else-if="familySaveMessage[profile.id]"
                class="text-sm text-success"
              >
                {{ familySaveMessage[profile.id] }}
              </p>
              <button
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="Boolean(familySaving[profile.id])"
                @click="resetFamilyLogin(profile)"
              >
                {{ t('auth.resetLogin') }}
              </button>
            </div>
          </div>
        </div>

        <div class="mt-4 space-y-2 rounded-xl border border-white/10 p-3">
          <p class="text-sm font-semibold">{{ t('auth.addAccount') }}</p>
          <input
            v-model.trim="newUsername"
            class="input input-bordered w-full rounded-xl"
            :placeholder="t('auth.username')"
          />
          <input
            v-model.trim="newDisplayName"
            class="input input-bordered w-full rounded-xl"
            :placeholder="t('auth.displayName')"
          />
          <SecretField
            v-model="newPassword"
            autocomplete="new-password"
            :placeholder="t('auth.password')"
            :label="t('auth.password')"
            :aria-label="t('auth.password')"
          />
          <SecretField
            v-model="newPin"
            autocomplete="new-password"
            inputmode="numeric"
            :maxlength="8"
            :placeholder="t('auth.pin')"
            :label="t('auth.pin')"
            :aria-label="t('auth.pin')"
          />
          <p v-if="newAccountError" class="text-sm text-error">
            {{ newAccountError }}
          </p>
          <button
            type="button"
            class="btn btn-primary w-full"
            :disabled="newAccountSaving"
            @click="addFamilyAccount"
          >
            {{ t('auth.addAccount') }}
          </button>
        </div>
      </div>
    </div>

    <div
      v-if="mountedSettingsTabs.general"
      v-show="activeTab === 'general'"
      class="settings-tab-body space-y-6"
    >
      <!-- App mode: on-device (serverless) vs remote server -->
      <div v-if="embeddedAvailable">
        <label
          class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
        >
          {{ t('settings.modeSection') }}
        </label>
        <div class="grid grid-cols-2 gap-2">
          <button
            type="button"
            class="rounded-xl border px-3 py-2 text-sm transition-colors text-left"
            :class="[
              isDeviceMode
                ? 'border-primary/50 bg-primary/10 text-primary'
                : 'border-white/10 hover:border-white/20 hover:bg-white/5',
            ]"
            @click="selectConnectionMode('device')"
          >
            {{ t('settings.connectionModeDevice') }}
          </button>
          <button
            type="button"
            class="rounded-xl border px-3 py-2 text-sm transition-colors text-left"
            :class="[
              !isDeviceMode
                ? 'border-primary/50 bg-primary/10 text-primary'
                : 'border-white/10 hover:border-white/20 hover:bg-white/5',
            ]"
            @click="selectConnectionMode('server')"
          >
            {{ t('settings.connectionModeServer') }}
          </button>
        </div>
        <p class="text-[11px] text-base-content/40 mt-1.5">
          {{
            isDeviceMode
              ? t('settings.connectionModeDeviceHint')
              : canUseAdminPages
              ? t('settings.connectionModeServerHint')
              : t('settings.connectionModeServerFamilyHint')
          }}
        </p>
        <p
          v-if="!isDeviceMode && canUseAdminPages"
          class="text-[11px] text-base-content/40 mt-1"
        >
          {{ t('settings.connectionModeServerConfigHint') }}
        </p>
      </div>

      <div
        v-if="!canUseAdminPages && embeddedAvailable && !isDeviceMode"
        class="space-y-2"
      >
        <div class="surface rounded-xl px-3 py-2.5 text-sm font-medium">
          {{
            usesCustomServer
              ? t('settings.serverUrlFamilyConnected')
              : t('settings.serverUrlUnset')
          }}
        </div>
      </div>

      <template v-if="canUseAdminPages">
        <!-- Language -->
        <div>
          <label
            class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
          >
            {{ t('settings.language') }}
          </label>
          <select
            class="select w-full rounded-xl bg-base-100/85 border border-white/10 focus:border-primary/60"
            :value="locale"
            @change="setLocale($event.target.value)"
          >
            <option v-for="l in locales" :key="l.code" :value="l.code">
              {{ l.name }}
            </option>
          </select>
          <p class="text-[11px] text-base-content/40 mt-1.5">
            {{ t('settings.languageHint') }}
          </p>
        </div>

        <div>
          <label
            class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
          >
            {{ t('settings.monitorArtistInitialSearch') }}
          </label>
          <label
            class="flex cursor-pointer items-center justify-between gap-4 rounded-xl border border-white/10 bg-base-100/70 px-3 py-3"
          >
            <span class="text-sm text-base-content/80">
              {{ t('settings.monitorArtistInitialSearchHint') }}
            </span>
            <input
              v-model="sm.settings.value.monitor_artist_initial_search"
              type="checkbox"
              class="toggle toggle-primary shrink-0"
            />
          </label>
        </div>

        <!-- Download destination (irrelevant in on-device mode: files are
           always saved locally by the embedded backend). -->
        <div v-if="!isDeviceMode">
          <label
            class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
          >
            {{ t('settings.downloadDestination') }}
          </label>
          <div class="grid grid-cols-2 gap-2">
            <button
              type="button"
              class="rounded-xl border px-3 py-2 text-sm transition-colors text-left"
              :class="[
                destination === 'server'
                  ? 'border-primary/50 bg-primary/10 text-primary'
                  : 'border-white/10 hover:border-white/20 hover:bg-white/5',
              ]"
              @click="setDestination('server')"
            >
              {{ t('settings.downloadDestinationServer') }}
            </button>
            <button
              type="button"
              class="rounded-xl border px-3 py-2 text-sm transition-colors text-left"
              :class="[
                destination === 'local'
                  ? 'border-primary/50 bg-primary/10 text-primary'
                  : 'border-white/10 hover:border-white/20 hover:bg-white/5',
              ]"
              @click="selectLocalDestination"
            >
              {{ t('settings.downloadDestinationLocal') }}
            </button>
          </div>
          <p class="text-[11px] text-base-content/40 mt-1.5">
            {{
              destination === 'local'
                ? localDestinationHint
                : t('settings.downloadDestinationServerHint')
            }}
          </p>
          <div v-if="destination === 'server'" class="mt-3">
            <label class="block text-xs text-base-content/50 mb-1.5">
              {{ t('settings.serverMediaLocation') }}
            </label>
            <input
              v-model="sm.settings.value.server_media_location"
              type="text"
              class="input-modern h-10 w-full text-sm"
              :placeholder="t('settings.serverMediaLocationPlaceholder')"
            />
            <p class="text-[11px] text-base-content/40 mt-1.5">
              {{ t('settings.serverMediaLocationHint') }}
            </p>
          </div>
          <p
            v-if="localFolderBlockReason"
            class="text-[11px] text-base-content/40 mt-1.5"
          >
            {{ localFolderBlockMessage }}
          </p>
          <div
            v-if="isLocal"
            class="mt-3 rounded-xl border border-white/10 bg-base-100/85 px-3 py-3 space-y-2"
          >
            <div class="flex items-start gap-3">
              <Icon
                icon="clarity:folder-open-line"
                class="mt-0.5 h-5 w-5 shrink-0 text-primary"
              />
              <div class="min-w-0 flex-1">
                <p class="text-sm font-medium">
                  {{ t('settings.localFolderLabel') }}
                </p>
                <p class="truncate text-sm text-base-content/80">
                  {{ localFolderName || t('settings.localFolderNone') }}
                </p>
                <p class="mt-1 text-[11px] text-base-content/40">
                  {{ localFolderDetailHint }}
                </p>
              </div>
            </div>
            <div
              v-if="!usesBrowserDownloads"
              class="flex flex-wrap items-center gap-2"
            >
              <button
                type="button"
                class="btn btn-sm h-9 rounded-full border-white/10 bg-base-100/85 hover:bg-base-100"
                @click="changeLocalFolder"
              >
                {{ t('settings.changeLocalFolder') }}
              </button>
            </div>
            <p
              v-if="!localFolderReady && !usesNativeDownloads"
              class="text-[11px] text-warning"
            >
              {{ t('settings.localFolderPermissionNeeded') }}
            </p>
          </div>
          <p v-if="folderPickerError" class="text-[11px] text-error mt-2">
            {{ folderPickerError }}
          </p>
        </div>

        <!-- Download location (on-device mode): the embedded backend reads &
           writes this folder so the Library and Player tabs see the media. -->
        <div v-if="isDeviceMode">
          <label
            class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
          >
            {{ t('settings.downloadLocation') }}
          </label>
          <div
            class="rounded-xl border border-white/10 bg-base-100/85 px-3 py-3 space-y-2"
          >
            <div class="flex items-start gap-3">
              <Icon
                icon="clarity:music-note-line"
                class="mt-0.5 h-5 w-5 shrink-0 text-primary"
              />
              <div class="min-w-0 flex-1">
                <p class="text-sm font-medium">
                  {{ deviceLocationLabel }}
                </p>
                <p class="truncate text-[11px] text-base-content/50">
                  {{
                    deviceLocationPath || t('settings.deviceLocationDefault')
                  }}
                </p>
              </div>
            </div>
            <div class="flex flex-wrap items-center gap-2">
              <button
                type="button"
                class="btn btn-sm h-9 rounded-full border-white/10 bg-base-100/85 hover:bg-base-100"
                @click="chooseDeviceFolder"
              >
                {{ t('settings.chooseFolder') }}
              </button>
              <button
                v-if="sm.settings.value.server_media_location"
                type="button"
                class="btn btn-sm h-9 rounded-full border-white/10 bg-base-100/85 hover:bg-base-100"
                @click="resetDeviceFolder"
              >
                {{ t('settings.useMusicLibrary') }}
              </button>
            </div>
            <p v-if="!deviceStorageGranted" class="text-[11px] text-warning">
              {{ t('settings.deviceStoragePermission') }}
            </p>
          </div>
          <p class="text-[11px] text-base-content/40 mt-1.5">
            {{ t('settings.downloadLocationHint') }}
          </p>
          <p v-if="deviceDownloadError" class="text-[11px] text-error mt-2">
            {{ deviceDownloadError }}
          </p>
        </div>

        <!-- Audio source -->
        <div>
          <label
            class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
          >
            {{ t('settings.audioSource') }}
          </label>
          <div class="grid grid-cols-2 gap-2">
            <button
              v-for="provider in sm.settingsOptions.audio_providers"
              :key="provider"
              type="button"
              class="rounded-xl border px-3 py-2 text-sm transition-colors text-left"
              :class="[
                sm.settings.value.audio_providers[0] === provider
                  ? 'border-primary/50 bg-primary/10 text-primary'
                  : 'border-white/10 hover:border-white/20 hover:bg-white/5',
              ]"
              @click="sm.settings.value.audio_providers = [provider]"
            >
              {{ providerLabel(provider) }}
            </button>
          </div>
        </div>

        <!-- YouTube cookies -->
        <div>
          <div class="flex items-start justify-between gap-3 mb-2">
            <div class="min-w-0">
              <label
                class="block text-xs font-semibold uppercase tracking-wider text-base-content/50"
              >
                {{ t('settings.cookies') }}
              </label>
              <p class="mt-1 text-[11px] text-base-content/50 text-pretty">
                {{ t('settings.cookiesHint') }}
              </p>
            </div>
            <span
              v-if="cookiesStatus.configured"
              class="shrink-0 badge badge-sm"
              :class="cookiesHeaderBadge.badgeClass"
            >
              {{ cookiesHeaderBadge.label }}
            </span>
          </div>

          <div
            v-if="
              cookiesCanWrite &&
              (!cookiesStatus.configured ||
                cookiesStatus.health?.state === 'signed_out' ||
                cookiesStatus.health?.state === 'no_account')
            "
            class="mb-2 rounded-xl border border-primary/25 bg-primary/5 px-3 py-2.5"
          >
            <p
              class="text-[11px] font-semibold uppercase tracking-wider text-primary/80"
            >
              {{ t('settings.cookiesSignInTitle') }}
            </p>
            <p class="mt-1 text-[11px] text-base-content/55 text-pretty">
              {{ t('settings.cookiesSignInHint') }}
            </p>
            <button
              v-if="cookiesYoutubeSignInAvailable"
              type="button"
              class="btn btn-primary btn-sm mt-2"
              :disabled="cookiesBusy || cookiesImporting || cookiesSigningIn"
              @click="onCookiesYouTubeSignIn"
            >
              <span
                v-if="cookiesSigningIn"
                class="loading loading-spinner loading-xs"
              />
              {{
                cookiesSigningIn
                  ? t('settings.cookiesSignInWaiting')
                  : t('settings.cookiesSignInButton')
              }}
            </button>
            <template v-else>
              <p class="mt-1.5 text-[11px] text-base-content/55 text-pretty">
                {{ t('settings.cookiesSignInRemoteHint') }}
              </p>
              <pre
                class="mt-2 overflow-x-auto rounded-lg border border-white/10 bg-base-100/80 p-2 font-mono text-[10px] leading-relaxed text-base-content/70 whitespace-pre-wrap"
              >{{ t('settings.cookiesSignInCommand') }}</pre>
              <button
                type="button"
                class="btn btn-ghost btn-xs mt-1"
                @click="onCookiesSignInCopy"
              >
                {{ t('settings.cookiesSignInCopy') }}
              </button>
            </template>
          </div>

          <div
            v-if="cookiesStatus.locked"
            class="mb-2 rounded-xl border border-white/10 bg-base-100/85 px-3 py-2.5 text-sm"
          >
            <p>{{ t('settings.cookiesLocked') }}</p>
            <p
              v-if="cookiesStatus.path"
              class="mt-1 truncate font-mono text-[11px] text-base-content/50"
            >
              {{ cookiesStatus.path }}
            </p>
            <p
              v-if="!cookiesStatus.configured"
              class="mt-1 text-[11px] text-error"
            >
              {{ t('settings.cookiesEnvMissing') }}
            </p>
            <p
              v-else-if="!cookiesCanWrite"
              class="mt-1 text-[11px] text-warning text-pretty"
            >
              {{ t('settings.cookiesReadOnlyHint') }}
            </p>
          </div>

          <div v-if="cookiesCanWrite" class="space-y-2">
            <p
              v-if="cookiesBrowserImportAvailable"
              class="text-[11px] text-base-content/45 text-pretty"
            >
              {{ t('settings.cookiesImportHint') }}
            </p>
            <p
              v-else
              class="text-[11px] text-base-content/40 text-pretty"
            >
              {{ t('settings.cookiesImportUnavailable') }}
            </p>
            <div class="flex flex-wrap items-center gap-2">
              <button
                v-for="browser in cookiesImportBrowsers"
                :key="browser"
                type="button"
                class="btn btn-sm h-9 rounded-full border-primary/30 bg-primary/10 text-primary hover:bg-primary/20"
                :disabled="cookiesBusy || cookiesImporting"
                @click="onCookiesImport(browser)"
              >
                <span
                  v-if="cookiesImporting"
                  class="loading loading-spinner loading-xs"
                />
                <span v-else>
                  {{
                    t('settings.cookiesImportFrom', {
                      browser: cookiesBrowserLabel(browser),
                    })
                  }}
                </span>
              </button>
              <input
                ref="cookiesPicker"
                type="file"
                accept=".txt,text/plain"
                class="hidden"
                @change="onCookiesPick"
              />
              <button
                type="button"
                class="btn btn-sm h-9 rounded-full border-white/10 bg-base-100/85 hover:bg-base-100"
                :disabled="cookiesBusy || cookiesImporting"
                @click="cookiesPicker?.click()"
              >
                {{
                  cookiesStatus.configured
                    ? t('settings.cookiesReplace')
                    : t('settings.cookiesUpload')
                }}
              </button>
              <button
                v-if="cookiesStatus.configured && !cookiesStatus.locked"
                type="button"
                class="btn btn-sm h-9 rounded-full border-error/30 text-error hover:bg-error/10"
                :disabled="cookiesBusy || cookiesImporting"
                @click="onCookiesRemove"
              >
                {{ t('common.delete') }}
              </button>
              <span
                v-if="cookiesStatus.configured && cookiesStatus.updated_at"
                class="text-[11px] text-base-content/50"
              >
                {{
                  t('settings.cookiesUpdated', {
                    when: cookiesRelativeTime(cookiesStatus.updated_at),
                  })
                }}
              </span>
            </div>
          </div>

          <div
            v-if="cookiesStatus.configured"
            class="mt-2 flex flex-wrap items-center gap-2 text-sm"
          >
            <span
              class="badge badge-sm"
              :class="cookiesHealth.badgeClass"
            >
              {{ cookiesHealth.label }}
            </span>
            <span
              v-if="cookiesHealth.detail"
              class="text-[11px] text-base-content/50"
            >
              {{ cookiesHealth.detail }}
            </span>
            <button
              type="button"
              class="btn btn-ghost btn-xs"
              :disabled="cookiesChecking"
              @click="cookies.check()"
            >
              {{ t('settings.cookiesCheck') }}
            </button>
          </div>
          <p
            v-if="
              cookiesStatus.configured &&
              cookiesStatus.health?.state === 'signed_out'
            "
            class="mt-2 text-[11px] text-error text-pretty"
          >
            {{ t('settings.cookiesSignedOutHint') }}
          </p>
          <p
            v-if="cookiesStatus.configured"
            class="mt-1 text-[11px] text-base-content/40 text-pretty"
          >
            {{ t('settings.cookiesKeepAliveHint') }}
          </p>
          <p v-if="cookiesError" class="mt-2 text-[11px] text-error">
            {{ cookiesError }}
          </p>
          <p
            v-for="warning in cookiesWarnings"
            :key="warning"
            class="mt-1 text-[11px] text-warning text-pretty"
          >
            {{ warning }}
          </p>
        </div>

        <!-- Lyrics source -->
        <div>
          <label
            class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
          >
            {{ t('settings.lyricsSource') }}
          </label>
          <label
            class="flex items-start gap-3 rounded-xl border border-white/10 bg-base-100/85 px-3 py-2.5 cursor-pointer hover:border-white/20 mb-2"
          >
            <input
              type="checkbox"
              class="checkbox checkbox-sm checkbox-primary mt-0.5"
              v-model="sm.settings.value.download_lyrics"
            />
            <span class="flex-1 text-sm">
              <span class="block">{{ t('settings.downloadLyrics') }}</span>
              <span class="block text-[11px] text-base-content/50">
                {{ t('settings.downloadLyricsHint') }}
              </span>
            </span>
          </label>
          <div class="flex items-baseline justify-between mb-1.5">
            <span class="text-xs text-base-content/50">
              {{ t('settings.lyricsProvider') }}
            </span>
            <span class="text-[10px] text-base-content/40">
              {{ t('settings.lyricsHint') }}
            </span>
          </div>
          <select
            class="select w-full rounded-xl bg-base-100/85 border border-white/10 focus:border-primary/60 disabled:opacity-40"
            v-model="sm.settings.value.lyrics_providers[0]"
            :disabled="!sm.settings.value.download_lyrics"
          >
            <option
              v-for="provider in sm.settingsOptions.lyrics_providers"
              :key="provider"
              :value="provider"
            >
              {{ provider }}
            </option>
          </select>
        </div>

        <!-- Format & bitrate -->
        <div class="grid grid-cols-2 gap-3">
          <div>
            <label
              class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
            >
              {{ t('settings.format') }}
            </label>
            <select
              class="select w-full rounded-xl bg-base-100/85 border border-white/10 focus:border-primary/60"
              v-model="sm.settings.value.format"
            >
              <option v-for="fmt in formatOptions" :key="fmt" :value="fmt">
                {{ fmt.toUpperCase() }}
              </option>
            </select>
            <p
              v-if="isDeviceMode && !ffmpegAvailable"
              class="text-[11px] text-base-content/40 mt-1.5"
            >
              {{ t('settings.deviceFormatNoFfmpeg') }}
            </p>
          </div>
          <div>
            <div class="flex items-baseline justify-between mb-2">
              <label
                class="block text-xs font-semibold uppercase tracking-wider text-base-content/50"
              >
                {{ t('settings.quality') }}
              </label>
              <span
                v-if="sm.settings.value.format === 'flac'"
                class="text-[10px] text-base-content/40"
              >
                {{ t('settings.qualityIgnored') }}
              </span>
            </div>
            <select
              class="select w-full rounded-xl bg-base-100/85 border border-white/10 focus:border-primary/60"
              v-model="sm.settings.value.bitrate"
              :disabled="sm.settings.value.format === 'flac'"
            >
              <option
                v-for="bitrate in sm.settingsOptions.bitrate"
                :key="bitrate"
                :value="bitrate"
              >
                {{ bitrate }} kbps
              </option>
            </select>
          </div>
        </div>

        <!-- Metadata -->
        <div>
          <label
            class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
          >
            {{ t('settings.metadataSection') }}
          </label>
          <label
            class="flex items-start gap-3 rounded-xl border border-white/10 bg-base-100/85 px-3 py-2.5 cursor-pointer hover:border-white/20"
          >
            <input
              type="checkbox"
              class="checkbox checkbox-sm checkbox-primary mt-0.5"
              v-model="sm.settings.value.enhance_metadata"
            />
            <span class="flex-1 text-sm">
              <span class="block">{{ t('settings.enhanceMetadata') }}</span>
              <span class="block text-[11px] text-base-content/50">
                {{ t('settings.enhanceMetadataHint') }}
              </span>
            </span>
          </label>
          <label class="mt-3 block text-xs text-base-content/55">
            <span class="mb-1 block font-semibold text-base-content/70">
              {{ t('settings.artistFolderPolicy') }}
            </span>
            <select
              class="select h-10 w-full rounded-xl border-white/10 bg-base-100/85 text-sm"
              v-model="sm.settings.value.artist_folder_policy"
            >
              <option value="artwork_available">
                {{ t('settings.artistFolderPolicyArtwork') }}
              </option>
              <option value="primary_only">
                {{ t('settings.artistFolderPolicyPrimary') }}
              </option>
              <option value="existing_only">
                {{ t('settings.artistFolderPolicyExisting') }}
              </option>
            </select>
            <span class="mt-1 block text-[11px] text-base-content/50">
              {{ t('settings.artistFolderPolicyHint') }}
            </span>
          </label>
        </div>

        <!-- Playlists -->
        <div>
          <label
            class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
          >
            {{ t('settings.playlistsSection') }}
          </label>
          <label
            class="flex items-start gap-3 rounded-xl border border-white/10 bg-base-100/85 px-3 py-2.5 cursor-pointer hover:border-white/20"
          >
            <input
              type="checkbox"
              class="checkbox checkbox-sm checkbox-primary mt-0.5"
              v-model="sm.settings.value.generate_m3u"
            />
            <span class="flex-1 text-sm">
              <span class="block">{{ t('settings.generateM3u') }}</span>
              <span class="block text-[11px] text-base-content/50">
                {{ t('settings.generateM3uHint') }}
              </span>
            </span>
          </label>
        </div>

        <!-- File organization -->
        <div>
          <label
            class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
          >
            {{ t('settings.organizationSection') }}
          </label>
          <div class="space-y-2">
            <label
              class="flex items-start gap-3 rounded-xl border border-white/10 bg-base-100/85 px-3 py-2.5 cursor-pointer hover:border-white/20"
            >
              <input
                type="checkbox"
                class="checkbox checkbox-sm checkbox-primary mt-0.5"
                v-model="sm.settings.value.organize_by_artist"
              />
              <span class="flex-1 text-sm">
                <span class="block">{{ t('settings.organizeByArtist') }}</span>
                <span class="block text-[11px] text-base-content/50">
                  {{ t('settings.organizeByArtistHint') }}
                </span>
              </span>
            </label>
            <label
              class="flex items-start gap-3 rounded-xl border border-white/10 bg-base-100/85 px-3 py-2.5 transition-colors"
              :class="
                sm.settings.value.organize_by_artist
                  ? 'cursor-pointer hover:border-white/20'
                  : 'cursor-not-allowed opacity-50'
              "
            >
              <input
                type="checkbox"
                class="checkbox checkbox-sm checkbox-primary mt-0.5"
                v-model="sm.settings.value.organize_by_album"
                :disabled="!sm.settings.value.organize_by_artist"
              />
              <span class="flex-1 text-sm">
                <span class="block">{{ t('settings.organizeByAlbum') }}</span>
                <span class="block text-[11px] text-base-content/50">
                  {{ t('settings.organizeByAlbumHint') }}
                </span>
              </span>
            </label>
          </div>
        </div>

        <!-- Duplicate matching -->
        <div>
          <label
            class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
          >
            {{ t('settings.duplicateMatchSection') }}
          </label>
          <div class="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
            <button
              v-for="mode in sm.settingsOptions.duplicate_match_mode"
              :key="mode"
              type="button"
              class="rounded-xl border px-3 py-2.5 text-left text-sm font-medium transition-colors"
              :class="[
                sm.settings.value.duplicate_match_mode === mode
                  ? 'border-primary/50 bg-primary/10 text-primary'
                  : 'border-white/10 hover:border-white/20 hover:bg-white/5',
              ]"
              @click="sm.settings.value.duplicate_match_mode = mode"
            >
              <span class="block">
                {{
                  mode === 'recording'
                    ? t('settings.duplicateMatchRecording')
                    : t('settings.duplicateMatchAlbum')
                }}
              </span>
              <span class="mt-0.5 block text-[11px] font-normal text-base-content/50">
                {{
                  mode === 'recording'
                    ? t('settings.duplicateMatchRecordingHint')
                    : t('settings.duplicateMatchAlbumHint')
                }}
              </span>
            </button>
          </div>
          <p class="text-[11px] text-base-content/40 mt-1.5">
            {{ t('settings.duplicateMatchHint') }}
          </p>
        </div>

        <!-- Parallel downloads -->
        <div>
          <label
            class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
          >
            {{ t('settings.parallelDownloads') }}
          </label>
          <div class="grid grid-cols-3 gap-1.5 sm:grid-cols-6">
            <button
              v-for="n in sm.settingsOptions.max_parallel_downloads"
              :key="n"
              type="button"
              class="rounded-xl border px-2 py-2 text-sm font-medium transition-colors text-center"
              :class="[
                sm.settings.value.max_parallel_downloads === n
                  ? 'border-primary/50 bg-primary/10 text-primary'
                  : 'border-white/10 hover:border-white/20 hover:bg-white/5',
              ]"
              @click="sm.settings.value.max_parallel_downloads = n"
            >
              {{ n }}
            </button>
          </div>
          <p class="text-[11px] text-base-content/40 mt-1.5">
            {{ t('settings.parallelDownloadsHint') }}
          </p>
        </div>

        <!-- Save status -->
        <transition
          enter-active-class="transition duration-200"
          enter-from-class="opacity-0 -translate-y-1"
          enter-to-class="opacity-100 translate-y-0"
          leave-active-class="transition duration-200"
          leave-from-class="opacity-100"
          leave-to-class="opacity-0"
        >
          <div
            v-if="sm.isSaved.value === true"
            class="surface rounded-xl p-3 flex items-center gap-2 text-sm text-primary"
          >
            <Icon icon="clarity:check-line" class="h-4 w-4 shrink-0" />
            {{ t('settings.saved') }}
          </div>
          <div
            v-else-if="sm.isSaved.value === false"
            class="surface rounded-xl p-3 flex items-center gap-2 text-sm text-error"
          >
            <Icon
              icon="clarity:exclamation-circle-line"
              class="h-4 w-4 shrink-0"
            />
            {{ t('settings.saveError') }}
          </div>
        </transition>
      </template>
    </div>

    <div
      v-if="mountedSettingsTabs.api && canUseAdminPages"
      v-show="activeTab === 'api'"
      class="settings-tab-body space-y-5"
    >
      <div>
        <label
          class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
        >
          {{ t('settings.serverConnectionSection') }}
        </label>
        <p class="mb-3 text-sm text-base-content/60">
          {{ t('settings.serverConnectionHint') }}
        </p>

        <div
          v-if="isDeviceMode"
          class="flex items-start gap-3 rounded-xl border border-primary/30 bg-primary/10 px-3 py-3"
        >
          <Icon
            icon="clarity:mobile-line"
            class="mt-0.5 h-5 w-5 shrink-0 text-primary"
          />
          <div class="min-w-0">
            <p class="text-sm font-medium text-primary">
              {{ t('settings.runningOnThisDevice') }}
            </p>
            <p class="mt-1 text-[11px] text-base-content/50">
              {{ t('settings.runningOnThisDeviceSwitchHint') }}
            </p>
          </div>
        </div>

        <div v-else>
          <ServerConnectionFields />
        </div>
      </div>

      <div v-if="canUseAdminPages">
        <label
          class="block text-xs font-semibold uppercase tracking-wider text-base-content/50 mb-2"
        >
          {{ t('settings.jellyfinSection') }}
        </label>
        <div class="space-y-3">
          <label
            class="flex items-start gap-3 rounded-xl border border-white/10 bg-base-100/85 px-3 py-2.5 cursor-pointer hover:border-white/20"
          >
            <input
              type="checkbox"
              class="checkbox checkbox-sm checkbox-primary mt-0.5"
              v-model="sm.settings.value.enable_jellyfin_tools"
            />
            <span class="flex-1 text-sm">
              <span class="block">{{ t('settings.enableJellyfinTools') }}</span>
              <span class="block text-[11px] text-base-content/50">
                {{ t('settings.enableJellyfinToolsHint') }}
              </span>
            </span>
          </label>
          <div>
            <label class="block text-xs text-base-content/50 mb-1.5">
              {{ t('settings.jellyfinUrl') }}
            </label>
            <input
              v-model="sm.settings.value.jellyfin_url"
              type="url"
              class="input-modern h-10 w-full text-sm"
              :placeholder="t('settings.jellyfinUrlPlaceholder')"
              @change="onJellyfinConfigChange"
            />
            <p
              class="mt-1.5 text-center text-[11px] leading-snug text-base-content/40"
            >
              {{ t('settings.jellyfinUrlHint') }}
            </p>
          </div>
          <div>
            <label class="block text-xs text-base-content/50 mb-1.5">
              {{ t('settings.jellyfinApiKey') }}
            </label>
            <div class="flex items-start gap-2">
              <div class="flex min-w-0 flex-1 flex-col">
                <input
                  v-model="sm.settings.value.jellyfin_api_key"
                  type="password"
                  autocomplete="off"
                  class="input-modern h-10 w-full text-sm"
                  :placeholder="t('settings.jellyfinApiKeyPlaceholder')"
                  @change="onJellyfinConfigChange"
                />
                <p
                  class="mt-1.5 text-center text-[11px] leading-snug text-base-content/40"
                >
                  {{ t('settings.jellyfinApiKeyHint') }}
                </p>
              </div>
              <button
                type="button"
                class="btn btn-sm h-10 shrink-0 px-3 rounded-lg border-white/10 bg-base-100/85 hover:bg-base-100"
                :disabled="
                  jellyfinTestLoading ||
                  !sm.settings.value.jellyfin_url?.trim() ||
                  !sm.settings.value.jellyfin_api_key?.trim()
                "
                @click="testJellyfinApi"
              >
                <span
                  v-if="jellyfinTestLoading"
                  class="loading loading-spinner loading-xs"
                ></span>
                {{
                  jellyfinTestLoading
                    ? t('settings.jellyfinTesting')
                    : t('settings.jellyfinTest')
                }}
              </button>
            </div>
            <p
              v-if="jellyfinTestMessage"
              class="mt-1.5 text-center text-[11px]"
              :class="jellyfinTestError ? 'text-error' : 'text-primary'"
            >
              {{ jellyfinTestMessage }}
            </p>
          </div>
          <div>
            <label class="block text-xs text-base-content/50 mb-1.5">
              {{ t('settings.jellyfinMusicLibrary') }}
            </label>
            <div v-if="jellyfinLibraryLoading" class="flex flex-col">
              <div
                class="h-10 w-full rounded-xl bg-base-100/85 border border-white/10 flex items-center px-3"
              >
                <span class="text-sm text-base-content/60">{{
                  t('settings.jellyfinLibraryLoading')
                }}</span>
              </div>
              <p
                class="mt-1.5 text-center text-[11px] leading-snug text-base-content/40"
              >
                {{ t('settings.jellyfinMusicLibraryHint') }}
              </p>
            </div>
            <div v-else-if="jellyfinLibraryError" class="space-y-1.5">
              <div class="flex items-start gap-2">
                <div class="flex min-w-0 flex-1 flex-col">
                  <ThemedSelect
                    v-model="sm.settings.value.jellyfin_music_library"
                    :options="jellyfinLibraryOptions"
                    :placeholder="t('settings.jellyfinMusicLibraryPlaceholder')"
                    disabled
                  />
                  <p
                    class="mt-1.5 text-center text-[11px] leading-snug text-base-content/40"
                  >
                    {{ t('settings.jellyfinMusicLibraryHint') }}
                  </p>
                </div>
                <button
                  type="button"
                  class="btn btn-sm h-10 shrink-0 px-3 rounded-lg border-white/10 bg-base-100/85 hover:bg-base-100"
                  @click="onJellyfinConfigChange"
                  :disabled="jellyfinLibraryLoading"
                >
                  {{ t('common.refresh') }}
                </button>
              </div>
              <p class="text-[11px] text-error">{{ jellyfinLibraryError }}</p>
            </div>
            <div v-else class="flex items-start gap-2">
              <div class="flex min-w-0 flex-1 flex-col">
                <ThemedSelect
                  v-model="sm.settings.value.jellyfin_music_library"
                  :options="jellyfinLibraryOptions"
                  :placeholder="t('settings.jellyfinMusicLibraryPlaceholder')"
                  :disabled="uniqueJellyfinLibraries.length === 0"
                />
                <p
                  class="mt-1.5 text-center text-[11px] leading-snug text-base-content/40"
                >
                  {{ t('settings.jellyfinMusicLibraryHint') }}
                </p>
              </div>
              <button
                type="button"
                class="btn btn-sm h-10 shrink-0 px-3 rounded-lg border-white/10 bg-base-100/85 hover:bg-base-100"
                @click="onJellyfinConfigChange"
                :disabled="jellyfinLibraryLoading"
              >
                {{ t('common.refresh') }}
              </button>
            </div>
          </div>
        </div>
      </div>

      <transition
        enter-active-class="transition duration-200"
        enter-from-class="opacity-0 -translate-y-1"
        enter-to-class="opacity-100 translate-y-0"
        leave-active-class="transition duration-200"
        leave-from-class="opacity-100"
        leave-to-class="opacity-0"
      >
        <div
          v-if="sm.isSaved.value === true"
          class="surface rounded-xl p-3 flex items-center gap-2 text-sm text-primary"
        >
          <Icon icon="clarity:check-line" class="h-4 w-4 shrink-0" />
          {{ t('settings.saved') }}
        </div>
        <div
          v-else-if="sm.isSaved.value === false"
          class="surface rounded-xl p-3 flex items-center gap-2 text-sm text-error"
        >
          <Icon
            icon="clarity:exclamation-circle-line"
            class="h-4 w-4 shrink-0"
          />
          {{ t('settings.saveError') }}
        </div>
      </transition>
    </div>

    <div
      v-if="mountedSettingsTabs.logs && canUseAdminPages"
      v-show="activeTab === 'logs'"
      class="settings-tab-body space-y-5"
    >
      <div class="flex items-center justify-between gap-3">
        <div>
          <label
            class="block text-xs font-semibold uppercase tracking-wider text-base-content/50"
          >
            {{ t('metadata.repairLog') }}
          </label>
          <p class="mt-1 text-[11px] text-base-content/45">
            {{ t('settings.logsHint') }}
          </p>
        </div>
        <button
          type="button"
          class="btn btn-sm h-9 rounded-full border-white/10 bg-base-100/85 hover:bg-base-100"
          :disabled="repairLogLoading"
          @click="loadRepairLog"
        >
          <span
            v-if="repairLogLoading"
            class="loading loading-spinner loading-xs mr-2"
          />
          <Icon v-else icon="clarity:refresh-line" class="h-4 w-4 mr-2" />
          {{ t('common.refresh') }}
        </button>
      </div>

      <div
        v-if="repairLogError"
        class="surface rounded-xl p-3 flex items-center gap-2 text-sm text-error"
      >
        <Icon icon="clarity:exclamation-circle-line" class="h-4 w-4 shrink-0" />
        {{ repairLogError }}
      </div>

      <div
        v-if="repairLog.length === 0 && !repairLogLoading"
        class="surface rounded-2xl p-8 text-center text-sm text-base-content/50"
      >
        <Icon
          icon="clarity:history-line"
          class="mx-auto mb-3 h-9 w-9 text-base-content/20"
        />
        {{ t('metadata.emptyRepairLog') }}
      </div>

      <ul v-else class="max-h-[24rem] space-y-3 overflow-y-auto pr-1">
        <li
          v-for="entry in repairLog"
          :key="`${entry.created_at}-${entry.kind}-${entry.target}`"
          class="surface rounded-2xl p-4"
        >
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <p class="truncate text-sm font-semibold">
                {{ entry.target }}
              </p>
              <p class="mt-1 text-xs text-base-content/45">
                {{ logKindLabel(entry.kind) }} ·
                {{ entry.detail || entry.created_at }}
              </p>
            </div>
            <span
              class="pill shrink-0"
              :class="
                entry.status === 'success'
                  ? 'badge-soft'
                  : 'bg-error/10 text-error'
              "
            >
              {{ entry.status }}
            </span>
          </div>
        </li>
      </ul>
    </div>

    <div
      v-if="mountedSettingsTabs.about"
      v-show="activeTab === 'about'"
      class="settings-tab-body space-y-5"
    >
      <template v-if="!activeAboutSection">
        <div>
          <label
            class="block text-xs font-semibold uppercase tracking-wider text-base-content/50"
          >
            {{ t('settings.aboutTitle') }}
          </label>
          <p class="mt-1 text-sm text-base-content/60">
            {{ t('settings.aboutSubtitle') }}
          </p>
        </div>

        <div class="grid gap-3 md:grid-cols-2">
          <button
            v-for="section in aboutSections"
            :key="section.id"
            type="button"
            class="surface rounded-2xl p-4 text-left transition-colors hover:border-primary/40 hover:bg-primary/5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary/70"
            @click="openAboutSection(section.id)"
          >
            <div class="flex items-start gap-3">
              <Icon
                :icon="section.icon"
                class="mt-0.5 h-5 w-5 shrink-0 text-primary"
              />
              <div class="min-w-0 flex-1">
                <div class="flex items-start justify-between gap-3">
                  <p class="text-sm font-semibold">
                    {{ section.title }}
                  </p>
                  <Icon
                    icon="clarity:angle-line"
                    class="mt-0.5 h-4 w-4 shrink-0 rotate-90 text-base-content/35"
                  />
                </div>
                <p class="mt-1 text-xs leading-relaxed text-base-content/55">
                  {{ section.text }}
                </p>
              </div>
            </div>
          </button>
        </div>

        <button
          type="button"
          class="surface w-full rounded-2xl p-4 text-left transition-colors hover:border-primary/40 hover:bg-primary/5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary/70"
          @click="openAboutSection('workflow')"
        >
          <div class="flex items-start gap-3">
            <Icon
              icon="clarity:flow-chart-line"
              class="mt-0.5 h-5 w-5 shrink-0 text-primary"
            />
            <div class="min-w-0 flex-1">
              <div class="flex items-start justify-between gap-3">
                <p class="text-sm font-semibold">
                  {{ t('settings.aboutWorkflowTitle') }}
                </p>
                <Icon
                  icon="clarity:angle-line"
                  class="mt-0.5 h-4 w-4 shrink-0 rotate-90 text-base-content/35"
                />
              </div>
              <p class="mt-1 text-xs leading-relaxed text-base-content/55">
                {{ t('settings.aboutWorkflowText') }}
              </p>
            </div>
          </div>
        </button>
      </template>

      <template v-else>
        <button
          type="button"
          class="btn btn-sm h-9 rounded-full border-white/10 bg-base-100/85 hover:bg-base-100"
          @click="closeAboutSection"
        >
          <Icon icon="clarity:arrow-line" class="mr-2 h-4 w-4 rotate-180" />
          {{ t('settings.aboutBack') }}
        </button>

        <div class="surface rounded-2xl p-5">
          <div class="flex items-start gap-3">
            <Icon
              :icon="activeAboutSection.icon"
              class="mt-0.5 h-6 w-6 shrink-0 text-primary"
            />
            <div class="min-w-0">
              <p class="text-lg font-semibold">
                {{ activeAboutSection.title }}
              </p>
              <p class="mt-2 text-sm leading-relaxed text-base-content/65">
                {{ activeAboutSection.detail }}
              </p>
            </div>
          </div>
        </div>

        <div class="grid gap-3 md:grid-cols-2">
          <div class="surface rounded-2xl p-4">
            <p
              class="text-xs font-semibold uppercase tracking-wider text-base-content/45"
            >
              {{ t('settings.aboutWhatItDoes') }}
            </p>
            <ul class="mt-3 space-y-2">
              <li
                v-for="item in activeAboutSection.points"
                :key="item"
                class="flex gap-2 text-sm leading-relaxed text-base-content/65"
              >
                <Icon
                  icon="clarity:check-circle-line"
                  class="mt-0.5 h-4 w-4 shrink-0 text-primary"
                />
                <span>{{ item }}</span>
              </li>
            </ul>
          </div>

          <div class="surface rounded-2xl p-4">
            <p
              class="text-xs font-semibold uppercase tracking-wider text-base-content/45"
            >
              {{ t('settings.aboutTips') }}
            </p>
            <ul class="mt-3 space-y-2">
              <li
                v-for="item in activeAboutSection.tips"
                :key="item"
                class="flex gap-2 text-sm leading-relaxed text-base-content/65"
              >
                <Icon
                  icon="clarity:lightbulb-line"
                  class="mt-0.5 h-4 w-4 shrink-0 text-primary"
                />
                <span>{{ item }}</span>
              </li>
            </ul>
          </div>
        </div>
      </template>
    </div>

    <div
      v-if="mountedSettingsTabs.help"
      v-show="activeTab === 'help'"
      class="settings-tab-body space-y-5"
    >
      <div class="flex items-start justify-between gap-3">
        <div>
          <label
            class="block text-xs font-semibold uppercase tracking-wider text-base-content/50"
          >
            {{ t('settings.helpTitle') }}
          </label>
          <p class="mt-1 text-sm text-base-content/60">
            {{ t('settings.helpSubtitle') }}
          </p>
        </div>
        <button
          type="button"
          class="btn btn-sm h-9 rounded-full border-white/10 bg-base-100/85 hover:bg-base-100"
          :disabled="helpLoading"
          @click="loadUpdateStatus(true)"
        >
          <span
            v-if="helpLoading"
            class="loading loading-spinner loading-xs mr-2"
          />
          <Icon v-else icon="clarity:refresh-line" class="h-4 w-4 mr-2" />
          {{ t('settings.checkUpdates') }}
        </button>
      </div>

      <div class="grid gap-3 md:grid-cols-2">
        <div class="surface rounded-2xl p-4">
          <p class="text-xs uppercase tracking-wider text-base-content/45">
            {{ t('settings.currentVersion') }}
          </p>
          <p class="mt-2 text-2xl font-bold text-base-content">
            v{{ currentAppVersion }}
          </p>
        </div>
        <div class="surface rounded-2xl p-4">
          <p class="text-xs uppercase tracking-wider text-base-content/45">
            {{ t('settings.latestVersion') }}
          </p>
          <p class="mt-2 text-2xl font-bold text-base-content">
            {{ latestVersionLabel }}
          </p>
        </div>
      </div>

      <div
        v-if="versionMismatch"
        class="surface rounded-xl border border-warning/30 bg-warning/10 p-3 flex gap-3 items-start text-sm text-warning"
      >
        <Icon icon="clarity:warning-standard-line" class="h-5 w-5 shrink-0" />
        <span>{{ versionMismatchMessage }}</span>
      </div>

      <div
        v-if="helpError"
        class="surface rounded-xl p-3 flex items-center gap-2 text-sm text-error"
      >
        <Icon icon="clarity:exclamation-circle-line" class="h-4 w-4 shrink-0" />
        {{ helpError }}
      </div>

      <div class="surface rounded-2xl p-4">
        <div class="flex items-start gap-3">
          <Icon
            :icon="updateStatusIcon"
            class="mt-0.5 h-5 w-5 shrink-0 text-primary"
          />
          <div class="min-w-0 flex-1">
            <p class="text-sm font-semibold">
              {{ updateStatusTitle }}
            </p>
            <p class="mt-1 text-xs leading-relaxed text-base-content/55">
              {{ updateStatusMessage }}
            </p>
            <a
              v-if="updateStatus?.release_url"
              :href="updateStatus.release_url"
              target="_blank"
              rel="noreferrer"
              class="mt-2 inline-flex text-xs font-medium text-primary hover:text-primary-focus"
            >
              {{ t('settings.viewRelease') }}
            </a>
          </div>
        </div>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <button
          v-if="!updateRunning"
          type="button"
          class="btn btn-primary btn-sm h-10 rounded-full px-5"
          :disabled="!canRunUpdate"
          @click="runUpdate"
        >
          <Icon icon="clarity:download-cloud-line" class="h-4 w-4 mr-2" />
          {{ t('settings.updateApp') }}
        </button>
        <p class="text-xs text-base-content/45">
          {{ updateHintText }}
        </p>
      </div>

      <div
        v-if="updateWaiting"
        class="surface rounded-2xl border border-primary/30 bg-primary/10 p-5"
      >
        <div class="flex items-start gap-3">
          <span
            class="loading loading-spinner loading-md shrink-0 text-primary mt-0.5"
          />
          <div class="min-w-0">
            <p class="font-semibold text-primary">
              {{ t('settings.updateInProgress') }}
            </p>
            <p class="mt-1 text-sm text-base-content/70">
              {{ updateInProgressHintText }}
            </p>
          </div>
        </div>
      </div>

      <div
        v-if="updateFailed"
        class="surface rounded-2xl border border-error/30 bg-error/10 p-5"
      >
        <div class="flex items-start gap-3">
          <Icon
            icon="clarity:exclamation-circle-line"
            class="mt-0.5 h-6 w-6 shrink-0 text-error"
          />
          <div class="min-w-0">
            <p class="font-semibold text-error">
              {{ t('settings.updateFailed') }}
            </p>
            <p class="mt-1 text-sm text-base-content/70">
              {{ updateFailureMessage }}
            </p>
          </div>
        </div>
      </div>

      <div
        v-if="updateCompleted"
        class="surface rounded-2xl border border-success/30 bg-success/10 p-5"
      >
        <div class="flex items-start gap-3">
          <Icon
            icon="clarity:success-standard-line"
            class="mt-0.5 h-6 w-6 shrink-0 text-success"
          />
          <div>
            <p class="font-semibold text-success">
              {{ t('settings.updateFinished') }}
            </p>
            <p class="mt-1 text-sm text-base-content/70">
              {{ t('settings.refreshAfterUpdate') }}
            </p>
            <button
              type="button"
              class="btn btn-success btn-sm mt-4 h-10 rounded-full px-5"
              @click="refreshPage"
            >
              <Icon icon="clarity:refresh-line" class="mr-2 h-4 w-4" />
              {{ t('settings.refreshPage') }}
            </button>
          </div>
        </div>
      </div>

      <div
        v-if="
          updateResult && !updateCompleted && !updateWaiting && !updateFailed
        "
        class="surface rounded-2xl p-4"
        :class="updateResult.success ? 'text-base-content' : 'text-error'"
      >
        <p class="text-sm font-semibold">
          {{ updateResult.message || t('settings.updateFinished') }}
        </p>
        <p
          v-if="updateResult.requires_restart"
          class="mt-1 text-xs text-base-content/55"
        >
          {{ t('settings.restartRequired') }}
        </p>
        <p
          v-if="updateResult.restart_scheduled"
          class="mt-1 text-xs text-success"
        >
          {{ t('settings.restartScheduled') }}
        </p>
        <div v-if="updateResult.commands?.length" class="mt-3 space-y-2">
          <p class="text-xs text-base-content/55">
            {{ t('settings.manualUpdateCommands') }}
          </p>
          <code
            v-for="command in updateResult.commands"
            :key="command"
            class="block rounded-lg border border-white/10 bg-black/30 px-3 py-2 text-xs text-base-content"
          >
            {{ command }}
          </code>
        </div>
        <pre
          v-if="updateResult.terminal_output || updateResult.pull_output"
          class="mt-3 max-h-40 overflow-auto rounded-xl border border-white/10 bg-black/30 p-3 text-xs text-base-content/70"
          >{{ updateResult.terminal_output || updateResult.pull_output }}</pre
        >
      </div>
    </div>

    <!-- Footer -->
    <div
      v-if="canUseAdminPages"
      class="flex items-center justify-end gap-2 px-4 py-4 border-t border-white/5 sm:px-6"
    >
      <button
        class="btn btn-primary btn-sm h-10 px-6 rounded-full"
        @click="sm.saveSettings()"
      >
        {{ t('common.save') }}
      </button>
    </div>
  </div>
</template>

<script setup>
import {
  ref,
  computed,
  watch,
  onMounted,
  onBeforeUnmount,
  nextTick,
  reactive,
} from 'vue'
import { useRoute } from 'vue-router'
import { Icon } from '@iconify/vue'
import { useSettingsManager } from '../model/settings'
import { useCookiesManager } from '../model/cookies'
import { useDownloadDestination } from '../model/downloadDestination'
import {
  deviceMusicPath,
  deviceMusicName,
  allFilesAccessGranted,
  refreshAllFilesAccess,
  requestAllFilesAccess,
  pickDeviceMusicFolder,
  useDefaultMusicFolder,
  getDefaultMusicDir,
} from '../model/deviceStorage'
import { notifyLibraryChanged } from '../model/librarySession'
import { settingsTabsNeedMenu } from '../model/settingsTabsOverflow'
import {
  supportedAudioFormats,
  ffmpegAvailable,
  loadCapabilities,
} from '../model/capabilities'
import {
  getConnectionMode,
  isCapacitorNative,
  isEmbeddedServerAvailable,
  serverRouteEpoch,
  setConnectionMode,
  usesCustomServerUrl,
} from '../model/serverConnection'
import { useAuthSession } from '../model/authSession'
import { useI18n } from '../i18n'
import API from '../model/api'
import { usesApkUpdateFlow } from '../model/appUpdate'
import {
  checkDowntifyVersion,
  getCachedUpdateStatus,
} from '../model/appVersion'
import { installApkUpdate } from '../model/apkUpdate'
import ThemedSelect from './ThemedSelect.vue'
import SecretField from './SecretField.vue'
import ServerConnectionFields from './ServerConnectionFields.vue'

const route = useRoute()

const sm = useSettingsManager()
const cookies = useCookiesManager()
const {
  status: cookiesStatus,
  busy: cookiesBusy,
  checking: cookiesChecking,
  importing: cookiesImporting,
  signingIn: cookiesSigningIn,
  error: cookiesError,
  warnings: cookiesWarnings,
  canWrite: cookiesCanWrite,
  importBrowsers: cookiesImportBrowsers,
  browserImportAvailable: cookiesBrowserImportAvailable,
  youtubeSignInAvailable: cookiesYoutubeSignInAvailable,
} = cookies
const cookiesPicker = ref(null)
const {
  destination,
  localFolderName,
  localFolderReady,
  localFolderBlockReason,
  usesBrowserDownloads,
  usesNativeDownloads,
  isLocal,
  setDestination,
  pickLocalFolder,
  activateLocalDestination,
} = useDownloadDestination()
const { t, locale, setLocale, locales } = useI18n()
const {
  user: authUser,
  profiles: authProfiles,
  isAdmin,
  canUseAdminPages,
} = useAuthSession()
const accountDisplayName = ref('')
const accountPassword = ref('')
const accountPin = ref('')
const accountSaving = ref(false)
const accountSaveError = ref('')
const accountSaveMessage = ref('')
const newUsername = ref('')
const newDisplayName = ref('')
const newPassword = ref('')
const newPin = ref('')
const newAccountSaving = ref(false)
const newAccountError = ref('')
const familyDrafts = reactive({})
const familySaving = reactive({})
const familySaveError = reactive({})
const familySaveMessage = reactive({})
const folderPickerError = ref('')
const activeTab = ref('general')
const settingsPanelRef = ref(null)
const tabShellRef = ref(null)
const tabMeasureRef = ref(null)
const tabMenuRef = ref(null)
const tabMenuOpen = ref(false)
const mountedSettingsTabs = reactive({
  general: true,
  accounts: false,
  api: false,
  logs: false,
  about: false,
  help: false,
})
const showSettingsTabMenu = ref(isCapacitorNative())
const isMobileAppBar = ref(false)
const isNativeSettingsMenu = isCapacitorNative()
const tabBarObserver = ref(null)
const mobileBarQuery = ref(null)
const activeAboutSectionId = ref('')
let lastSettingsMenuToggleAt = 0

const ALL_SETTINGS_TABS = [
  { id: 'general', labelKey: 'settings.generalTab' },
  { id: 'accounts', labelKey: 'auth.accounts' },
  { id: 'api', labelKey: 'settings.apiTab' },
  { id: 'logs', labelKey: 'settings.logsTab' },
  { id: 'about', labelKey: 'settings.aboutTab' },
  { id: 'help', labelKey: 'settings.helpTab' },
]
const FAMILY_SETTINGS_TAB_IDS = new Set([
  'general',
  'accounts',
  'about',
  'help',
])
const settingsTabs = computed(() =>
  canUseAdminPages.value
    ? ALL_SETTINGS_TABS
    : ALL_SETTINGS_TABS.filter((tab) => FAMILY_SETTINGS_TAB_IDS.has(tab.id))
)
const activeSettingsTabLabel = computed(
  () =>
    settingsTabs.value.find((tab) => tab.id === activeTab.value)?.labelKey ||
    'settings.generalTab'
)
const useMobileAppBarMenu = computed(
  () =>
    isNativeSettingsMenu || (showSettingsTabMenu.value && isMobileAppBar.value)
)

function syncSettingsMobileAction() {
  if (typeof window === 'undefined') return
  if (!useMobileAppBarMenu.value) {
    window.dispatchEvent(
      new CustomEvent('downtify:clear-mobile-route-action', {
        detail: { routeName: 'Settings' },
      })
    )
    return
  }
  window.dispatchEvent(
    new CustomEvent('downtify:mobile-route-action', {
      detail: {
        routeName: 'Settings',
        icon: 'clarity:menu-line',
        label: t('common.more'),
        title: t('common.more'),
        onClick: () => {
          const now = Date.now()
          if (now - lastSettingsMenuToggleAt < 350) return
          lastSettingsMenuToggleAt = now
          tabMenuOpen.value = !tabMenuOpen.value
        },
      },
    })
  )
}

function resetSettingsScroll() {
  const panel = settingsPanelRef.value
  if (panel) panel.scrollLeft = 0
  const wrap = panel?.querySelector('.settings-tabs-wrap')
  if (wrap) wrap.scrollLeft = 0
}

function layoutSettingsTabs() {
  if (isNativeSettingsMenu) {
    showSettingsTabMenu.value = true
    resetSettingsScroll()
    return
  }
  const shell = tabShellRef.value
  const measure = tabMeasureRef.value
  if (!shell || !measure) return
  const tabs = [...measure.children]
  if (!tabs.length) {
    showSettingsTabMenu.value = false
    return
  }
  const styles = getComputedStyle(shell)
  const gap = Number.parseFloat(styles.columnGap || styles.gap) || 0
  const padding =
    (Number.parseFloat(styles.paddingLeft) || 0) +
    (Number.parseFloat(styles.paddingRight) || 0)
  showSettingsTabMenu.value = settingsTabsNeedMenu({
    tabWidths: tabs.map((el) => el.getBoundingClientRect().width),
    gap,
    available: shell.clientWidth - padding,
  })
  if (!showSettingsTabMenu.value) tabMenuOpen.value = false
  resetSettingsScroll()
}

function onTabMenuDocumentClick(event) {
  if (useMobileAppBarMenu.value) return
  if (!tabMenuRef.value?.contains(event.target)) tabMenuOpen.value = false
}

function setActiveTab(tab) {
  if (!settingsTabs.value.some((item) => item.id === tab)) return
  if (tab in mountedSettingsTabs) mountedSettingsTabs[tab] = true
  activeTab.value = tab
  tabMenuOpen.value = false
  nextTick(resetSettingsScroll)
}

function onMobileBarQueryChange() {
  isMobileAppBar.value = Boolean(mobileBarQuery.value?.matches)
}

watch([settingsTabs, locale], () => {
  nextTick(layoutSettingsTabs)
})

watch(useMobileAppBarMenu, () => {
  syncSettingsMobileAction()
})

onMounted(() => {
  document.addEventListener('click', onTabMenuDocumentClick)
  if (!isNativeSettingsMenu) {
    tabBarObserver.value = new ResizeObserver(() => layoutSettingsTabs())
    if (tabShellRef.value) tabBarObserver.value.observe(tabShellRef.value)
    if (typeof window.matchMedia === 'function') {
      mobileBarQuery.value = window.matchMedia('(max-width: 1023px)')
      onMobileBarQueryChange()
      mobileBarQuery.value.addEventListener('change', onMobileBarQueryChange)
    }
  }
  nextTick(() => {
    layoutSettingsTabs()
    syncSettingsMobileAction()
  })
  if (canUseAdminPages.value) cookies.refresh()
})
onBeforeUnmount(() => {
  document.removeEventListener('click', onTabMenuDocumentClick)
  tabBarObserver.value?.disconnect()
  tabBarObserver.value = null
  mobileBarQuery.value?.removeEventListener('change', onMobileBarQueryChange)
  window.dispatchEvent(
    new CustomEvent('downtify:clear-mobile-route-action', {
      detail: { routeName: 'Settings' },
    })
  )
})
const jellyfinLibraries = ref([])
const jellyfinLibraryLoading = ref(false)
const jellyfinLibraryError = ref('')
const jellyfinTestLoading = ref(false)
const jellyfinTestMessage = ref('')
const jellyfinTestError = ref(false)
const embeddedAvailable = computed(() => isEmbeddedServerAvailable())
const usesCustomServer = computed(() => {
  serverRouteEpoch.value
  return usesCustomServerUrl()
})
const connectionMode = ref(getConnectionMode())
const isDeviceMode = computed(
  () => embeddedAvailable.value && connectionMode.value === 'device'
)
const deviceDownloadError = ref('')
const deviceDefaultDir = ref('')
const deviceLocationLabel = computed(() => {
  if (deviceMusicName.value) return deviceMusicName.value
  const path = sm.settings.value.server_media_location || deviceMusicPath.value
  if (path) {
    const segments = String(path).split('/').filter(Boolean)
    return segments[segments.length - 1] || path
  }
  return t('settings.deviceLocationDefault')
})
const deviceLocationPath = computed(
  () =>
    sm.settings.value.server_media_location ||
    deviceMusicPath.value ||
    deviceDefaultDir.value
)
const deviceStorageGranted = computed(() => allFilesAccessGranted.value)
const formatOptions = computed(() => {
  const all = sm.settingsOptions.format
  // On the embedded device backend, only offer formats the bundled ffmpeg can
  // actually produce; remote/server builds expose the full list.
  if (!isDeviceMode.value) return all
  const supported = supportedAudioFormats.value
  const filtered = all.filter((fmt) => supported.includes(fmt))
  return filtered.length ? filtered : all
})
const repairLog = ref([])
const repairLogLoading = ref(false)
const repairLogError = ref('')
const updateStatus = ref(null)
const helpLoading = ref(false)
const helpError = ref('')
const updateRunning = ref(false)
const updateWaiting = ref(false)
const updateFailed = ref(false)
const updateFailureMessage = ref('')
const updateResult = ref(null)
const updateCompleted = ref(false)
let updateCompletionTimer = null

function clearUpdateTimers() {
  clearTimeout(updateCompletionTimer)
  updateCompletionTimer = null
}

function resetUpdateFeedback() {
  updateFailed.value = false
  updateFailureMessage.value = ''
  updateResult.value = null
  updateCompleted.value = false
}

function markUpdateFailed(message) {
  updateWaiting.value = false
  updateRunning.value = false
  updateFailed.value = true
  updateFailureMessage.value = message || t('settings.updateFailed')
}

function applySettingsTab(tab) {
  if (settingsTabs.value.some((item) => item.id === tab)) {
    setActiveTab(tab)
  }
}

function openSettingsTab(event) {
  applySettingsTab(event?.detail?.tab)
}

watch(
  authUser,
  (user) => {
    accountDisplayName.value = user?.display_name || user?.username || ''
  },
  { immediate: true }
)

async function saveOwnAccount() {
  accountSaveError.value = ''
  accountSaveMessage.value = ''
  accountSaving.value = true
  try {
    const payload = { display_name: accountDisplayName.value }
    if (accountPassword.value) payload.password = accountPassword.value
    if (accountPin.value) payload.pin = accountPin.value
    await API.updateAccount(payload)
    accountPassword.value = ''
    accountSaveMessage.value = t('auth.saved')
  } catch (err) {
    accountSaveError.value =
      err?.response?.data?.detail || err?.message || t('auth.failed')
  } finally {
    accountSaving.value = false
  }
}

function familyDraft(profileId) {
  const id = String(profileId)
  if (!familyDrafts[id]) {
    familyDrafts[id] = { password: '', pin: '' }
  }
  return familyDrafts[id]
}

async function resetFamilyLogin(profile) {
  const id = String(profile.id)
  const draft = familyDraft(id)
  familySaveError[id] = ''
  familySaveMessage[id] = ''
  const payload = {}
  if (draft.password) payload.password = draft.password
  if (draft.pin) payload.pin = draft.pin
  if (!payload.password && !payload.pin) {
    familySaveError[id] = t('auth.resetLoginNeedValue')
    return
  }
  familySaving[id] = true
  try {
    await API.updateFamilyAccount(profile.id, payload)
    draft.password = ''
    draft.pin = ''
    familySaveMessage[id] = t('auth.resetLoginSaved', {
      name: profile.display_name || profile.username,
    })
  } catch (err) {
    familySaveError[id] =
      err?.response?.data?.detail || err?.message || t('auth.failed')
  } finally {
    familySaving[id] = false
  }
}

async function addFamilyAccount() {
  newAccountError.value = ''
  newAccountSaving.value = true
  try {
    await API.createAccount({
      username: newUsername.value,
      display_name: newDisplayName.value,
      password: newPassword.value,
      pin: newPin.value,
    })
    newUsername.value = ''
    newDisplayName.value = ''
    newPassword.value = ''
    newPin.value = ''
  } catch (err) {
    newAccountError.value =
      err?.response?.data?.detail || err?.message || t('auth.failed')
  } finally {
    newAccountSaving.value = false
  }
}

async function removeAccount(profile) {
  if (!window.confirm(t('auth.deleteConfirm', { name: profile.username }))) {
    return
  }
  try {
    await API.deleteAccount(profile.id)
  } catch (err) {
    newAccountError.value =
      err?.response?.data?.detail || err?.message || t('auth.failed')
  }
}

async function initDeviceStorage() {
  if (!isDeviceMode.value || !isCapacitorNative()) return
  await refreshAllFilesAccess()
  if (!deviceDefaultDir.value) {
    deviceDefaultDir.value = await getDefaultMusicDir()
  }
}

async function chooseDeviceFolder() {
  deviceDownloadError.value = ''
  // The embedded Python backend reads/writes the folder by absolute path, which
  // needs broad storage access (a per-folder SAF grant is not enough).
  const granted = await requestAllFilesAccess()
  if (!granted) {
    deviceDownloadError.value = t('settings.deviceStoragePermission')
    return
  }
  try {
    const path = await pickDeviceMusicFolder()
    sm.settings.value.server_media_location = path
    sm.saveSettings()
    notifyLibraryChanged()
  } catch (err) {
    if (err?.name === 'AbortError') return
    deviceDownloadError.value =
      err?.message === 'no-path'
        ? t('settings.deviceLocationNoPath')
        : err?.message || t('settings.deviceLocationError')
  }
}

async function resetDeviceFolder() {
  deviceDownloadError.value = ''
  const granted = await requestAllFilesAccess()
  if (!granted) {
    deviceDownloadError.value = t('settings.deviceStoragePermission')
    return
  }
  try {
    const path = await useDefaultMusicFolder()
    sm.settings.value.server_media_location = path
    deviceDefaultDir.value = path
    sm.saveSettings()
    notifyLibraryChanged()
  } catch (err) {
    deviceDownloadError.value =
      err?.message || t('settings.deviceLocationError')
  }
}

onMounted(() => initDeviceStorage())
watch(isDeviceMode, () => initDeviceStorage())

onMounted(() => loadCapabilities())
watch(
  formatOptions,
  (options) => {
    if (!options.length) return
    if (!options.includes(sm.settings.value.format)) {
      sm.settings.value.format = options[0]
    }
  },
  { immediate: true }
)
onMounted(() =>
  window.addEventListener('downtify:open-settings', openSettingsTab)
)
onBeforeUnmount(() =>
  window.removeEventListener('downtify:open-settings', openSettingsTab)
)
onBeforeUnmount(() => clearUpdateTimers())
function normalizedJellyfinLibraryName(value) {
  return String(value || '')
    .normalize('NFKC')
    .replace(
      /[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]/g,
      ''
    )
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase()
}

const uniqueJellyfinLibraries = computed(() => {
  return uniqueLibrariesByName(jellyfinLibraries.value)
})

const jellyfinLibraryOptions = computed(() =>
  uniqueJellyfinLibraries.value.map((lib) => ({
    value: lib.name,
    label: lib.display_name || lib.name,
  }))
)

const aboutSections = computed(() => {
  const sections = [
    {
      id: 'search',
      icon: 'clarity:search-line',
      title: t('settings.aboutSearchTitle'),
      text: t('settings.aboutSearchText'),
      detail: t('settings.aboutSearchDetail'),
      points: [
        t('settings.aboutSearchPoint1'),
        t('settings.aboutSearchPoint2'),
        t('settings.aboutSearchPoint3'),
      ],
      tips: [t('settings.aboutSearchTip1'), t('settings.aboutSearchTip2')],
    },
    {
      id: 'library',
      icon: 'clarity:library-line',
      title: t('settings.aboutLibraryTitle'),
      text: t('settings.aboutLibraryText'),
      detail: t('settings.aboutLibraryDetail'),
      points: [
        t('settings.aboutLibraryPoint1'),
        t('settings.aboutLibraryPoint2'),
        t('settings.aboutLibraryPoint3'),
      ],
      tips: [t('settings.aboutLibraryTip1'), t('settings.aboutLibraryTip2')],
    },
    {
      id: 'queue',
      icon: 'clarity:download-line',
      title: t('settings.aboutQueueTitle'),
      text: t('settings.aboutQueueText'),
      detail: t('settings.aboutQueueDetail'),
      points: [
        t('settings.aboutQueuePoint1'),
        t('settings.aboutQueuePoint2'),
        t('settings.aboutQueuePoint3'),
      ],
      tips: [t('settings.aboutQueueTip1'), t('settings.aboutQueueTip2')],
    },
    {
      id: 'player',
      icon: 'clarity:headphones-line',
      title: t('settings.aboutPlayerTitle'),
      text: t('settings.aboutPlayerText'),
      detail: t('settings.aboutPlayerDetail'),
      points: [
        t('settings.aboutPlayerPoint1'),
        t('settings.aboutPlayerPoint2'),
        t('settings.aboutPlayerPoint3'),
      ],
      tips: [t('settings.aboutPlayerTip1'), t('settings.aboutPlayerTip2')],
    },
    {
      id: 'monitor',
      icon: 'clarity:eye-line',
      title: t('settings.aboutMonitorTitle'),
      text: t('settings.aboutMonitorText'),
      detail: t('settings.aboutMonitorDetail'),
      points: [
        t('settings.aboutMonitorPoint1'),
        t('settings.aboutMonitorPoint2'),
        t('settings.aboutMonitorPoint3'),
      ],
      tips: [t('settings.aboutMonitorTip1'), t('settings.aboutMonitorTip2')],
    },
    {
      id: 'metadata',
      icon: 'clarity:tag-line',
      title: t('settings.aboutMetadataTitle'),
      text: t('settings.aboutMetadataText'),
      detail: t('settings.aboutMetadataDetail'),
      points: [
        t('settings.aboutMetadataPoint1'),
        t('settings.aboutMetadataPoint2'),
        t('settings.aboutMetadataPoint3'),
      ],
      tips: [t('settings.aboutMetadataTip1'), t('settings.aboutMetadataTip2')],
    },
    {
      id: 'artistImages',
      icon: 'clarity:image-gallery-line',
      title: t('settings.aboutArtistImagesTitle'),
      text: t('settings.aboutArtistImagesText'),
      detail: t('settings.aboutArtistImagesDetail'),
      points: [
        t('settings.aboutArtistImagesPoint1'),
        t('settings.aboutArtistImagesPoint2'),
        t('settings.aboutArtistImagesPoint3'),
      ],
      tips: [
        t('settings.aboutArtistImagesTip1'),
        t('settings.aboutArtistImagesTip2'),
      ],
    },
    {
      id: 'jellyfin',
      icon: 'clarity:server-line',
      title: t('settings.aboutJellyfinTitle'),
      text: t('settings.aboutJellyfinText'),
      detail: t('settings.aboutJellyfinDetail'),
      points: [
        t('settings.aboutJellyfinPoint1'),
        t('settings.aboutJellyfinPoint2'),
        t('settings.aboutJellyfinPoint3'),
      ],
      tips: [t('settings.aboutJellyfinTip1'), t('settings.aboutJellyfinTip2')],
    },
    {
      id: 'health',
      icon: 'clarity:info-standard-line',
      title: t('settings.aboutHealthTitle'),
      text: t('settings.aboutHealthText'),
      detail: t('settings.aboutHealthDetail'),
      points: [
        t('settings.aboutHealthPoint1'),
        t('settings.aboutHealthPoint2'),
        t('settings.aboutHealthPoint3'),
      ],
      tips: [t('settings.aboutHealthTip1'), t('settings.aboutHealthTip2')],
    },
    {
      id: 'settings',
      icon: 'clarity:cog-line',
      title: t('settings.aboutSettingsTitle'),
      text: t('settings.aboutSettingsText'),
      detail: t('settings.aboutSettingsDetail'),
      points: [
        t('settings.aboutSettingsPoint1'),
        t('settings.aboutSettingsPoint2'),
        t('settings.aboutSettingsPoint3'),
      ],
      tips: [t('settings.aboutSettingsTip1'), t('settings.aboutSettingsTip2')],
    },
  ]
  if (canUseAdminPages.value) return sections
  return sections.filter((section) => section.id !== 'jellyfin')
})

const aboutWorkflowSection = computed(() => ({
  id: 'workflow',
  icon: 'clarity:flow-chart-line',
  title: t('settings.aboutWorkflowTitle'),
  text: t('settings.aboutWorkflowText'),
  detail: t('settings.aboutWorkflowDetail'),
  points: [
    t('settings.aboutWorkflowPoint1'),
    t('settings.aboutWorkflowPoint2'),
    t('settings.aboutWorkflowPoint3'),
  ],
  tips: [t('settings.aboutWorkflowTip1'), t('settings.aboutWorkflowTip2')],
}))

const activeAboutSection = computed(() => {
  if (activeAboutSectionId.value === 'workflow') {
    return aboutWorkflowSection.value
  }
  return (
    aboutSections.value.find(
      (section) => section.id === activeAboutSectionId.value
    ) || null
  )
})

function openAboutSection(id) {
  activeAboutSectionId.value = id
}

function closeAboutSection() {
  activeAboutSectionId.value = ''
}

const currentAppVersion = computed(() => {
  const version = updateStatus.value?.current_version
  return version || t('settings.unknownVersion')
})

const versionMismatch = computed(() =>
  Boolean(updateStatus.value?.version_mismatch)
)

const versionMismatchMessage = computed(() => {
  const status = updateStatus.value
  if (!status?.version_mismatch) return ''
  return t('settings.versionMismatchHint', {
    app: status.current_version,
    server: status.connected_server_version,
    latest: status.latest_version || status.connected_server_version,
  })
})

const latestVersionLabel = computed(() => {
  if (helpLoading.value && !updateStatus.value) return t('settings.checking')
  const latest = updateStatus.value?.latest_version
  return latest ? `v${latest}` : t('settings.unknownVersion')
})

const canRunUpdate = computed(() => {
  if (usesApkUpdateFlow()) {
    return Boolean(
      updateStatus.value?.update_available ||
        updateStatus.value?.needs_apk_update
    )
  }
  return Boolean(updateStatus.value?.update_available)
})

const updateHintText = computed(() => {
  if (usesApkUpdateFlow()) {
    if (updateStatus.value?.needs_server_update) {
      return t('settings.updateHintServerBehind')
    }
    return t('settings.updateHintApk')
  }
  return t('settings.updateHint')
})

const updateInProgressHintText = computed(() =>
  usesApkUpdateFlow()
    ? t('settings.updateInProgressHintApk')
    : t('settings.updateInProgressHint')
)

const updateStatusIcon = computed(() => {
  if (helpLoading.value) return 'clarity:refresh-line'
  if (updateStatus.value?.update_available) return 'clarity:download-cloud-line'
  if (helpError.value || updateStatus.value?.error) {
    return 'clarity:exclamation-circle-line'
  }
  return 'clarity:check-circle-line'
})

const updateStatusTitle = computed(() => {
  if (helpLoading.value) return t('settings.checkingUpdates')
  if (updateStatus.value?.update_available) {
    return t('settings.updateAvailable')
  }
  if (helpError.value || updateStatus.value?.error) {
    return t('settings.updateCheckFailed')
  }
  return t('settings.upToDate')
})

const updateStatusMessage = computed(() => {
  if (helpLoading.value) return t('settings.checkingUpdatesHint')
  if (updateStatus.value?.update_available) {
    return t('settings.updateAvailableHint', {
      version: updateStatus.value.latest_version,
    })
  }
  if (updateStatus.value?.error) return updateStatus.value.error
  return t('settings.upToDateHint')
})

function uniqueLibrariesByName(libraries) {
  const seen = new Set()
  return (libraries || []).filter((lib) => {
    const key = normalizedJellyfinLibraryName(lib?.name)
    if (!key || seen.has(key)) return false
    seen.add(key)
    return true
  })
}

const localFolderBlockMessage = computed(() => {
  if (localFolderBlockReason.value === 'insecure') {
    return t('settings.localFolderInsecure')
  }
  if (localFolderBlockReason.value === 'browser') {
    return t('settings.localFolderUnsupported')
  }
  return ''
})

const localDestinationHint = computed(() => {
  if (usesNativeDownloads.value) {
    return t('settings.downloadDestinationDeviceHint')
  }
  return usesBrowserDownloads.value
    ? t('settings.downloadDestinationBrowserHint')
    : t('settings.downloadDestinationLocalHint')
})

const localFolderDetailHint = computed(() => {
  if (usesNativeDownloads.value) return t('settings.deviceDownloadsHint')
  return usesBrowserDownloads.value
    ? t('settings.browserDownloadsHint')
    : t('settings.localFolderNameHint')
})

function localFolderErrorMessage(reason) {
  if (reason === 'insecure') return t('settings.localFolderInsecure')
  if (reason === 'browser') return t('settings.localFolderUnsupported')
  return t('settings.localFolderError')
}

function providerLabel(provider) {
  if (provider === 'youtube-music') return 'YouTube Music'
  if (provider === 'youtube') return 'YouTube'
  return provider
}

function cookiesRelativeTime(iso) {
  if (!iso) return ''
  const ms = Date.parse(iso)
  if (Number.isNaN(ms)) return ''
  const mins = Math.max(0, Math.round((Date.now() - ms) / 60000))
  if (mins < 1) return t('monitor.timeJustNow')
  if (mins < 60) return t('monitor.timeMinAgo', { n: mins })
  const hrs = Math.round(mins / 60)
  if (hrs < 24) return t('monitor.timeHourAgo', { n: hrs })
  return t('monitor.timeDayAgo', { n: Math.round(hrs / 24) })
}

const cookiesHealth = computed(() => {
  const h = cookiesStatus.value?.health || {}
  const checked = h.checked_at
    ? t('settings.cookiesChecked', {
        when: cookiesRelativeTime(h.checked_at),
      })
    : ''
  const states = {
    valid: {
      badgeClass: 'badge-soft',
      key: 'cookiesStateValid',
    },
    signed_out: {
      badgeClass: 'bg-error/10 text-error',
      key: 'cookiesStateSignedOut',
    },
    no_account: {
      badgeClass: 'bg-base-200 text-base-content/70',
      key: 'cookiesStateNoAccount',
    },
    error: {
      badgeClass: 'bg-warning/10 text-warning',
      key: 'cookiesStateError',
    },
  }
  const s = states[h.state] || {
    badgeClass: 'bg-base-200 text-base-content/70',
    key: 'cookiesStateUnknown',
  }
  const parts = [checked]
  if (h.state === 'error' && h.message) parts.push(h.message)
  if (h.bot_check_at) {
    parts.push(
      t('settings.cookiesBotCheck', {
        when: cookiesRelativeTime(h.bot_check_at),
      })
    )
  }
  return {
    badgeClass: s.badgeClass,
    label: t(`settings.${s.key}`),
    detail: parts.filter(Boolean).join(' · '),
  }
})

// Top badge mirrors health so a dead session is never labeled "Connected".
const cookiesHeaderBadge = computed(() => {
  if (!cookiesStatus.value?.configured) {
    return { badgeClass: 'badge-soft', label: t('settings.cookiesOn') }
  }
  return {
    badgeClass: cookiesHealth.value.badgeClass,
    label: cookiesHealth.value.label,
  }
})

async function onCookiesPick(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (!file) return
  await cookies.upload(file)
}

function cookiesBrowserLabel(browser) {
  const name = String(browser || '').trim()
  if (!name) return ''
  return name.charAt(0).toUpperCase() + name.slice(1)
}

async function onCookiesImport(browser) {
  await cookies.importFromBrowser(browser)
}

async function onCookiesSignInCopy() {
  const text = t('settings.cookiesSignInCommand')
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    // Clipboard may be blocked; the command stays visible to copy manually.
  }
}

async function onCookiesYouTubeSignIn() {
  await cookies.signInWithYouTube()
}

async function onCookiesRemove() {
  if (!window.confirm(t('settings.cookiesDeleteTitle'))) return
  await cookies.remove()
}

function logKindLabel(kind) {
  if (kind === 'artist_image') return t('metadata.artistImages')
  if (kind === 'metadata') return t('metadata.title')
  return kind
}

async function loadRepairLog() {
  repairLogLoading.value = true
  repairLogError.value = ''
  try {
    const res = await API.getRepairLog(50)
    repairLog.value = res.data || []
  } catch (err) {
    repairLogError.value =
      err?.response?.data?.detail || t('settings.logsError')
  } finally {
    repairLogLoading.value = false
  }
}

async function loadUpdateStatus(refresh = false) {
  if (!refresh && !updateStatus.value) {
    const cached = getCachedUpdateStatus()
    if (cached) updateStatus.value = cached
  }

  helpLoading.value = true
  helpError.value = ''
  try {
    updateStatus.value = await checkDowntifyVersion({ refresh })
    if (updateStatus.value?.error && !updateStatus.value?.latest_version) {
      helpError.value = updateStatus.value.error
    }
  } catch (err) {
    helpError.value =
      err?.response?.data?.detail ||
      err?.message ||
      t('settings.updateCheckError')
  } finally {
    helpLoading.value = false
  }
}

async function runNativeApkUpdate() {
  try {
    let downloadUrl = updateStatus.value?.apk_download_url
    if (!downloadUrl && updateStatus.value?.update_available) {
      helpLoading.value = true
      try {
        updateStatus.value = await checkDowntifyVersion({ refresh: true })
        downloadUrl = updateStatus.value?.apk_download_url
      } catch (err) {
        markUpdateFailed(
          err?.response?.data?.detail ||
            err?.message ||
            t('settings.updateCheckError')
        )
        return
      } finally {
        helpLoading.value = false
      }
    }

    if (!downloadUrl) {
      markUpdateFailed(t('settings.updateError'))
      return
    }

    updateWaiting.value = true
    await installApkUpdate(downloadUrl)
    updateResult.value = {
      success: true,
      mode: 'apk',
      message: t('settings.updateApkInstallerOpened'),
    }
  } catch (err) {
    markUpdateFailed(err?.message || t('settings.updateError'))
  } finally {
    updateWaiting.value = false
    updateRunning.value = false
  }
}

async function runUpdate() {
  clearUpdateTimers()
  resetUpdateFeedback()
  updateWaiting.value = false
  updateRunning.value = true
  helpError.value = ''

  if (usesApkUpdateFlow()) {
    await runNativeApkUpdate()
    return
  }

  try {
    const res = await API.updateApp()
    const data = res.data || {}
    updateResult.value = data
    if (data.current_version) updateStatus.value = data

    if (data.mode === 'noop') {
      return
    }

    if (!data.success) {
      markUpdateFailed(data.message || t('settings.updateError'))
      return
    }

    if (data.restart_scheduled) {
      updateWaiting.value = true
      waitForUpdatedApp(data.latest_version)
      return
    }

    if (data.requires_manual) {
      markUpdateFailed(data.message || t('settings.updateFailed'))
    }
  } catch (err) {
    markUpdateFailed(err?.response?.data?.detail || t('settings.updateError'))
  } finally {
    if (!updateWaiting.value) {
      updateRunning.value = false
    }
  }
}

function waitForUpdatedApp(expectedVersion, attempts = 0) {
  if (usesApkUpdateFlow()) return

  const maxAttempts = 60
  if (attempts >= maxAttempts) {
    markUpdateFailed(t('settings.updateWaitTimeout'))
    return
  }
  API.getAppVersion()
    .then((response) => {
      const version = String(response.data || '').trim()
      if (version && (!expectedVersion || version === expectedVersion)) {
        updateWaiting.value = false
        updateRunning.value = false
        updateCompleted.value = true
        updateStatus.value = {
          ...(updateStatus.value || {}),
          current_version: version,
          latest_version: version,
          connected_server_version: version,
          version_mismatch: false,
          update_available: false,
          needs_apk_update: false,
          needs_server_update: false,
        }
        return
      }
      updateCompletionTimer = setTimeout(
        () => waitForUpdatedApp(expectedVersion, attempts + 1),
        1500
      )
    })
    .catch(() => {
      updateCompletionTimer = setTimeout(
        () => waitForUpdatedApp(expectedVersion, attempts + 1),
        1500
      )
    })
}

function refreshPage() {
  window.location.reload()
}

async function selectLocalDestination() {
  if (isLocal.value && localFolderName.value) return

  folderPickerError.value = ''
  try {
    await activateLocalDestination()
  } catch (err) {
    if (err?.name === 'AbortError') return
    if (
      ['insecure', 'browser', 'unsupported', 'unavailable'].includes(
        err?.message
      )
    ) {
      folderPickerError.value = localFolderErrorMessage(err.message)
      return
    }
    folderPickerError.value = err?.message || t('settings.localFolderError')
  }
}

async function changeLocalFolder() {
  folderPickerError.value = ''
  try {
    await pickLocalFolder()
    setDestination('local')
  } catch (err) {
    if (err?.name === 'AbortError') return
    if (
      ['insecure', 'browser', 'unsupported', 'unavailable'].includes(
        err?.message
      )
    ) {
      folderPickerError.value = localFolderErrorMessage(err.message)
      return
    }
    folderPickerError.value = err?.message || t('settings.localFolderError')
  }
}

async function onJellyfinConfigChange() {
  const url = sm.settings.value.jellyfin_url?.trim()
  const apiKey = sm.settings.value.jellyfin_api_key?.trim()

  console.log('Jellyfin config changed:', {
    url: url ? '***' : '',
    hasApiKey: !!apiKey,
  })

  jellyfinLibraryError.value = ''
  jellyfinLibraries.value = []

  if (!url || !apiKey) {
    console.log('Missing Jellyfin URL or API key')
    return
  }

  jellyfinLibraryLoading.value = true
  try {
    console.log('Fetching Jellyfin libraries from:', url)
    const response = await API.getJellyfinLibraries(url, apiKey)
    console.log('Jellyfin libraries response:', response)

    if (response.status === 200 && response.data.success) {
      jellyfinLibraries.value = uniqueLibrariesByName(response.data.libraries)
      console.log('Successfully loaded libraries:', jellyfinLibraries.value)
      console.log('Libraries count:', jellyfinLibraries.value.length)
      console.log(
        'Library names:',
        jellyfinLibraries.value.map((lib) => `${lib.name} (id: ${lib.id})`)
      )
      console.log(
        'Library normalized keys:',
        jellyfinLibraries.value.map((lib) =>
          normalizedJellyfinLibraryName(lib.name)
        )
      )
      console.log(
        'Displayed library names:',
        uniqueJellyfinLibraries.value.map(
          (lib) => `${lib.name} (id: ${lib.id})`
        )
      )

      if (jellyfinLibraries.value.length === 0) {
        jellyfinLibraryError.value = t('settings.jellyfinNoLibraries')
      }
    } else {
      jellyfinLibraryError.value =
        t('settings.jellyfinLibraryError') + ': Invalid response'
    }
  } catch (err) {
    console.error('Failed to fetch Jellyfin libraries:', err)
    const errorDetail =
      err.response?.data?.detail || err.message || 'Unknown error'
    jellyfinLibraryError.value = `${t(
      'settings.jellyfinLibraryError'
    )}: ${errorDetail}`
  } finally {
    jellyfinLibraryLoading.value = false
  }
}

async function snapshotThenReload(mutate) {
  await API.snapshotProfile().catch(() => {})
  await mutate?.()
  if (isCapacitorNative()) {
    API.reconnectBackend()
    window.location.reload()
    return
  }
  window.location.reload()
}

function selectConnectionMode(mode) {
  const normalized = mode === 'server' ? 'server' : 'device'
  if (connectionMode.value === normalized) return
  void snapshotThenReload(async () => {
    connectionMode.value = normalized
    setConnectionMode(normalized)
    // Persist Local/Server to native Auto prefs before reload, otherwise Auto
    // can keep browsing the previous library source.
    try {
      const { autoLibrarySourcePayload } = await import(
        '../model/autoLibraryBridge.js'
      )
      const { Capacitor, registerPlugin } = await import('@capacitor/core')
      if (Capacitor.isNativePlatform()) {
        const AutoBridge = registerPlugin('AutoBridge')
        await AutoBridge.syncLibrarySource(autoLibrarySourcePayload())
      }
    } catch {
      // Web preview / plugin not ready.
    }
  })
}

async function testJellyfinApi() {
  const url = sm.settings.value.jellyfin_url?.trim()
  const apiKey = sm.settings.value.jellyfin_api_key?.trim()
  if (!url || !apiKey) return

  jellyfinTestLoading.value = true
  jellyfinTestMessage.value = ''
  jellyfinTestError.value = false
  try {
    const response = await API.getJellyfinLibraries(url, apiKey)
    if (response.status !== 200 || !response.data.success) {
      throw new Error(t('settings.jellyfinTestFailed'))
    }
    jellyfinLibraries.value = uniqueLibrariesByName(response.data.libraries)
    jellyfinLibraryError.value = jellyfinLibraries.value.length
      ? ''
      : t('settings.jellyfinNoLibraries')
    jellyfinTestMessage.value = t('settings.jellyfinTestSuccess')
  } catch (err) {
    jellyfinTestError.value = true
    const detail = err.response?.data?.detail || err.message
    jellyfinTestMessage.value = detail
      ? `${t('settings.jellyfinTestFailed')}: ${detail}`
      : t('settings.jellyfinTestFailed')
  } finally {
    jellyfinTestLoading.value = false
  }
}

watch(
  settingsTabs,
  (tabs) => {
    if (!tabs.some((item) => item.id === activeTab.value)) {
      activeTab.value = 'general'
    }
  },
  { immediate: true }
)

watch(activeTab, (newTab) => {
  if (newTab !== 'about') {
    closeAboutSection()
  }
  if (newTab === 'api' && canUseAdminPages.value) {
    const hasUrl = sm.settings.value.jellyfin_url?.trim()
    const hasApiKey = sm.settings.value.jellyfin_api_key?.trim()
    if (
      hasUrl &&
      hasApiKey &&
      jellyfinLibraries.value.length === 0 &&
      !jellyfinLibraryError.value
    ) {
      onJellyfinConfigChange()
    }
  }
  if (newTab === 'logs') {
    loadRepairLog()
  }
  if (newTab === 'help') {
    loadUpdateStatus()
  }
})

watch(
  () => route.query.tab,
  (tab) => {
    if (typeof tab === 'string') applySettingsTab(tab)
  },
  { immediate: true }
)
</script>
