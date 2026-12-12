<script setup lang="ts">
import { X } from "@lucide/vue";
import { ref } from "vue";
import { appStore } from "../stores/app";

const draggedId = ref("");
let pointerId: number | undefined;
let startX = 0;
let moved = false;
function startDrag(event: PointerEvent, id: string): void {
  if (event.button !== 0) return;
  pointerId = event.pointerId;
  startX = event.clientX;
  moved = false;
  draggedId.value = id;
  (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
}
function moveDrag(event: PointerEvent): void {
  if (event.pointerId !== pointerId || (!moved && Math.abs(event.clientX - startX) < 5)) return;
  moved = true;
  const button = event.currentTarget as HTMLElement;
  const tabs = button.closest(".page-tabs");
  const target = document
    .elementFromPoint(event.clientX, event.clientY)
    ?.closest<HTMLElement>(".page-tab");
  if (!target || target.parentElement !== tabs || target.dataset.pageId === draggedId.value) return;
  const pages = appStore.state.openPages;
  const from = pages.findIndex((page) => page.id === draggedId.value);
  const to = pages.findIndex((page) => page.id === target.dataset.pageId);
  const rect = target.getBoundingClientRect();
  const insertion = to + (event.clientX >= rect.x + rect.width / 2 ? 1 : 0);
  const destination = insertion - (from < insertion ? 1 : 0);
  if (from === destination) return;
  pages.splice(destination, 0, ...pages.splice(from, 1));
}
function finishDrag(event: PointerEvent): void {
  if (event.pointerId !== pointerId) return;
  pointerId = undefined;
  draggedId.value = "";
  window.setTimeout(() => {
    moved = false;
  }, 0);
}
function selectPage(id: string): void {
  if (!moved) appStore.state.activePageId = id;
}
</script>

<template>
  <div
    v-if="appStore.state.openPages.length"
    class="page-tabs"
    role="tablist"
    aria-label="打开页面"
  >
    <div
      v-for="page in appStore.state.openPages"
      :key="page.id"
      class="page-tab"
      :data-page-id="page.id"
      :class="{ active: page.id === appStore.state.activePageId, dragging: draggedId === page.id }"
    >
      <button
        type="button"
        role="tab"
        :aria-selected="page.id === appStore.state.activePageId"
        @pointerdown="startDrag($event, page.id)"
        @pointermove="moveDrag"
        @pointerup="finishDrag"
        @pointercancel="finishDrag"
        @click="selectPage(page.id)"
      >
        {{ page.title }}
      </button>
      <button
        type="button"
        aria-label="关闭页面"
        title="关闭页面"
        @click="appStore.closePage(page.id)"
      >
        <X :size="14" :stroke-width="1.75" aria-hidden="true" />
      </button>
    </div>
  </div>
</template>

<style scoped>
.page-tabs {
  display: flex;
  flex-shrink: 0;
  gap: 4px;
  overflow: auto;
  padding: 6px 16px 0;
  border-bottom: 1px solid var(--border-subtle);
  background: var(--surface);
}
.page-tab {
  position: relative;
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 38px;
  padding: 6px 10px;
  border-radius: 12px 12px 0 0;
  color: var(--muted);
}
.page-tab.active {
  background: var(--surface);
  color: var(--accent);
}
.page-tab:hover {
  background: var(--hover);
}
.page-tab.active::after {
  position: absolute;
  content: "";
  inset: auto 10px 0;
  height: 2px;
  border-radius: 999px;
  background: var(--accent);
}
button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 0;
  border-radius: 0;
  line-height: 20px;
  border: 0;
  padding: 0;
  background: transparent;
  color: inherit;
  font-size: 13px;
  white-space: nowrap;
}
.page-tab button[role="tab"] {
  user-select: none;
  touch-action: pan-y;
  cursor: grab;
}
.page-tab.dragging button[role="tab"] {
  cursor: grabbing;
}
.page-tab button[role="tab"]:hover {
  background: transparent;
  color: inherit;
}
.page-tab button:last-child {
  flex-shrink: 0;
  opacity: 0;
  pointer-events: none;
  width: 22px;
  height: 22px;
  border-radius: 4px;
  color: var(--muted);
}
.page-tab.active button:last-child,
.page-tab:hover button:last-child,
.page-tab:focus-within button:last-child {
  opacity: 1;
  pointer-events: auto;
}
.page-tab button:last-child:hover {
  background: var(--accent-soft);
}
@media (pointer: coarse) {
  .page-tab button:last-child {
    opacity: 1;
    pointer-events: auto;
  }
}
</style>
