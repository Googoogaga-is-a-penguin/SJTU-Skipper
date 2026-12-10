<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import type { DocumentContentResponse } from "../../api/schemas";
import { requestJson } from "../../api/client";
import { selectionActions } from "../../core/pluginRegistry";
import MarkdownView from "../../components/MarkdownView.vue";
import QaThread from "../../components/QaThread.vue";
import { appStore } from "../../stores/app";

interface DocumentItem {
  path: string;
  title: string;
  source_kind: string;
  phase: string;
  step_id?: string;
}
interface TocItem {
  id: string;
  title: string;
  level: number;
}
interface QaItem {
  id: string;
  parent_qa_id?: string | null;
  anchor_quote?: string;
  question?: string;
  answer?: string;
  intensity?: string;
  status?: string;
  collapsed?: boolean;
}
const classId = computed(() => appStore.state.selectedClassId);
const documents = ref<DocumentItem[]>([]);
const selectedPath = ref("");
const content = ref<DocumentContentResponse>({
  content: "",
  markdown: "",
  toc: [],
  qa_items: [],
  readonly: false,
});
const loading = ref(false);
const error = ref("");
const selectedText = ref("");
const selectedBefore = ref("");
const selectedAfter = ref("");
const selectedDoc = computed(() =>
  documents.value.find((item) => item.path === selectedPath.value),
);
const markdown = computed(() => content.value.markdown || content.value.content || "");
const toc = computed(() => content.value.toc.filter(isTocItem));
const qaItems = computed(() => content.value.qa_items.filter(isQaItem));
const actions = computed(() => selectionActions);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}
function isTocItem(value: unknown): value is TocItem {
  return isRecord(value) && typeof value.id === "string" && typeof value.title === "string";
}
function isQaItem(value: unknown): value is QaItem {
  return isRecord(value) && typeof value.id === "string";
}
function toDocuments(value: unknown): DocumentItem[] {
  if (!isRecord(value)) return [];
  return Object.values(value).flatMap((group) =>
    Array.isArray(group)
      ? group.flatMap((item): DocumentItem[] => {
          if (!isRecord(item) || typeof item.path !== "string") return [];
          return [
            {
              path: item.path,
              title: typeof item.title === "string" ? item.title : item.path,
              source_kind: typeof item.source_kind === "string" ? item.source_kind : "published",
              phase: typeof item.phase === "string" ? item.phase : "",
              ...(typeof item.step_id === "string" ? { step_id: item.step_id } : {}),
            },
          ];
        })
      : [],
  );
}
async function loadDocuments(): Promise<void> {
  if (!classId.value) {
    documents.value = [];
    content.value = { content: "", markdown: "", toc: [], qa_items: [], readonly: false };
    return;
  }
  try {
    const response = await requestJson<unknown>(
      "GET",
      `/api/reader/documents/${encodeURIComponent(classId.value)}`,
    );
    documents.value = toDocuments(response);
    if (!documents.value.some((item) => item.path === selectedPath.value))
      selectedPath.value = documents.value[0]?.path ?? "";
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  }
}
async function loadContent(): Promise<void> {
  const doc = selectedDoc.value;
  if (!doc || !classId.value) return;
  loading.value = true;
  error.value = "";
  try {
    const params = new URLSearchParams({
      class_id: classId.value,
      source_kind: doc.source_kind,
      phase: doc.phase,
      path: doc.path,
    });
    if (doc.step_id) params.set("step_id", doc.step_id);
    content.value = await requestJson<DocumentContentResponse>(
      "GET",
      `/api/reader/content?${params}`,
    );
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    loading.value = false;
  }
}
function captureSelection(): void {
  const selection = window.getSelection();
  selectedText.value = selection?.toString().trim() ?? "";
  if (!selection || selection.rangeCount === 0) return;
  const range = selection.getRangeAt(0);
  const text = range.startContainer.textContent ?? "";
  selectedBefore.value = text.slice(Math.max(0, range.startOffset - 120), range.startOffset);
  selectedAfter.value = text.slice(range.endOffset, range.endOffset + 120);
}
async function runAction(action: (typeof selectionActions.value)[number]): Promise<void> {
  const doc = selectedDoc.value;
  if (!doc || !selectedText.value) return;
  await action.run({
    text: selectedText.value,
    before: selectedBefore.value,
    after: selectedAfter.value,
    classId: classId.value,
    targetPath: doc.path,
  });
  selectedText.value = "";
}
function jump(item: TocItem): void {
  document.getElementById(item.id)?.scrollIntoView({ behavior: "smooth", block: "start" });
}
async function refresh(): Promise<void> {
  await loadContent();
}
watch(classId, () => void loadDocuments(), { immediate: true });
watch([selectedDoc, classId], () => void loadContent());
onMounted(() => {
  window.addEventListener("mouseup", captureSelection);
});
</script>

<template>
  <main class="reader-page">
    <header>
      <h1>目录</h1>
      <select v-model="selectedPath" aria-label="选择文档">
        <option v-for="doc in documents" :key="doc.path" :value="doc.path">{{ doc.title }}</option>
      </select>
    </header>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="loading">正在加载…</p>
    <template v-else-if="selectedDoc">
      <nav v-if="toc.length" class="toc">
        <button
          v-for="item in toc"
          :key="item.id"
          type="button"
          :style="{ paddingInlineStart: `${Math.max(0, item.level - 1) * 0.8}rem` }"
          @click="jump(item)"
        >
          {{ item.title }}
        </button>
      </nav>
      <section class="document">
        <template v-for="(line, index) in markdown.split('\n')" :key="index">
          <div v-if="line.trim() === '{+…+}' || line.trim() === '{+...+}'" class="fill-slot">
            课堂内容补充
          </div>
          <MarkdownView v-else :source="line" />
        </template>
        <div v-if="selectedText" class="selection-popover" role="toolbar">
          <button
            v-for="action in actions"
            :key="action.id"
            type="button"
            @click="runAction(action)"
          >
            {{ action.title }}
          </button>
        </div>
      </section>
      <QaThread :items="qaItems" :path="selectedDoc.path" :class-id="classId" @refresh="refresh" />
    </template>
    <p v-else>暂无可读文档．请选择课次并生成笔记．</p>
  </main>
</template>

<style scoped>
.reader-page {
  min-width: 0;
  padding: 1rem;
}
header {
  display: flex;
  align-items: center;
  gap: 1rem;
}
header h1 {
  font-size: 1.2rem;
}
header select {
  max-width: 60%;
}
.toc {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.2rem;
  margin-bottom: 1rem;
}
button {
  cursor: pointer;
}
.document {
  position: relative;
}
.fill-slot {
  min-height: 3rem;
  margin: 0.8rem 0;
  border: 1px dashed var(--border);
  border-radius: 0.4rem;
  padding: 0.7rem;
  color: var(--muted);
}
.selection-popover {
  position: sticky;
  bottom: 0.5rem;
  display: flex;
  justify-content: flex-end;
  gap: 0.4rem;
  padding: 0.5rem;
  border-radius: 0.5rem;
  background: var(--surface);
  box-shadow: 0 2px 12px var(--shadow);
}
</style>
