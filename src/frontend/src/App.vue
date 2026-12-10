<script setup lang="ts">
import { onMounted, ref } from "vue";
import { mountEnabledPlugins } from "./core/pluginRegistry";
import { appStore } from "./stores/app";
import CommandPalette from "./components/CommandPalette.vue";
import SplitWorkspace from "./components/SplitWorkspace.vue";
import ToastBanner from "./components/ToastBanner.vue";

const ready = ref(false);
onMounted(async () => {
  appStore.initializeTheme();
  try {
    const boot = await appStore.loadBootstrap();
    const pluginIds = Array.from(new Set(["scheduler", ...(boot.plugins ?? [])]));
    await mountEnabledPlugins(pluginIds);
    appStore.connectWebSocket();
  } catch (error) {
    appStore.toast(error instanceof Error ? error.message : String(error), "error");
    await mountEnabledPlugins(["scheduler"]);
  }
  ready.value = true;
});
</script>

<template>
  <SplitWorkspace v-if="ready" />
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
