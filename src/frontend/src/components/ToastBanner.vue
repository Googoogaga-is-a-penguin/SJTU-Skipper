<script setup lang="ts">
import { X } from "@lucide/vue";
import { appStore } from "../stores/app";
</script>

<template>
  <div class="toasts" aria-live="polite">
    <div v-for="toast in appStore.state.toasts" :key="toast.id" class="toast" :class="toast.level">
      <span>{{ toast.message }}</span
      ><button
        type="button"
        aria-label="关闭通知"
        @click="appStore.state.toasts.splice(appStore.state.toasts.indexOf(toast), 1)"
      >
        <X :size="16" :stroke-width="1.75" aria-hidden="true" />
      </button>
    </div>
  </div>
</template>

<style scoped>
.toasts {
  position: fixed;
  right: 16px;
  bottom: 16px;
  z-index: 30;
  display: grid;
  gap: 8px;
  width: min(360px, calc(100vw - 32px));
}
.toast {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface-raised);
  box-shadow: 0 3px 12px var(--shadow);
}
.toast.error {
  border-color: var(--error);
}
button {
  border: 0;
  background: transparent;
  color: var(--muted);
  padding: 2px 6px;
  border-radius: 50%;
}
button:hover {
  background: var(--hover);
}
</style>
