<script setup lang="ts">
import { computed } from "vue";
import { pages } from "../core/pluginRegistry";
import { appStore } from "../stores/app";

const classId = computed(() => appStore.state.selectedClassId);
const classes = computed(() => appStore.state.bootstrap?.classes ?? []);
const theme = computed(() => appStore.state.themeMode);
function openPage(event: Event): void {
  const page = pages.find((item) => item.id === (event.target as HTMLSelectElement).value);
  if (page) appStore.openPage({ id: page.id, title: page.title, kind: page.id, props: {} });
}
</script>

<template>
  <header class="navbar">
    <strong class="brand">SJTU-Skipper</strong>
    <label class="class-picker">
      <span>课次</span>
      <select
        :value="classId"
        @change="appStore.selectClass(($event.target as HTMLSelectElement).value)"
      >
        <option value="">选择课次</option>
        <option v-for="item in classes" :key="item.class_id" :value="item.class_id">
          {{ item.title || item.class_id }}
        </option>
      </select>
    </label>
    <label class="page-picker">
      <span>页面</span>
      <select :value="appStore.state.activePageId" @change="openPage">
        <option value="">打开页面</option>
        <option v-for="page in pages" :key="page.id" :value="page.id">{{ page.title }}</option>
      </select>
    </label>
    <span class="spacer"></span>
    <label class="theme-picker">
      <span>主题</span>
      <select
        :value="theme"
        @change="
          appStore.setTheme(
            ($event.target as HTMLSelectElement).value as 'system' | 'light' | 'dark',
          )
        "
      >
        <option value="system">系统</option>
        <option value="light">浅色</option>
        <option value="dark">深色</option>
      </select>
    </label>
    <button type="button" aria-label="打开命令面板" @click="appStore.state.paletteOpen = true">
      命令
    </button>
  </header>
</template>

<style scoped>
.navbar {
  display: flex;
  align-items: center;
  gap: 14px;
  height: 54px;
  padding: 0 16px;
  border-bottom: 1px solid var(--border);
  background: var(--surface);
}
.brand {
  font-size: 15px;
  white-space: nowrap;
}
.class-picker,
.theme-picker,
.page-picker {
  display: flex;
  align-items: center;
  gap: 7px;
  color: var(--muted);
}
select,
button {
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 5px 8px;
  background: var(--surface);
  color: var(--fg);
}
.spacer {
  flex: 1;
}
</style>
