<script setup lang="ts">
import { onMounted, ref } from "vue";
import { requestJson } from "../../api/client";
import type {
  PreferenceCreateRequest,
  PreferenceItem,
  PreferenceScope,
  PreferencesResponse,
  PreferenceValue,
} from "../../api/schemas";

const preferences = ref<PreferencesResponse>({ confirmed: [], pending: [] });
const text = ref("");
const scope = ref<PreferenceScope>("ask");
const busy = ref(false);
const error = ref("");

function scopeLabel(value: PreferenceValue): string {
  return value.scopes.map((item) => (item === "ask" ? "问答" : "笔记")).join("、");
}
async function load(): Promise<void> {
  preferences.value = await requestJson<PreferencesResponse>("GET", "/api/preferences");
}
async function run(action: () => Promise<void>): Promise<void> {
  busy.value = true;
  error.value = "";
  try {
    await action();
  } catch (cause) {
    error.value = `偏好操作失败：${cause instanceof Error ? cause.message : String(cause)}．检查连接后重试．`;
  } finally {
    busy.value = false;
  }
}
async function add(): Promise<void> {
  await run(async () => {
    await requestJson("POST", "/api/preferences", {
      text: text.value.trim(),
      scope: scope.value,
    } satisfies PreferenceCreateRequest);
    text.value = "";
    await load();
  });
}
async function remove(item: PreferenceItem): Promise<void> {
  await run(async () => {
    await requestJson("DELETE", `/api/preferences/${encodeURIComponent(item.id)}`);
    await load();
  });
}
async function resolve(id: string, accept: boolean): Promise<void> {
  await run(async () => {
    await requestJson("POST", `/api/preferences/${encodeURIComponent(id)}/resolve`, { accept });
    await load();
  });
}
onMounted(() => void run(load));
</script>
<template>
  <main class="preference-page">
    <header>
      <h1>偏好</h1>
      <button type="button" :disabled="busy" @click="run(load)">刷新偏好</button>
    </header>
    <form @submit.prevent="add">
      <label>偏好正文<textarea v-model="text" required /></label>
      <label
        >适用范围
        <select v-model="scope">
          <option value="ask">问答</option>
          <option value="notes">笔记</option>
        </select>
      </label>
      <button type="submit" :disabled="busy || !text.trim()">保存偏好</button>
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
    <section>
      <h2>待确认建议</h2>
      <p v-if="!preferences.pending.length">没有待确认的偏好建议．</p>
      <article v-for="item in preferences.pending" :key="item.id">
        <h3>{{ !item.before ? "新增偏好" : !item.after ? "删除偏好" : "替换偏好" }}</h3>
        <template v-if="item.before">
          <h4>原偏好</h4>
          <p>{{ item.before.text }}</p>
          <small>{{ scopeLabel(item.before) }}</small>
        </template>
        <template v-if="item.after">
          <h4>建议偏好</h4>
          <p>{{ item.after.text }}</p>
          <small>{{ scopeLabel(item.after) }}</small>
        </template>
        <button type="button" :disabled="busy" @click="resolve(item.id, true)">接受建议</button>
        <button type="button" :disabled="busy" @click="resolve(item.id, false)">拒绝建议</button>
      </article>
    </section>
    <section>
      <h2>已确认偏好</h2>
      <p v-if="!preferences.confirmed.length">还没有偏好．保存偏好后，偏好会显示在这里．</p>
      <article v-for="item in preferences.confirmed" :key="item.id">
        <p>{{ item.text }}</p>
        <small>{{ scopeLabel(item) }}</small>
        <button type="button" :disabled="busy" @click="remove(item)">删除偏好</button>
      </article>
    </section>
  </main>
</template>
<style scoped>
.preference-page {
  padding: 1rem;
  color: var(--color-text);
}
form {
  display: grid;
  gap: 0.75rem;
}
textarea {
  min-height: 5rem;
  padding: 0.5rem;
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
label {
  display: grid;
  gap: 0.35rem;
}
select {
  padding: 0.5rem;
}
button {
  margin-right: 0.5rem;
}
article {
  padding: 0.75rem;
  border-bottom: 1px solid var(--color-border);
}
article p {
  white-space: pre-wrap;
}
small {
  color: var(--color-muted);
  margin-right: 1rem;
}
</style>
