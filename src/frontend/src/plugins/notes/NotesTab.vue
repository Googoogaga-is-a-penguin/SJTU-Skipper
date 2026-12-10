<script setup lang="ts">
import { FilePenLine, FileText, Files, Logs, RefreshCw, Trash2 } from "@lucide/vue";
import { computed, ref, shallowRef, watch } from "vue";
import type {
  ClassDocumentsResponse,
  DocEntry,
  DocumentVideoRange,
  NoteGenerateRequest,
  JsonPrimitive,
  SettingDefinition,
  SettingsResponse,
} from "../../api/schemas";
import AppPanel from "../../components/AppPanel.vue";
import { requestJson } from "../../api/client";
import { appStore } from "../../stores/app";
import { useViewUpdates } from "../../core/viewUpdates";
import AppButton from "../../components/AppButton.vue";
import AppSelect from "../../components/AppSelect.vue";
import AgentLogButton from "../../components/AgentLogButton.vue";
import AppDropdown from "../../components/AppDropdown.vue";
import AppSplitButton from "../../components/AppSplitButton.vue";

type Doc = DocEntry;
const classId = computed(() => appStore.state.selectedClassId);
const logSteps = computed(() =>
  appStore.state.schedulerState.phases
    .filter((phase) => phase.class_id === classId.value)
    .flatMap((phase) =>
      phase.groups.flatMap((group) =>
        group.steps
          .filter(
            (step) =>
              step.state === "running" &&
              ((phase.phase === "note" && step.id === "write") ||
                (phase.phase === "prepare" &&
                  (step.id.startsWith("chunk_note_") || step.id === "live_notes"))),
          )
          .map((step) => ({ phase: phase.phase, stepId: step.id })),
      ),
    ),
);
const docs = ref<Doc[]>([]);
function clock(seconds: number): string {
  const value = Math.max(0, Math.floor(seconds));
  return [Math.floor(value / 3600), Math.floor(value / 60) % 60, value % 60]
    .map((part) => String(part).padStart(2, "0"))
    .join(":");
}
function videoRange(ranges: readonly DocumentVideoRange[]): string {
  return ranges
    .map((range) => `${range.video_number}，${clock(range.start)}-${clock(range.end)}`)
    .join("；");
}
const documentGroups = computed(() => {
  const groups = new Map<
    string,
    {
      doc: Doc;
      title: string;
      chunk: boolean;
      index: number;
      stepId: string;
      priority: number;
      start: number;
    }
  >();
  for (const doc of docs.value) {
    const chunk = doc.source_kind === "chunk" || doc.phase === "prepare";
    const directory = doc.path.slice(0, doc.path.lastIndexOf("/") + 1);
    const key = `${doc.source_kind}:${doc.phase}:${directory}`;
    const existing = groups.get(key);
    if (existing) {
      if (doc.path.endsWith("note_knowledge.md")) existing.doc = doc;
      continue;
    }
    const index = Number(
      directory.match(/(?:^|\/)chunks\/(\d+)\/$/)?.[1] ?? doc.step_id?.match(/_(\d+)$/)?.[1] ?? -1,
    );
    const phase = appStore.state.schedulerState.phases.find(
      (item) => item.class_id === classId.value && item.phase === doc.phase,
    );
    const step = phase?.groups
      .flatMap((group) => group.steps)
      .find((item) =>
        doc.step_id
          ? item.id === doc.step_id
          : item.writes.includes(doc.path) ||
            item.writes.some((path) => doc.path.startsWith(`${path}/`)),
      );
    const stepId =
      doc.step_id ??
      step?.id ??
      (chunk && index >= 0 ? `chunk_note_${String(index).padStart(4, "0")}` : "write");
    const start = doc.start ?? index;
    const draft = doc.source_kind === "draft";
    const priority = chunk ? (draft ? 3 : 2) : draft ? 1 : 0;
    const title = chunk
      ? draft
        ? `打开分段笔记草稿（${stepId}）`
        : `打开分段笔记（${videoRange(doc.video_ranges)}）`
      : draft
        ? `打开笔记草稿（${stepId}）`
        : "打开笔记";
    groups.set(key, { doc, title, chunk, index, stepId, priority, start });
  }
  return [...groups.values()].sort(
    (left, right) =>
      left.priority - right.priority || right.start - left.start || right.index - left.index,
  );
});
const defaultDocument = computed(() => documentGroups.value[0]);
const loading = ref(false);
const busy = ref(false);
const error = ref("");
const instruction = ref("");
const scopeSettings = shallowRef<SettingDefinition[]>([]);
const scopes = ref<Record<string, JsonPrimitive>>({});
const savingScope = ref(false);
async function loadScopes(): Promise<void> {
  const result = await requestJson<SettingsResponse>("GET", "/api/settings");
  scopeSettings.value = result.groups
    .flatMap((group) => group.items)
    .filter(
      (item) => item.key === "notes.generation_mode" || item.key === "notes.supplement_level",
    );
  for (const item of scopeSettings.value)
    scopes.value[item.key] = (result.values[item.key] ?? item.default) as JsonPrimitive;
}
async function setScope(key: string, value: string | number | boolean | null): Promise<void> {
  const previous = scopes.value[key];
  scopes.value[key] = value;
  savingScope.value = true;
  try {
    await requestJson("PUT", "/api/settings", { values: { [key]: value } });
  } catch (cause) {
    scopes.value[key] = previous ?? null;
    appStore.toast(cause instanceof Error ? cause.message : String(cause), "error");
  } finally {
    savingScope.value = false;
  }
}
async function refresh(): Promise<void> {
  if (!classId.value) {
    docs.value = [];
    return;
  }
  loading.value = true;
  error.value = "";
  const requestedClassId = classId.value;
  try {
    const result = await requestJson<ClassDocumentsResponse>(
      "GET",
      `/api/reader/documents/${encodeURIComponent(classId.value)}`,
    );
    if (requestedClassId !== classId.value) return;
    docs.value = [...result.published, ...result.chunks, ...result.drafts];
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    loading.value = false;
  }
}
function openDoc(doc: Doc, title: string): void {
  const directory = doc.path.slice(0, doc.path.lastIndexOf("/") + 1);
  appStore.openPage({
    id: `reader:${classId.value}:${doc.source_kind}:${doc.phase}:${directory}`,
    title,
    kind: "reader",
    props: { classId: classId.value, activeKey: doc.key },
  });
}
async function generate(): Promise<void> {
  if (!classId.value) return;
  busy.value = true;
  error.value = "";
  try {
    await requestJson("POST", `/api/notes/${encodeURIComponent(classId.value)}/generate`, {
      instruction: instruction.value.trim() || null,
    } satisfies NoteGenerateRequest);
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
    await refresh();
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
const { schedule } = useViewUpdates(
  async () => {
    if (!scopeSettings.value.length) {
      try {
        await loadScopes();
      } catch (cause) {
        error.value = cause instanceof Error ? cause.message : String(cause);
      }
    }
    await refresh();
  },
  (event) =>
    (event.type === "reader.updated" || event.type === "scheduler.updated") &&
    (!event.payload.class_id || event.payload.class_id === classId.value),
);
watch(classId, schedule, { immediate: true });
</script>

<template>
  <AppPanel class="notes-tab" title="笔记">
    <template #actions>
      <AppButton
        :icon="RefreshCw"
        variant="text"
        type="button"
        :disabled="loading"
        @click="refresh"
        icon-only
        aria-label="刷新笔记"
        title="刷新笔记"
      />
    </template>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="!classId">请先选择课次．</p>
    <template v-else>
      <div v-if="scopeSettings.length" class="scope-settings">
        <label v-for="item in scopeSettings" :key="item.key" :for="`notes-scope-${item.key}`">
          {{ item.label }}
          <AppSelect
            :id="`notes-scope-${item.key}`"
            :model-value="scopes[item.key] ?? null"
            @update:model-value="setScope(item.key, $event)"
            :disabled="savingScope"
            :options="item.options"
            :aria-label="item.label"
          />
        </label>
      </div>
      <div class="actions">
        <AppButton
          :icon="FilePenLine"
          variant="primary"
          type="button"
          :disabled="busy || savingScope"
          @click="generate"
          >{{
            docs.some((doc) => doc.source_kind === "published") ? "重新生成笔记" : "生成笔记"
          }}</AppButton
        >
        <AppButton
          :icon="Trash2"
          variant="danger"
          type="button"
          :disabled="busy || !docs.length"
          @click="deleteNotes"
        >
          删除笔记输出
        </AppButton>
      </div>
      <label class="instruction"
        >生成说明<textarea v-model="instruction" rows="3" placeholder="可选的生成要求" /></label
      >
      <AppDropdown title="查看 Agent 日志" :icon="Logs" :disabled="!logSteps.length">
        <AgentLogButton
          v-for="step in logSteps"
          :key="`${step.phase}:${step.stepId}`"
          :class-id="classId"
          :phase="step.phase"
          :step-id="step.stepId"
        >
          {{ step.phase === "note" ? "完整笔记（write）" : `分段笔记（${step.stepId}）` }}
        </AgentLogButton>
      </AppDropdown>
      <AppSplitButton
        menu-label="选择笔记"
        :title="defaultDocument?.title ?? '打开笔记'"
        :icon="
          defaultDocument?.chunk
            ? Files
            : defaultDocument?.doc.source_kind === 'draft'
              ? FilePenLine
              : FileText
        "
        :disabled="!documentGroups.length"
        @click="
          defaultDocument &&
            openDoc(defaultDocument.doc, defaultDocument.title.replace(/^打开/, ''))
        "
      >
        <AppButton
          v-for="group in documentGroups"
          :key="group.doc.key"
          :icon="group.chunk ? Files : group.doc.source_kind === 'draft' ? FilePenLine : FileText"
          type="button"
          @click="openDoc(group.doc, group.title.replace(/^打开/, ''))"
        >
          {{ group.title }}
        </AppButton>
      </AppSplitButton>
    </template>
  </AppPanel>
</template>

<style scoped>
.scope-settings,
.scope-settings label {
  display: grid;
  gap: 0.4rem;
}
.scope-settings {
  margin-block: 0.6rem;
}
.actions {
  display: grid;
  gap: 0.4rem;
  margin: 0.5rem 0;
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
</style>
