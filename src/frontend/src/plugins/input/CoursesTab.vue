<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { requestJson } from "../../api/client";
import { appStore } from "../../stores/app";

interface TreeNode {
  id: string;
  label: string;
  subtitle?: string;
  live?: boolean;
  children?: TreeNode[];
  action?: { action?: string; value?: Record<string, unknown> };
}
const nodes = ref<TreeNode[]>([]);
const loading = ref(false);
const error = ref("");
const selectedId = computed(() => appStore.state.selectedClassId);
function toNodes(value: unknown): TreeNode[] {
  if (typeof value === "object" && value !== null && "nodes" in value) value = value.nodes;
  if (!Array.isArray(value)) return [];
  return value.filter(
    (item): item is TreeNode =>
      typeof item === "object" &&
      item !== null &&
      "id" in item &&
      typeof item.id === "string" &&
      "label" in item &&
      typeof item.label === "string",
  );
}
async function refresh(): Promise<void> {
  loading.value = true;
  error.value = "";
  try {
    await requestJson("POST", "/api/input/refresh");
    nodes.value = toNodes(await requestJson<unknown>("GET", "/api/input/tree"));
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    loading.value = false;
  }
}
function select(node: TreeNode): void {
  const value = node.action?.value;
  if (!value || typeof value.id !== "string") return;
  appStore.selectClass(value.id);
  window.dispatchEvent(new CustomEvent("input:class-selected", { detail: value }));
}
onMounted(() => {
  void refresh();
});
</script>

<template>
  <section class="courses">
    <header>
      <h2>课程列表</h2>
      <button type="button" :disabled="loading" @click="refresh">
        {{ loading ? "正在刷新…" : "刷新课程列表" }}
      </button>
    </header>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-else-if="loading && !nodes.length">正在加载课程列表…</p>
    <p v-else-if="!nodes.length">暂无课程．请检查 Canvas 设置后刷新课程列表．</p>
    <section v-for="course in nodes" :key="course.id" class="course">
      <h3>{{ course.label }}</h3>
      <p v-if="course.subtitle" class="muted">{{ course.subtitle }}</p>
      <button
        v-for="item in course.children ?? []"
        :key="item.id"
        type="button"
        class="class-row"
        :aria-pressed="selectedId === item.id"
        @click="select(item)"
      >
        <strong>{{ item.label }}</strong
        ><span v-if="item.subtitle" class="muted">{{ item.subtitle }}</span
        ><span v-if="item.live" class="live">直播</span>
      </button>
    </section>
  </section>
</template>

<style scoped>
.courses {
  padding: 0.75rem;
  color: var(--color-text);
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
h2 {
  font-size: 1rem;
}
.course {
  border-top: 1px solid var(--color-border);
  padding: 0.4rem 0;
}
h3 {
  margin: 0.4rem 0;
  font-size: 0.95rem;
}
.class-row {
  display: grid;
  width: 100%;
  gap: 0.2rem;
  text-align: left;
  padding: 0.5rem;
  border: 0;
  border-radius: 0.35rem;
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.class-row:hover,
.class-row[aria-pressed="true"] {
  background: var(--color-surface-muted);
}
.muted {
  color: var(--color-muted);
  font-size: 0.8rem;
}
.live {
  color: var(--color-danger);
  font-size: 0.8rem;
}
.error {
  color: var(--color-danger);
}
</style>
