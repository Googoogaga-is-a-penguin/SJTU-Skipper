<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { requestJson } from "../../api/client";
import type { StartClassRequest } from "../../api/schemas";
import { appStore } from "../../stores/app";
interface CourseNode {
  id: string;
  label: string;
  children?: CourseNode[];
  action?: { value?: Record<string, unknown> };
}
const selection = ref<Record<string, unknown> | null>(null);
const busy = ref(false);
const error = ref("");
const classId = computed(() => appStore.state.selectedClassId);
const title = computed(() =>
  typeof selection.value?.label === "string" ? selection.value.label : classId.value,
);
function isNode(item: unknown): item is CourseNode {
  return (
    typeof item === "object" &&
    item !== null &&
    "id" in item &&
    typeof item.id === "string" &&
    "label" in item &&
    typeof item.label === "string"
  );
}
function onSelected(event: Event): void {
  const detail = (event as CustomEvent<unknown>).detail;
  if (typeof detail === "object" && detail !== null)
    selection.value = detail as Record<string, unknown>;
}
async function load(): Promise<void> {
  const data = await requestJson<unknown>("GET", "/api/input/tree");
  const candidate = typeof data === "object" && data !== null && "tree" in data ? data.tree : data;
  const nodes = Array.isArray(candidate) ? candidate.filter(isNode) : [];
  const stack = [...nodes];
  while (stack.length) {
    const node = stack.pop();
    if (!node) continue;
    if (node.action?.value?.id === classId.value) selection.value = node.action.value;
    stack.push(...(node.children ?? []));
  }
}
async function start(): Promise<void> {
  if (!classId.value) return;
  busy.value = true;
  error.value = "";
  try {
    await requestJson("POST", `/api/input/classes/${encodeURIComponent(classId.value)}/start`, {
      mode: "full",
    } satisfies StartClassRequest);
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
async function clearPrepare(): Promise<void> {
  if (!classId.value) return;
  busy.value = true;
  error.value = "";
  try {
    await requestJson(
      "DELETE",
      `/api/scheduler/classes/${encodeURIComponent(classId.value)}/phases/prepare/output`,
    );
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
onMounted(() => {
  window.addEventListener("input:class-selected", onSelected);
  void load().catch((cause: unknown) => {
    error.value = cause instanceof Error ? cause.message : String(cause);
  });
});
onUnmounted(() => window.removeEventListener("input:class-selected", onSelected));
</script>

<template>
  <section class="class-tab">
    <h2>课次</h2>
    <p v-if="!classId">请先在课程列表中选择课次</p>
    <template v-else>
      <h3>{{ title }}</h3>
      <p v-if="typeof selection?.name === 'string'">{{ selection.name }}</p>
      <button type="button" :disabled="busy" @click="start">
        {{ busy ? "处理中…" : "开始处理" }}
      </button>
      <button type="button" :disabled="busy" @click="clearPrepare">删除预处理输出</button>
    </template>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
  </section>
</template>

<style scoped>
.class-tab {
  padding: 0.75rem;
  color: var(--color-text);
}
h2 {
  font-size: 1rem;
}
h3 {
  font-size: 0.95rem;
}
button {
  display: block;
  width: 100%;
  margin: 0.5rem 0;
  padding: 0.5rem;
}
.error {
  color: var(--color-danger);
}
</style>
