<template>
  <div class="queue-view">
    <Navbar />
    <DownloadList />
  </div>
</template>

<script setup>
defineOptions({ name: 'Download' })
import { onMounted } from 'vue'
import Navbar from '/src/components/Navbar.vue'
import DownloadList from '/src/components/DownloadList.vue'

onMounted(() => window.scroll(0, 0))
</script>

<style scoped>
.queue-view {
  @apply flex min-h-0 flex-col overflow-hidden;
  height: var(--app-view-height);
  max-height: var(--app-view-height);
}
</style>
