<script setup lang="ts">
const props = defineProps<{ title: string; disabled?: boolean }>();
const emit = defineEmits<{ select: [id: string] }>();
</script>

<template>
  <details class="dropdown" :class="{ disabled: props.disabled }">
    <summary :aria-disabled="props.disabled ? 'true' : 'false'">{{ props.title }} ▾</summary>
    <div class="menu"><slot :select="(id: string) => emit('select', id)" /></div>
  </details>
</template>

<style scoped>
.dropdown {
  position: relative;
}
summary {
  list-style: none;
  width: fit-content;
  padding: 0.4rem 0.6rem;
  border: 1px solid var(--color-border);
  border-radius: 0.35rem;
  cursor: pointer;
}
summary::-webkit-details-marker {
  display: none;
}
.disabled summary {
  opacity: 0.55;
  pointer-events: none;
}
.menu {
  position: absolute;
  z-index: 2;
  display: grid;
  gap: 0.2rem;
  min-width: 100%;
  padding: 0.35rem;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: 0.35rem;
  box-shadow: 0 0.3rem 1rem #0002;
}
:deep(.menu button) {
  text-align: left;
  white-space: nowrap;
}
</style>
