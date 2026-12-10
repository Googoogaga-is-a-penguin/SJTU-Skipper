<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { commands } from "../core/pluginRegistry";
import { appStore } from "../stores/app";
const query = ref("");
const searchInput = ref<HTMLInputElement | null>(null);
const dialog = ref<HTMLDialogElement | null>(null);
const filtered = computed(() =>
  commands.filter((command) =>
    `${command.title} ${command.description ?? ""}`
      .toLowerCase()
      .includes(query.value.toLowerCase()),
  ),
);
watch(
  () => appStore.state.paletteOpen,
  async (open) => {
    if (open) {
      query.value = "";
      await nextTick();
      dialog.value?.showModal();
      searchInput.value?.focus();
    } else dialog.value?.close();
  },
);
function run(action: (typeof commands)[number]): void {
  appStore.state.paletteOpen = false;
  void action.run();
}
</script>

<template>
  <dialog
    v-if="appStore.state.paletteOpen"
    ref="dialog"
    class="overlay"
    aria-label="命令面板"
    @click.self="appStore.state.paletteOpen = false"
    @keydown.esc="appStore.state.paletteOpen = false"
    @cancel.prevent="appStore.state.paletteOpen = false"
  >
    <section class="palette">
      <input ref="searchInput" v-model="query" placeholder="搜索命令">
      <button v-for="item in filtered" :key="item.id" type="button" @click="run(item)">
        <strong>{{ item.title }}</strong><small>{{ item.description }}</small>
      </button>
      <p v-if="!filtered.length">没有匹配的命令．请更换搜索词．</p>
    </section>
  </dialog>
</template>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  width: 100vw;
  height: 100vh;
  max-width: none;
  max-height: none;
  margin: 0;
  border: 0;
  z-index: 20;
  display: flex;
  justify-content: center;
  align-items: flex-start;
  padding-top: 12vh;
  background: transparent;
}
.overlay::backdrop {
  background: rgb(0 0 0 / 45%);
}
.palette {
  display: flex;
  width: min(620px, 90vw);
  max-height: 70vh;
  flex-direction: column;
  overflow: auto;
  padding: 10px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface);
  box-shadow: 0 12px 36px var(--shadow);
}
input,
button {
  padding: 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--fg);
  text-align: left;
}
input {
  border-bottom: 1px solid var(--border);
  outline: none;
}
button {
  display: flex;
  justify-content: space-between;
  gap: 20px;
  cursor: pointer;
}
button:hover {
  background: var(--accent-soft);
}
small,
p {
  color: var(--muted);
}
</style>
