<template>
  <div ref="rootRef" class="relative min-w-0" :class="rootClass">
    <input
      :id="inputId"
      ref="inputRef"
      :value="modelValue"
      type="text"
      :inputmode="inputmode"
      :enterkeyhint="enterkeyhint"
      :autocomplete="autocomplete"
      :autocapitalize="autocapitalize"
      :autocorrect="autocorrect"
      :spellcheck="spellcheck"
      :placeholder="placeholder"
      :aria-label="ariaLabel || placeholder"
      :disabled="disabled"
      class="input-modern w-full"
      :class="[sizeClasses.input, sizeClasses.inputPad]"
      :aria-expanded="showRecent && popupOpen ? 'true' : undefined"
      :aria-controls="showRecent ? recentListId : undefined"
      @input="onInput"
      @keydown="onKeydown"
      @keyup.enter="onEnter"
      @focus="onFocus"
      @blur="onBlur"
    />
    <button
      type="button"
      class="absolute right-1.5 top-1/2 inline-flex -translate-y-1/2 items-center justify-center rounded-full shadow-glow-sm transition hover:scale-105 active:scale-95 disabled:opacity-60"
      :class="[
        sizeClasses.action,
        showClear
          ? 'border-2 border-error bg-base-100/85 text-error hover:bg-base-100'
          : 'bg-primary text-primary-content',
      ]"
      :disabled="disabled || (!hasText && submitDisabled)"
      :aria-label="
        showClear ? t('library.clearSearch') : submitAriaLabel || undefined
      "
      @pointerdown="onActionPointerDown"
      @click="onAction"
    >
      <span
        v-if="submitLoading"
        class="loading loading-spinner"
        :class="sizeClasses.spinner"
      />
      <Icon v-else-if="showClear" icon="clarity:times-line" class="h-4 w-4" />
      <Icon
        v-else-if="submitIcon === 'download'"
        icon="clarity:download-line"
        class="h-4 w-4"
      />
      <Icon v-else icon="clarity:search-line" class="h-4 w-4" />
    </button>

    <div
      v-if="showRecent && popupOpen && recentItems.length"
      :id="recentListId"
      class="absolute left-0 right-0 top-full z-40 mt-2 overflow-hidden rounded-2xl border border-white/10 bg-base-100 p-2 shadow-xl"
      role="listbox"
      :aria-label="t('search.recentTitle')"
      @mousedown.prevent
    >
      <div class="mb-1 flex items-center justify-between gap-2 px-2 py-1">
        <p
          class="text-[11px] font-semibold uppercase tracking-wider text-base-content/40"
        >
          {{ t('search.recentTitle') }}
        </p>
        <button
          type="button"
          class="rounded-lg px-2 py-1 text-[11px] font-medium text-base-content/50 transition hover:bg-white/5 hover:text-base-content"
          @click="onClearRecent"
        >
          {{ t('search.clearRecent') }}
        </button>
      </div>
      <ul class="space-y-0.5">
        <li
          v-for="item in recentItems"
          :key="item.query"
          class="flex items-center gap-1"
        >
          <button
            type="button"
            class="flex min-w-0 flex-1 items-center gap-3 rounded-xl px-2 py-2 text-left transition hover:bg-white/5"
            role="option"
            @click="onSelectRecent(item)"
          >
            <span
              class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary"
            >
              <Icon :icon="iconForType(item.type)" class="h-4 w-4" />
            </span>
            <span class="min-w-0 flex-1">
              <span class="block truncate text-sm font-semibold">
                {{ item.label }}
              </span>
              <span class="block truncate text-[11px] text-base-content/45">
                {{ typeLabel(item.type) }}
              </span>
            </span>
          </button>
          <button
            type="button"
            class="mr-1 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-base-content/35 transition hover:bg-white/5 hover:text-base-content/70"
            :aria-label="t('search.removeRecent')"
            @click="onRemoveRecent(item)"
          >
            <Icon icon="clarity:times-line" class="h-3.5 w-3.5" />
          </button>
        </li>
      </ul>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Icon } from '@iconify/vue'
import { useI18n } from '/src/i18n'
import {
  FIELD_VISIBILITY_RETRY_DELAYS_MS,
  isFieldHiddenByKeyboard,
  shouldTrackFieldVisibility,
} from '/src/model/searchFieldVisibility'
import {
  clearRecentSearches,
  getRecentSearches,
  removeRecentSearch,
} from '/src/model/searchHistory'

const props = defineProps({
  modelValue: {
    type: String,
    default: '',
  },
  placeholder: {
    type: String,
    default: '',
  },
  ariaLabel: {
    type: String,
    default: '',
  },
  inputId: {
    type: String,
    default: '',
  },
  size: {
    type: String,
    default: 'standard',
    validator: (value) => ['large', 'standard', 'compact'].includes(value),
  },
  rootClass: {
    type: String,
    default: '',
  },
  inputmode: {
    type: String,
    default: 'text',
  },
  enterkeyhint: {
    type: String,
    default: 'search',
  },
  autocomplete: {
    type: String,
    default: 'off',
  },
  autocapitalize: {
    type: String,
    default: 'off',
  },
  autocorrect: {
    type: String,
    default: 'off',
  },
  spellcheck: {
    type: [Boolean, String],
    default: false,
  },
  disabled: {
    type: Boolean,
    default: false,
  },
  submitDisabled: {
    type: Boolean,
    default: false,
  },
  submitLoading: {
    type: Boolean,
    default: false,
  },
  submitIcon: {
    type: String,
    default: 'search',
    validator: (value) => ['search', 'download'].includes(value),
  },
  submitAriaLabel: {
    type: String,
    default: '',
  },
  // When true, keep the field scrolled above the on-screen keyboard on focus.
  // Used by the full-screen Home hero, whose centered layout would otherwise
  // leave the field hidden behind the keyboard on mobile/APK.
  keepVisibleOnFocus: {
    type: Boolean,
    default: false,
  },
  showRecent: {
    type: Boolean,
    default: false,
  },
})

const emit = defineEmits([
  'update:modelValue',
  'submit',
  'clear',
  'select-recent',
])

const { t } = useI18n()
const rootRef = ref(null)
const inputRef = ref(null)
const popupOpen = ref(false)
const recentItems = ref([])
const recentListId = `search-recent-${Math.random().toString(36).slice(2, 9)}`
const retryTimers = []
let viewportResizeCleanup = null
let blurCloseTimer = 0
let outsideClickCleanup = null

const hasText = computed(() => Boolean(String(props.modelValue || '').trim()))
const showClear = computed(() => hasText.value && !props.submitLoading)

const sizeClasses = computed(() => {
  if (props.size === 'large') {
    return {
      input: 'h-14 text-base',
      inputPad: 'pr-14',
      action: 'h-11 w-11',
      spinner: 'loading-sm',
    }
  }
  if (props.size === 'compact') {
    return {
      input: 'h-11 text-sm',
      inputPad: 'pr-14',
      action: 'h-9 w-9',
      spinner: 'loading-xs',
    }
  }
  return {
    input: 'h-12 text-sm',
    inputPad: 'pr-14',
    action: 'h-9 w-9',
    spinner: 'loading-xs',
  }
})

function iconForType(type) {
  if (type === 'artist') return 'clarity:user-line'
  if (type === 'album') return 'clarity:album-line'
  if (type === 'track') return 'clarity:music-note-line'
  if (type === 'playlist') return 'clarity:list-line'
  return 'clarity:search-line'
}

function typeLabel(type) {
  if (type === 'artist') return t('search.artistType')
  if (type === 'album') return t('search.albumType')
  if (type === 'track') return t('search.trackType')
  if (type === 'playlist') return t('search.playlistType')
  return t('search.recentQuery')
}

function refreshRecentItems() {
  recentItems.value = props.showRecent ? getRecentSearches() : []
}

function openRecentPopup() {
  if (!props.showRecent) return
  refreshRecentItems()
  if (!recentItems.value.length) {
    popupOpen.value = false
    return
  }
  // Show on focus even when the field already has the current query — users
  // clicking the bar expect the recent list. Hide as soon as they type a
  // different value (handled in onInput).
  popupOpen.value = true
  bindOutsideClick()
}

function closeRecentPopup() {
  popupOpen.value = false
  unbindOutsideClick()
  if (blurCloseTimer) {
    window.clearTimeout(blurCloseTimer)
    blurCloseTimer = 0
  }
}

function bindOutsideClick() {
  if (typeof document === 'undefined' || outsideClickCleanup) return
  const onPointerDown = (event) => {
    const root = rootRef.value
    if (!root || root.contains(event.target)) return
    closeRecentPopup()
  }
  document.addEventListener('pointerdown', onPointerDown)
  outsideClickCleanup = () => {
    document.removeEventListener('pointerdown', onPointerDown)
    outsideClickCleanup = null
  }
}

function unbindOutsideClick() {
  if (outsideClickCleanup) outsideClickCleanup()
}

function onInput(event) {
  const value = event.target.value
  emit('update:modelValue', value)
  if (props.showRecent) {
    // Hide once the user starts typing a new query.
    closeRecentPopup()
  }
}

function dismissKeyboard() {
  const input = inputRef.value
  if (input) {
    input.blur()
  }
  const active = document.activeElement
  if (active instanceof HTMLElement && active !== document.body) {
    active.blur()
  }
}

function clear() {
  emit('update:modelValue', '')
  emit('clear')
  dismissKeyboard()
  // After clearing, re-open recent searches if any remain.
  if (props.showRecent) {
    window.setTimeout(openRecentPopup, 0)
  }
}

function onActionPointerDown(event) {
  if (!showClear.value || props.submitLoading) return
  event.preventDefault()
}

function onAction() {
  if (props.submitLoading) return
  if (hasText.value) {
    clear()
    return
  }
  emit('submit')
}

function onEnter() {
  if (hasText.value && props.submitDisabled) return
  closeRecentPopup()
  emit('submit')
}

function onKeydown(event) {
  if (event.key === 'Escape' && popupOpen.value) {
    event.preventDefault()
    closeRecentPopup()
  }
}

function onSelectRecent(item) {
  const query = String(item?.query || '').trim()
  if (!query) return
  emit('update:modelValue', query)
  closeRecentPopup()
  emit('select-recent', item)
}

function onRemoveRecent(item) {
  recentItems.value = removeRecentSearch(item?.query)
  if (!recentItems.value.length) closeRecentPopup()
}

function onClearRecent() {
  recentItems.value = clearRecentSearches()
  closeRecentPopup()
}

function ensureFieldVisible() {
  const input = inputRef.value
  if (!input || !input.isConnected) return

  const viewport = typeof window !== 'undefined' ? window.visualViewport : null
  let hidden = true
  if (viewport) {
    const rect = input.getBoundingClientRect()
    hidden = isFieldHiddenByKeyboard({
      fieldTop: rect.top,
      fieldBottom: rect.bottom,
      viewportOffsetTop: viewport.offsetTop,
      viewportHeight: viewport.height,
      margin: 16,
    })
  }
  if (!hidden) return

  try {
    input.scrollIntoView({ block: 'center' })
  } catch {
    input.scrollIntoView()
  }
}

function clearVisibilityWatchers() {
  while (retryTimers.length) {
    window.clearTimeout(retryTimers.pop())
  }
  if (viewportResizeCleanup) {
    viewportResizeCleanup()
    viewportResizeCleanup = null
  }
}

function onFocus() {
  if (typeof window === 'undefined') return

  if (props.showRecent) {
    if (blurCloseTimer) {
      window.clearTimeout(blurCloseTimer)
      blurCloseTimer = 0
    }
    openRecentPopup()
  }

  if (
    !shouldTrackFieldVisibility({
      enabled: props.keepVisibleOnFocus,
      viewportWidth: window.innerWidth,
    })
  ) {
    return
  }

  clearVisibilityWatchers()

  // The keyboard and (on Android) the viewport resize asynchronously, so react
  // to the visualViewport resize when available and fall back to timed passes.
  const viewport = window.visualViewport
  if (viewport) {
    const onResize = () => ensureFieldVisible()
    viewport.addEventListener('resize', onResize)
    viewportResizeCleanup = () =>
      viewport.removeEventListener('resize', onResize)
  }
  for (const delay of FIELD_VISIBILITY_RETRY_DELAYS_MS) {
    retryTimers.push(window.setTimeout(ensureFieldVisible, delay))
  }
}

function onBlur() {
  clearVisibilityWatchers()
  if (!props.showRecent) return
  // Delay so a click on a recent row (mousedown.prevent + click) can fire first.
  blurCloseTimer = window.setTimeout(() => {
    closeRecentPopup()
  }, 150)
}

watch(
  () => props.showRecent,
  (enabled) => {
    if (!enabled) closeRecentPopup()
  }
)

onBeforeUnmount(() => {
  clearVisibilityWatchers()
  closeRecentPopup()
})

function focus(options) {
  inputRef.value?.focus(options)
}

defineExpose({ focus, inputRef, refreshRecentItems })
</script>
