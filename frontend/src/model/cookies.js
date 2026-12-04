import { computed, ref } from 'vue'

import API from '/src/model/api'

// Shape mirrors CookiesStore.status() in downtify/cookies.py.
const status = ref({
  configured: false,
  source: null,
  locked: false,
  replaceable: true,
  path: null,
  size: null,
  updated_at: null,
  // Last keep-alive result (downtify/cookie_refresh.py).
  health: { state: 'unknown' },
  browser_import: { available: false, browsers: [] },
  youtube_signin: { available: false, browser: null, display: false },
})

const loading = ref(false)
const busy = ref(false)
const checking = ref(false)
const importing = ref(false)
const signingIn = ref(false)
const error = ref('')
const warnings = ref([])

const canWrite = computed(() => {
  if (status.value.locked) return Boolean(status.value.replaceable)
  return true
})

const importBrowsers = computed(() => {
  const list = status.value.browser_import?.browsers
  return Array.isArray(list) ? list : []
})

const browserImportAvailable = computed(
  () =>
    Boolean(status.value.browser_import?.available) &&
    importBrowsers.value.length > 0 &&
    canWrite.value
)

const youtubeSignInAvailable = computed(
  () => Boolean(status.value.youtube_signin?.available) && canWrite.value
)

function detailOf(err, fallback) {
  return err?.response?.data?.detail || fallback
}

async function refresh() {
  loading.value = true
  error.value = ''
  try {
    const res = await API.getCookiesStatus()
    status.value = {
      replaceable: true,
      browser_import: { available: false, browsers: [] },
      ...res.data,
    }
  } catch (err) {
    error.value = detailOf(err, 'Could not load the cookie status.')
  } finally {
    loading.value = false
  }
}

async function upload(file) {
  busy.value = true
  error.value = ''
  warnings.value = []
  try {
    const res = await API.uploadCookies(file)
    const { warnings: uploadWarnings, ...rest } = res.data
    status.value = {
      replaceable: true,
      browser_import: status.value.browser_import,
      ...rest,
    }
    warnings.value = uploadWarnings || []
    // The server checks the new file in the background; pick it up.
    setTimeout(refresh, 5000)
    return true
  } catch (err) {
    error.value = detailOf(err, 'Could not upload the file.')
    return false
  } finally {
    busy.value = false
  }
}

async function importFromBrowser(browser) {
  importing.value = true
  error.value = ''
  warnings.value = []
  try {
    const res = await API.importCookiesFromBrowser(browser)
    const { warnings: importWarnings, ...rest } = res.data
    status.value = {
      replaceable: true,
      browser_import: status.value.browser_import,
      ...rest,
    }
    warnings.value = importWarnings || []
    setTimeout(refresh, 5000)
    return true
  } catch (err) {
    error.value = detailOf(err, 'Could not import cookies from that browser.')
    return false
  } finally {
    importing.value = false
  }
}

async function signInWithYouTube() {
  signingIn.value = true
  error.value = ''
  warnings.value = []
  try {
    const res = await API.youtubeSignIn()
    const { warnings: signInWarnings, ...rest } = res.data
    status.value = {
      replaceable: true,
      browser_import: status.value.browser_import,
      youtube_signin: status.value.youtube_signin,
      ...rest,
    }
    warnings.value = signInWarnings || []
    setTimeout(refresh, 5000)
    return true
  } catch (err) {
    error.value = detailOf(
      err,
      'Could not complete YouTube sign-in. Keep the browser window open and finish signing in.'
    )
    return false
  } finally {
    signingIn.value = false
  }
}

async function remove() {
  busy.value = true
  error.value = ''
  warnings.value = []
  try {
    const res = await API.deleteCookies()
    const { deleted: _deleted, ...rest } = res.data
    status.value = {
      replaceable: true,
      browser_import: status.value.browser_import,
      ...rest,
    }
    return true
  } catch (err) {
    error.value = detailOf(err, 'Could not delete the file.')
    return false
  } finally {
    busy.value = false
  }
}

async function check() {
  checking.value = true
  error.value = ''
  try {
    const res = await API.checkCookies()
    status.value = {
      replaceable: true,
      browser_import: status.value.browser_import,
      ...res.data,
    }
  } catch (err) {
    error.value = detailOf(err, 'Could not check the cookies.')
  } finally {
    checking.value = false
  }
}

export function useCookiesManager() {
  return {
    status,
    loading,
    busy,
    checking,
    importing,
    signingIn,
    error,
    warnings,
    canWrite,
    importBrowsers,
    browserImportAvailable,
    youtubeSignInAvailable,
    refresh,
    upload,
    importFromBrowser,
    signInWithYouTube,
    remove,
    check,
  }
}
