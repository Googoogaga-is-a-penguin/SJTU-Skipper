<script setup lang="ts">
import { readerNavigation, jumpToHeading } from "./navigation";
import AppPanel from "../../components/AppPanel.vue";
</script>
<template>
  <AppPanel class="reader-toc" title="目录">
    <p v-if="!readerNavigation.items.length">打开笔记后，标题目录会显示在这里．</p>
    <nav v-else :aria-label="readerNavigation.title">
      <button
        v-for="item in readerNavigation.items"
        :key="item.id"
        type="button"
        :style="{ paddingInlineStart: `${0.6 + (item.level - 1) * 0.8}rem` }"
        @click="jumpToHeading(item.id)"
      >
        {{ item.title }}
      </button>
    </nav>
  </AppPanel>
</template>
<style scoped>
p {
  color: var(--muted);
}
nav {
  display: grid;
  gap: 0.2rem;
}
button {
  border: 0;
  text-align: left;
  background: transparent;
  line-height: 1.5;
  padding-block: 0.4rem;
}
button:hover {
  background: var(--surface-subtle);
}
</style>
