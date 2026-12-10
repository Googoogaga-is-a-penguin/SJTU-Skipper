<script setup lang="ts">
import type { Component } from "vue";
import AppButton from "./AppButton.vue";
import AppDropdown from "./AppDropdown.vue";

defineProps<{ title: string; menuLabel: string; icon: Component; disabled?: boolean }>();
const emit = defineEmits<{ click: [] }>();
</script>

<template>
  <div class="app-split-button">
    <AppButton :icon="icon" :disabled="disabled" @click="emit('click')">{{ title }}</AppButton>
    <AppDropdown :disabled="disabled" :aria-label="menuLabel" :title="menuLabel">
      <template #trigger><span class="visually-hidden">{{ menuLabel }}</span></template>
      <slot />
    </AppDropdown>
  </div>
</template>

<style scoped>
.app-split-button {
  display: inline-flex;
  max-width: 100%;
}
.app-split-button > :deep(.app-button) {
  border-start-end-radius: 0;
  border-end-end-radius: 0;
  min-width: 0;
}
.app-split-button > :deep(.app-dropdown-trigger) {
  border-color: var(--accent);
  border-inline-start: 0;
  border-start-start-radius: 0;
  border-end-start-radius: 0;
  border-start-end-radius: 999px;
  border-end-end-radius: 999px;
  padding-inline: 10px;
  color: var(--accent);
}
.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
</style>
