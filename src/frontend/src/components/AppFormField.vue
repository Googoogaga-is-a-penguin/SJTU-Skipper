<script setup lang="ts">
defineProps<{
  id: string;
  label: string;
  description?: string | undefined;
  checkbox?: boolean;
  compact?: boolean;
}>();
</script>

<template>
  <div class="app-form-field" :class="{ checkbox, compact }">
    <label :for="id">{{ label }}</label>
    <div class="field-control"><slot /></div>
    <p v-if="description" :id="`${id}-hint`" class="field-hint">{{ description }}</p>
    <slot name="status" />
  </div>
</template>

<style scoped>
.app-form-field {
  display: grid;
  justify-items: start;
  gap: 6px;
  width: 100%;
  max-width: 42rem;
  margin-block: 16px;
}
label {
  font-weight: 500;
  line-height: 1.5;
}
.field-control {
  min-width: 0;
  width: 100%;
}
.field-control :deep(input:not([type="checkbox"])),
.field-control :deep(textarea),
.field-control :deep(.app-dropdown-trigger) {
  width: 100%;
}
.compact .field-control {
  max-width: 12ch;
}
.checkbox {
  grid-template-columns: 18px minmax(0, 1fr);
  column-gap: 10px;
}
.checkbox label {
  grid-column: 2;
  grid-row: 1;
}
.checkbox .field-control {
  grid-column: 1;
  grid-row: 1;
  padding-top: 2px;
}
.checkbox .field-control :deep(input) {
  display: block;
  width: 18px;
  height: 18px;
  margin: 0;
  accent-color: var(--accent);
}
.field-hint {
  margin: 0;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.5;
}
.checkbox .field-hint {
  grid-column: 2;
}
</style>
