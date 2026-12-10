<script setup lang="ts">
import { computed, ref } from "vue";
import MarkdownView from "./MarkdownView.vue";

type Qa = {
  id: string;
  parent_qa_id?: string | null;
  anchor_quote?: string;
  question?: string;
  answer?: string;
  intensity?: string;
  status?: string;
  collapsed?: boolean;
  activity?: Record<string, unknown>;
};
const props = defineProps<{
  items: Qa[];
  path: string;
  classId: string;
  parentId?: string | null;
  depth?: number;
}>();
const emit = defineEmits<{ refresh: [] }>();
const children = computed(() =>
  props.items.filter((item) => (item.parent_qa_id ?? null) === (props.parentId ?? null)),
);
const busy = ref<string | null>(null);

async function action(id: string, type: "collapse" | "delete", collapsed?: boolean): Promise<void> {
  busy.value = id;
  try {
    const url = `/api/ask/${encodeURIComponent(props.classId)}/${encodeURIComponent(id)}`;
    const response = await fetch(
      type === "delete" ? url : `${url}/collapse`,
      type === "delete"
        ? { method: "DELETE" }
        : {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ collapsed }),
          },
    );
    if (!response.ok) throw new Error(await response.text());
    emit("refresh");
  } finally {
    busy.value = null;
  }
}

function selectedText(event: MouseEvent): string {
  const selection = window.getSelection()?.toString().trim() ?? "";
  const target = event.target;
  return target instanceof Node &&
    event.currentTarget instanceof HTMLElement &&
    event.currentTarget.contains(target)
    ? selection
    : "";
}

async function followUp(event: MouseEvent, item: Qa): Promise<void> {
  const selection = selectedText(event);
  if (!selection || !item.id) return;
  const question = window.prompt("针对选中的回答内容提问：")?.trim();
  if (!question) return;
  const response = await fetch(`/api/ask/${encodeURIComponent(props.classId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      question,
      parent_qa_id: item.id,
      target_path: props.path,
      anchor_quote: selection,
      intensity: "instant",
    }),
  });
  if (!response.ok) throw new Error(await response.text());
  emit("refresh");
}
</script>

<template>
  <div class="qa-list" :style="{ '--qa-depth': depth ?? 0 }">
    <article
      v-for="item in children"
      :key="item.id"
      class="qa-card"
      @mouseup="followUp($event, item)"
    >
      <header>
        <strong>提问 · {{ item.intensity === "research" ? "深度" : "快速" }}</strong
        ><span>{{ item.status }}</span>
        <button
          type="button"
          :disabled="busy === item.id"
          @click.stop="action(item.id, 'collapse', !item.collapsed)"
        >
          {{ item.collapsed ? "展开" : "折叠" }}
        </button>
        <button type="button" :disabled="busy === item.id" @click.stop="action(item.id, 'delete')">
          删除
        </button>
      </header>
      <blockquote v-if="item.anchor_quote">{{ item.anchor_quote }}</blockquote>
      <p class="question">{{ item.question }}</p>
      <MarkdownView v-if="!item.collapsed && item.answer" :source="item.answer" />
      <p v-else-if="!item.collapsed && item.status === 'pending'">正在回答…</p>
      <p v-if="!item.collapsed && item.activity" class="activity">
        {{ String(item.activity.message ?? "") }}
      </p>
      <QaThread
        :items="items"
        :path="path"
        :class-id="classId"
        :parent-id="item.id"
        :depth="(depth ?? 0) + 1"
        @refresh="emit('refresh')"
      />
    </article>
  </div>
</template>

<style scoped>
.qa-list {
  margin: 0.8rem 0 0.8rem calc(min(var(--qa-depth), 4) * 1rem);
}
.qa-card {
  border: 1px solid var(--border, #d1d5db);
  border-radius: 0.55rem;
  padding: 0.8rem;
  margin: 0.65rem 0;
  background: var(--surface, white);
}
header {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  flex-wrap: wrap;
}
header span {
  opacity: 0.7;
  margin-right: auto;
}
button {
  cursor: pointer;
}
blockquote {
  border-left: 3px solid var(--accent, #6366f1);
  margin: 0.7rem 0;
  padding-left: 0.8rem;
  opacity: 0.8;
}
.question {
  font-weight: 600;
}
.activity {
  opacity: 0.75;
}
</style>
