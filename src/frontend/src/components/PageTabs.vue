<script setup lang="ts">
import { appStore } from "../stores/app";
</script>

<template>
  <div
    v-if="appStore.state.openPages.length"
    class="page-tabs"
    role="tablist"
    aria-label="打开页面"
  >
    <div
      v-for="page in appStore.state.openPages"
      :key="page.id"
      class="page-tab"
      :class="{ active: page.id === appStore.state.activePageId }"
    >
      <button
        type="button"
        role="tab"
        :aria-selected="page.id === appStore.state.activePageId"
        @click="appStore.state.activePageId = page.id"
      >
        {{ page.title }}
      </button>
      <button type="button" aria-label="关闭页面" @click="appStore.closePage(page.id)">×</button>
    </div>
  </div>
</template>

<style scoped>
.page-tabs {
  display: flex;
  overflow: auto;
  border-bottom: 1px solid var(--border);
  background: var(--surface-subtle);
}
.page-tab {
  display: flex;
  align-items: center;
  border-right: 1px solid var(--border);
}
.page-tab.active {
  background: var(--surface);
}
button {
  border: 0;
  padding: 7px 10px;
  background: transparent;
  cursor: pointer;
  white-space: nowrap;
}
.page-tab button:last-child {
  padding-inline: 7px;
  color: var(--muted);
}
</style>
