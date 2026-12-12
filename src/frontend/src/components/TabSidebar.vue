<script setup lang="ts">
import { computed } from "vue";
import { tabs, type SidebarSide } from "../core/pluginRegistry";

const props = defineProps<{ side: SidebarSide; activeId: string }>();
const emit = defineEmits<{ select: [id: string] }>();
const visibleTabs = computed(() => tabs.filter((tab) => tab.side === props.side));
</script>

<template>
  <div
    v-if="visibleTabs.length > 1"
    class="sidebar"
    role="tablist"
    :aria-label="side === 'left' ? '课程页签' : '详情页签'"
  >
    <button
      v-for="tab in visibleTabs"
      :key="tab.id"
      type="button"
      role="tab"
      :aria-selected="tab.id === activeId"
      :class="{ active: tab.id === activeId }"
      @click="emit('select', tab.id)"
    >
      {{ tab.title }}
    </button>
  </div>
</template>

<style scoped>
.sidebar {
  display: flex;
  flex-shrink: 0;
  flex-wrap: wrap;
  gap: 6px;
  padding: 2px 12px 10px;
}
button {
  min-height: 32px;
  border: 0;
  border-radius: 999px;
  padding: 6px 14px;
  background: transparent;
  color: var(--muted);
  font-size: 12px;
  font-weight: 500;
}
button:hover {
  background: var(--hover);
  color: var(--fg);
}
button.active {
  background: var(--accent-soft);
  color: var(--selected-text);
  font-weight: 600;
}
</style>
