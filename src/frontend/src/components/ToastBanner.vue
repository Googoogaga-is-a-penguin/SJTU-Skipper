<script setup lang="ts">
import { appStore } from "../stores/app";
</script>

<template>
  <div class="toasts" aria-live="polite">
    <div v-for="toast in appStore.state.toasts" :key="toast.id" class="toast" :class="toast.level">
      {{ toast.message }}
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
  padding: 10px 14px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface-raised);
  box-shadow: 0 3px 12px var(--shadow);
}
.toast.error {
  border-color: var(--error);
}
</style>
