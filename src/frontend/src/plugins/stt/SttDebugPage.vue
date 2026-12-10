<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { requestJson } from "../../api/client";
import type { SttFeedResponse } from "../../api/schemas";
import { appStore } from "../../stores/app";
const classId = computed(() => appStore.state.selectedClassId);
const feed = ref<SttFeedResponse>({ entries: [] });
const error = ref("");
let socket: WebSocket | undefined;
async function refresh() {
  if (!classId.value) {
    feed.value = { entries: [] };
    return;
  }
  try {
    feed.value = await requestJson<SttFeedResponse>(
      "GET",
      `/api/stt/${encodeURIComponent(classId.value)}`,
    );
    error.value = "";
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  }
}
function onMessage(event: MessageEvent<string>) {
  try {
    const value = JSON.parse(event.data) as { type?: string };
    if (value.type === "stt.updated") void refresh();
  } catch {
    /* Ignore malformed WebSocket frames. */
  }
}
watch(classId, () => void refresh());
onMounted(() => {
  void refresh();
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  socket = new WebSocket(`${protocol}//${location.host}/ws`);
  socket.addEventListener("message", onMessage);
});
onUnmounted(() => socket?.close());
</script>
<template>
  <main class="debug-page">
    <h1>STT 调试</h1>
    <button type="button" @click="refresh">刷新</button>
    <p v-if="error" role="alert">{{ error }}</p>
    <pre
      v-for="(entry, index) in feed.entries"
      :key="index"
    >{{ JSON.stringify(entry,null,2) }}</pre>
    <p v-if="!feed.entries.length">暂无转写．请选择课次并开始处理．</p>
  </main>
</template>
<style scoped>
.debug-page {
  padding: 1rem;
  overflow: auto;
}
pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  border-bottom: 1px solid var(--border-color, #ccc);
  padding: 0.5rem 0;
}
</style>
