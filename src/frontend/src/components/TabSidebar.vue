<script setup lang="ts">
import { computed } from "vue";
import { tabs, type SidebarSide } from "../core/pluginRegistry";

const props = defineProps<{ side: SidebarSide; activeId: string }>();
const emit = defineEmits<{ select: [id: string] }>();
const visibleTabs = computed(() => tabs.filter((tab) => tab.side === props.side));
</script>

<template>
  <nav class="sidebar" :aria-label="side === 'left' ? '左侧导航' : '右侧导航'">
    <button
      v-for="tab in visibleTabs"
      :key="tab.id"
      type="button"
      :class="{ active: tab.id === activeId }"
      @click="emit('select', tab.id)"
    >
      {{ tab.title }}
    </button>
  </nav>
</template>

<style scoped>
.sidebar {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 104px;
  padding: 10px 7px;
  border-right: 1px solid var(--border);
  background: var(--surface-subtle);
}
button {
  border: 0;
  border-radius: 6px;
  padding: 9px 6px;
  background: transparent;
  text-align: center;
  cursor: pointer;
}
button:hover,
button.active {
  background: var(--accent-soft);
  color: var(--accent);
}
</style>
