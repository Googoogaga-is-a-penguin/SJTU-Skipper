<script setup lang="ts">
defineProps<{ title?: string }>();
</script>

<template>
  <section class="app-panel">
    <header v-if="title || $slots.header || $slots.actions" class="panel-heading">
      <slot name="header"><h2>{{ title }}</h2></slot>
      <div v-if="$slots.actions" class="panel-actions"><slot name="actions" /></div>
    </header>
    <slot />
  </section>
</template>

<style scoped>
.app-panel {
  min-width: 0;
  padding: 16px;
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
  background: var(--surface);
  box-shadow: var(--shadow-sm);
}
.panel-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 16px;
}
.panel-heading h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}
.panel-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
</style>
