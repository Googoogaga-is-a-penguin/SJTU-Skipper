<script setup lang="ts">
import { computed, ref } from "vue";
import { pages, tabs } from "../core/pluginRegistry";
import AppNavbar from "./AppNavbar.vue";
import PageTabs from "./PageTabs.vue";
import TabSidebar from "./TabSidebar.vue";
import { appStore } from "../stores/app";

const leftTabId = ref("");
const rightTabId = ref("");
const mainTabs = computed(() => tabs.filter((tab) => tab.side === "right"));
const selectedTab = computed(
  () => tabs.find((tab) => tab.id === rightTabId.value) ?? mainTabs.value[0],
);
const activePage = computed(() => appStore.activePage.value);
const activePageComponent = computed(() => {
  const kind = activePage.value?.kind;
  return (pages.find((page) => page.id === kind) ?? tabs.find((tab) => tab.id === kind))?.component;
});
</script>

<template>
  <div class="workspace">
    <AppNavbar />
    <div class="body">
      <TabSidebar side="left" :active-id="leftTabId" @select="leftTabId = $event" />
      <aside class="left-panel">
        <component :is="tabs.find((tab) => tab.id === leftTabId)?.component" v-if="leftTabId" />
      </aside>
      <main class="main-panel">
        <PageTabs />
        <component v-if="activePageComponent" :is="activePageComponent" />
        <component v-else-if="!activePage && selectedTab?.component" :is="selectedTab.component" />
        <div v-else class="empty">选择一个功能页面</div>
      </main>
      <TabSidebar side="right" :active-id="rightTabId" @select="rightTabId = $event" />
    </div>
  </div>
</template>

<style scoped>
.workspace {
  display: flex;
  flex-direction: column;
  height: 100vh;
  min-height: 0;
}
.body {
  display: flex;
  flex: 1;
  min-height: 0;
}
.left-panel {
  width: 250px;
  min-width: 180px;
  overflow: auto;
  border-right: 1px solid var(--border);
}
.main-panel {
  display: flex;
  flex: 1;
  min-width: 0;
  flex-direction: column;
  overflow: auto;
}
.empty {
  margin: auto;
  color: var(--muted);
}
</style>
