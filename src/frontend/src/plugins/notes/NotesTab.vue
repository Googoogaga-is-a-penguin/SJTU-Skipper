<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import type { ClassDocumentsResponse, NoteGenerateRequest } from "../../api/schemas";
import { requestJson } from "../../api/client";
import { appStore } from "../../stores/app";
import DropdownButton from "./DropdownButton.vue";

interface Doc {
  key: string;
  label: string;
  path: string;
  source_kind: string;
  phase: string;
  step_id?: string;
}
const classId = computed(() => appStore.state.selectedClassId);
const docs = ref<Doc[]>([]);
const loading = ref(false);
const busy = ref(false);
const error = ref("");
const instruction = ref("");
const resumeSession = ref(false);
const selected = ref<Doc | null>(null);
function entries(values: unknown[], sourceKind: string, phase: string): Doc[] {
  return values.flatMap((value): Doc[] => {
    if (typeof value !== "object" || value === null) return [];
    const row = value as Record<string, unknown>;
    const path = typeof row.path === "string" ? row.path : "";
    if (!path) return [];
    const step = typeof row.step_id === "string" ? row.step_id : undefined;
    const key = typeof row.key === "string" ? row.key : `${phase}:${path}`;
    const label = typeof row.label === "string" ? row.label : (path.split("/").at(-1) ?? path);
    return [
      {
        key,
        label,
        path,
        source_kind: typeof row.source_kind === "string" ? row.source_kind : sourceKind,
        phase: typeof row.phase === "string" ? row.phase : phase,
        step_id: step,
      },
    ];
  });
}
async function refresh(): Promise<void> {
  if (!classId.value) {
    docs.value = [];
    return;
  }
  loading.value = true;
  error.value = "";
  try {
    const result = await requestJson<ClassDocumentsResponse>(
      "GET",
      `/api/reader/documents/${encodeURIComponent(classId.value)}`,
    );
    docs.value = [
      ...entries(result.published, "published", "note"),
      ...entries(result.chunks, "chunk", "note"),
      ...entries(result.drafts, "draft", "note"),
    ];
    if (!selected.value || !docs.value.some((doc) => doc.key === selected.value?.key))
      selected.value = docs.value[0] ?? null;
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    loading.value = false;
  }
}
function openDoc(doc: Doc): void {
  selected.value = doc;
  appStore.openPage({
    id: `reader:${classId.value}:${doc.key}`,
    title: doc.label,
    kind: "reader",
    props: { classId: classId.value, documents: docs.value, activeKey: doc.key },
  });
}
function openDraft(stepId: string): void {
  const doc = docs.value.find((item) => item.step_id === stepId && item.source_kind === "draft");
  if (doc) openDoc(doc);
}
function openChunk(stepId: string): void {
  const doc = docs.value.find((item) => item.step_id === stepId && item.source_kind === "chunk");
  if (doc) openDoc(doc);
}
async function generate(restart: boolean): Promise<void> {
  if (!classId.value) return;
  busy.value = true;
  error.value = "";
  try {
    await requestJson("POST", `/api/notes/${encodeURIComponent(classId.value)}/generate`, {
      instruction: instruction.value.trim() || null,
      resume_session: restart ? false : resumeSession.value,
    } satisfies NoteGenerateRequest);
    resumeSession.value = !restart;
    await refresh();
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
async function deleteNotes(): Promise<void> {
  if (!classId.value) return;
  busy.value = true;
  error.value = "";
  try {
    await requestJson(
      "DELETE",
      `/api/scheduler/classes/${encodeURIComponent(classId.value)}/phases/note/output`,
    );
    docs.value = [];
    selected.value = null;
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
watch(
  classId,
  () => {
    void refresh();
  },
  { immediate: true },
);
onMounted(() => {
  void refresh();
});
</script>

<template>
  <section class="notes-tab">
    <header>
      <h2>笔记</h2>
      <button type="button" :disabled="loading" @click="refresh">刷新</button>
    </header>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="!classId">请先选择课次</p>
    <template v-else>
      <div class="actions">
        <button type="button" :disabled="busy" @click="generate(false)">生成完整笔记</button>
        <button type="button" :disabled="busy" @click="generate(true)">重新生成完整笔记</button>
        <button type="button" :disabled="busy || !docs.length" @click="deleteNotes">
          删除笔记输出
        </button>
      </div>
      <label class="resume"><input v-model="resumeSession" type="checkbox">恢复上次生成</label>
      <label class="instruction"
        >生成说明<textarea v-model="instruction" rows="3" placeholder="可选的生成要求" /></label
      >
      <DropdownButton title="打开笔记" :disabled="!docs.length">
        <button v-for="doc in docs" :key="doc.key" type="button" @click="openDoc(doc)">
          打开笔记 · {{ doc.label }}
        </button>
        <button
          v-for="doc in docs.filter((item) => item.source_kind === 'draft' && item.step_id)"
          :key="`draft:${doc.key}`"
          type="button"
          @click="openDraft(doc.step_id ?? '')"
        >
          打开草稿笔记（{{ doc.step_id }}）
        </button>
      </DropdownButton>
      <DropdownButton
        title="打开分段笔记"
        :disabled="!docs.some((item) => item.source_kind === 'chunk')"
      >
        <button
          v-for="doc in docs.filter((item) => item.source_kind === 'chunk' && item.step_id)"
          :key="doc.key"
          type="button"
          @click="openChunk(doc.step_id ?? '')"
        >
          打开分段笔记 {{ doc.step_id }}
        </button>
      </DropdownButton>
      <ul class="doc-list">
        <li v-for="doc in docs" :key="doc.key">
          <button type="button" @click="openDoc(doc)">{{ doc.label }}</button
          ><small>{{ doc.phase }}<span v-if="doc.step_id"> · {{ doc.step_id }}</span></small>
        </li>
      </ul>
    </template>
  </section>
</template>

<style scoped>
.notes-tab {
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
.actions {
  display: grid;
  gap: 0.4rem;
  margin: 0.5rem 0;
}
.resume {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  margin: 0.6rem 0;
}
.instruction {
  display: grid;
  gap: 0.35rem;
  margin: 0.6rem 0;
}
textarea {
  width: 100%;
  resize: vertical;
  padding: 0.45rem;
}
.dropdown {
  position: relative;
}
.menu {
  position: absolute;
  z-index: 2;
  display: grid;
  gap: 0.2rem;
  min-width: 100%;
  padding: 0.35rem;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: 0.35rem;
  box-shadow: 0 0.3rem 1rem #0002;
}
.menu button {
  text-align: left;
  white-space: nowrap;
}
</style>
