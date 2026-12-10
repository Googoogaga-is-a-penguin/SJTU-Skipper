<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { requestJson } from "../../api/client";
import type { VlmFeedResponse } from "../../api/schemas";
import { appStore } from "../../stores/app";
const classId = computed(() => appStore.state.selectedClassId);
const feed = ref<VlmFeedResponse>({ entries: [] });
const error = ref("");
let socket: WebSocket | undefined;
async function refresh() {
  if (!classId.value) {
    feed.value = { entries: [] };
    return;
  }
  try {
    feed.value = await requestJson<VlmFeedResponse>(
      "GET",
      `/api/vlm/${encodeURIComponent(classId.value)}`,
    );
    error.value = "";
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  }
}
function onMessage(event: MessageEvent<string>) {
  try {
    const value = JSON.parse(event.data) as { type?: string };
    if (value.type === "vlm.updated") void refresh();
  } catch {
    /* Ignore malformed WebSocket frames. */
  }
}
function imageUrl(entry: unknown): string | null {
  if (typeof entry !== "object" || entry === null) return null;
  const value = entry as Record<string, unknown>;
  const file = value.image_path ?? value.image ?? value.path;
  const phase = value.phase;
  const step = value.step_id;
  if (
    typeof file !== "string" ||
    !file ||
    file.startsWith("/") ||
    file.split("/").some((part) => part === "..")
  )
    return null;
  if (typeof phase !== "string" || !phase) return null;
  const query = typeof step === "string" && step ? `?step_id=${encodeURIComponent(step)}` : "";
  return `/api/files/${encodeURIComponent(classId.value)}/${encodeURIComponent(phase)}/${file.split("/").map(encodeURIComponent).join("/")}${query}`;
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
    <h1>VLM 调试</h1>
    <button type="button" @click="refresh">刷新</button>
    <p v-if="error" role="alert">{{ error }}</p>
    <article v-for="(entry, index) in feed.entries" :key="index">
      <img v-if="imageUrl(entry)" :src="imageUrl(entry) ?? undefined" alt="VLM 识别图像预览">
      <pre>{{ JSON.stringify(entry,null,2) }}</pre>
    </article>
    <p v-if="!feed.entries.length">暂无板书识别结果．请选择课次并开始处理．</p>
  </main>
</template>
<style scoped>
.debug-page {
  padding: 1rem;
  overflow: auto;
}
article {
  border-bottom: 1px solid var(--border-color, #ccc);
  padding: 0.75rem 0;
}
img {
  display: block;
  max-width: 100%;
  max-height: 28rem;
  object-fit: contain;
}
pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
