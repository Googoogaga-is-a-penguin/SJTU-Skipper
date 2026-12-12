<script setup lang="ts">
import { onMounted, onUnmounted, ref } from "vue";
import { mountEnabledPlugins, pages, tabs } from "./core/pluginRegistry";
import { appStore } from "./stores/app";
import CommandPalette from "./components/CommandPalette.vue";
import SplitWorkspace from "./components/SplitWorkspace.vue";
import ToastBanner from "./components/ToastBanner.vue";

const ready = ref(false);
const startupError = ref("");
function onKeydown(event: KeyboardEvent): void {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "p") {
    event.preventDefault();
    appStore.state.paletteOpen = !appStore.state.paletteOpen;
  }
}
onUnmounted(() => {
  window.removeEventListener("keydown", onKeydown);
  appStore.disconnectWebSocket();
  appStore.disposeNavigation();
});
async function initialize(): Promise<void> {
  startupError.value = "";
  try {
    const boot = await appStore.loadBootstrap();
    await mountEnabledPlugins(Array.from(new Set(["scheduler", ...(boot.plugins ?? [])])));
    appStore.initializeNavigation([...pages, ...tabs].map((page) => page.id));
    appStore.connectWebSocket();
    ready.value = true;
  } catch (error) {
    startupError.value = error instanceof Error ? error.message : String(error);
  }
}
onMounted(() => {
  window.addEventListener("keydown", onKeydown);
  appStore.initializeTheme();
  void initialize();
});
</script>

<template>
  <SplitWorkspace v-if="ready" />
  <div v-else-if="startupError" class="loading" role="alert">
    <p>启动失败：{{ startupError }}</p>
    <button type="button" @click="initialize">重新加载</button>
  </div>
  <div v-else class="loading">正在加载…</div>
  <CommandPalette />
  <ToastBanner />
</template>

<style scoped>
.loading {
  display: grid;
  min-height: 100vh;
  place-items: center;
  color: var(--muted);
}
</style>
