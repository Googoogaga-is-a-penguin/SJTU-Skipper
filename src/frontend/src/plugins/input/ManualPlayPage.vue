<script setup lang="ts">
import { ref } from "vue";
import type { ManualSourceRequest } from "../../api/schemas";
import { requestJson } from "../../api/client";
import VideoPlayer from "../../components/VideoPlayer.vue";
const title = ref("");
const source = ref("");
const kind = ref<"recording" | "live">("recording");
const autoNote = ref(true);
const playback = ref("");
const busy = ref(false);
const error = ref("");
async function submit(): Promise<void> {
  busy.value = true;
  error.value = "";
  try {
    await requestJson("POST", "/api/input/manual", {
      title: title.value,
      source: source.value,
      kind: kind.value,
      auto_note: autoNote.value,
    } satisfies ManualSourceRequest);
    playback.value = source.value;
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <main class="manual-play">
    <h1>手动播放</h1>
    <form @submit.prevent="submit">
      <label>标题<input v-model="title" required></label>
      <label>播放地址<input v-model="source" type="url" required placeholder="https://…"></label>
      <label
        >来源类型<select v-model="kind">
          <option value="recording">录播</option>
          <option value="live">直播</option>
        </select></label
      >
      <label class="check"><input v-model="autoNote" type="checkbox">自动生成笔记</label>
      <button type="submit" :disabled="busy">{{ busy ? "正在处理…" : "开始处理" }}</button>
    </form>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <VideoPlayer v-if="playback" :src="playback" />
  </main>
</template>

<style scoped>
.manual-play {
  padding: 1rem;
  color: var(--color-text);
}
form {
  display: grid;
  gap: 0.75rem;
  max-width: 42rem;
  margin-bottom: 1rem;
}
label {
  display: grid;
  gap: 0.3rem;
}
input:not([type="checkbox"]),
select {
  width: 100%;
  padding: 0.5rem;
}
.check {
  display: flex;
  align-items: center;
}
.error {
  color: var(--color-danger);
}
</style>
