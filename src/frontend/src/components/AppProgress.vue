<script setup lang="ts">
defineProps<{ value?: number | undefined; max?: number }>();
</script>

<template>
  <progress class="app-progress" :value="value" :max="max ?? 1" />
</template>

<style scoped>
.app-progress {
  display: block;
  width: 100%;
  height: 8px;
  appearance: none;
  border: 0;
  border-radius: 999px;
  overflow: hidden;
  background: var(--layer-2);
}
.app-progress::-webkit-progress-bar {
  background: var(--layer-2);
  border-radius: 999px;
}
.app-progress::-webkit-progress-value {
  background: var(--brand-gradient);
  border-radius: 999px;
  transition: width 260ms ease;
}
.app-progress::-moz-progress-bar {
  background: var(--brand-gradient);
  border-radius: 999px;
}
.app-progress:indeterminate {
  background: var(--brand-gradient);
}
</style>
