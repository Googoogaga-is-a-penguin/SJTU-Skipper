<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { requestJson } from "../../api/client";
import type { AgentLogResponse } from "../../api/schemas";
import { appStore } from "../../stores/app";

const props = defineProps<{ classId?: string; phase?: string; stepId?: string }>();
const page = computed(() => appStore.activePage.value);
const classId = computed(() => props.classId ?? String(page.value?.props.classId ?? ""));
const phase = computed(() => props.phase ?? String(page.value?.props.phase ?? ""));
const stepId = computed(() => props.stepId ?? String(page.value?.props.stepId ?? ""));
const log = ref<AgentLogResponse>({ blocks: [], entries: [] });
const message = ref("");
const error = ref("");
const busy = ref(false);
let socket: WebSocket | undefined;
const canMessage = computed(() =>
  [...log.value.blocks, ...log.value.entries].some(
    (item) =>
      typeof item === "object" &&
      item !== null &&
      "can_message" in item &&
      item.can_message === true,
  ),
);
const lines = computed(() => [...log.value.blocks, ...log.value.entries]);
async function refresh() {
  if (!classId.value || !phase.value || !stepId.value) return;
  try {
    log.value = await requestJson<AgentLogResponse>(
      "GET",
      `/api/agent/logs/${encodeURIComponent(classId.value)}/${encodeURIComponent(phase.value)}/${encodeURIComponent(stepId.value)}`,
    );
    error.value = "";
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  }
}
async function sendMessage() {
  if (!canMessage.value || !message.value.trim() || busy.value) return;
  busy.value = true;
  try {
    await requestJson<unknown>(
      "POST",
      `/api/agent/logs/${encodeURIComponent(classId.value)}/${encodeURIComponent(phase.value)}/${encodeURIComponent(stepId.value)}/message`,
      { message: message.value.trim() },
    );
    message.value = "";
    await refresh();
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
function onMessage(event: MessageEvent<string>) {
  try {
    const value = JSON.parse(event.data) as {
      type?: string;
      payload?: { class_id?: string; phase?: string; step_id?: string };
    };
    if (
      value.type === "agent.log.updated" &&
      (!value.payload?.class_id || value.payload.class_id === classId.value) &&
      (!value.payload?.phase || value.payload.phase === phase.value) &&
      (!value.payload?.step_id || value.payload.step_id === stepId.value)
    )
      void refresh();
  } catch {
    /* Ignore malformed WebSocket frames. */
  }
}
watch([classId, phase, stepId], () => void refresh(), { immediate: true });
onMounted(() => {
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  socket = new WebSocket(`${protocol}//${location.host}/ws`);
  socket.addEventListener("message", onMessage);
});
onUnmounted(() => socket?.close());
</script>
<template>
  <main class="agent-log">
    <h1>Agent 日志</h1>
    <p>{{ classId }} · {{ phase }} · {{ stepId }}</p>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <section class="entries" aria-live="polite">
      <article v-for="(entry, index) in lines" :key="index">
        <pre>{{ typeof entry === 'string' ? entry : JSON.stringify(entry, null, 2) }}</pre>
      </article>
      <p v-if="!lines.length">暂无日志．请从任务队列打开 Agent 任务．</p>
    </section>
    <form v-if="canMessage" @submit.prevent="sendMessage">
      <label for="agent-message">发送消息</label>
      <textarea id="agent-message" v-model="message" required />
      <button type="submit" :disabled="busy || !message.trim()">发送</button>
    </form>
  </main>
</template>
<style scoped>
.agent-log {
  padding: 1rem;
  overflow: auto;
}
.entries {
  max-height: 65vh;
  overflow: auto;
}
.entries article {
  border-bottom: 1px solid var(--border-color, #ccc);
  padding: 0.5rem 0;
}
pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.agent-log form {
  display: grid;
  gap: 0.5rem;
  margin-top: 1rem;
}
.error {
  color: var(--color-danger, #b00020);
}
</style>
