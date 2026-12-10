<script setup lang="ts">
import { computed } from "vue";
import { Monitor, Moon, PanelLeft, PanelRight, SquareTerminal, Sun } from "@lucide/vue";
import AppDropdown from "./AppDropdown.vue";
import AppSelect from "./AppSelect.vue";
import {
  pages,
  commands,
  type CommandRegistration,
  type PageRegistration,
} from "../core/pluginRegistry";
import { appStore } from "../stores/app";
const emit = defineEmits<{ togglePanel: [side: "left" | "right"] }>();

const theme = computed(() => appStore.state.themeMode);
const themeOptions = [
  { value: "system", label: "系统", icon: Monitor },
  { value: "light", label: "浅色", icon: Sun },
  { value: "dark", label: "深色", icon: Moon },
] as const;
const refreshCommand = computed(() => commands.find((item) => item.id === "input.refresh"));
const menuGroups = [
  { id: "course", title: "课程" },
  { id: "view", title: "视图" },
  { id: "debug", title: "调试" },
] as const;
function openPage(page: PageRegistration): void {
  appStore.openPage({ id: page.id, title: page.title, kind: page.id, props: {} });
}
async function runCommand(command: CommandRegistration): Promise<void> {
  try {
    await command.run();
  } catch (error) {
    appStore.toast(error instanceof Error ? error.message : String(error), "error");
  }
}
</script>

<template>
  <header class="navbar">
    <a class="brand" href="/" aria-label="SJTU-Skipper 首页"
      ><img src="/static/favicon.svg" width="24" height="24" alt=""><span>SJTU-Skipper</span></a
    >
    <div class="drawer-actions">
      <button type="button" @click="emit('togglePanel', 'left')">
        <PanelLeft :size="16" aria-hidden="true" />课程
      </button><button type="button" @click="emit('togglePanel', 'right')">
        <PanelRight :size="16" aria-hidden="true" />详情
      </button>
    </div>
    <nav class="page-menu" aria-label="页面菜单">
      <AppDropdown
        v-for="group in menuGroups"
        :key="group.id"
        :title="group.title"
        :show-chevron="false"
        compact
      >
        <button
          v-for="page in pages.filter((item) => item.menu === group.id)"
          :key="page.id"
          type="button"
          @click="openPage(page)"
        >
          <component :is="page.icon" :size="16" aria-hidden="true" />
          {{ page.title }}
        </button>
        <button
          v-if="group.id === 'course' && refreshCommand"
          type="button"
          @click="runCommand(refreshCommand)"
        >
          <component :is="refreshCommand.icon" :size="16" aria-hidden="true" />
          {{ refreshCommand.title }}
        </button>
        <template v-if="group.id === 'view'"
          ><button type="button" @click="emit('togglePanel', 'left')">
            <PanelLeft :size="16" aria-hidden="true" />切换课程面板
          </button><button type="button" @click="emit('togglePanel', 'right')">
            <PanelRight :size="16" aria-hidden="true" />切换详情面板
          </button></template
        >
      </AppDropdown>
    </nav>
    <span class="spacer"></span>
    <AppSelect
      :model-value="theme"
      :options="themeOptions"
      aria-label="主题"
      compact
      @update:model-value="appStore.setTheme($event)"
    />
    <button type="button" aria-label="打开命令面板" @click="appStore.state.paletteOpen = true">
      <SquareTerminal :size="16" aria-hidden="true" />命令
    </button>
  </header>
</template>

<style scoped>
.navbar {
  display: flex;
  flex-shrink: 0;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-height: 56px;
  padding: 8px 16px;
  background: var(--layer);
}
.brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-right: 12px;
  white-space: nowrap;
  text-decoration: none;
  font-size: 16px;
  font-weight: 600;
  letter-spacing: -0.015em;
}
.brand span {
  background: var(--brand-text-gradient);
  background-clip: text;
  color: transparent;
}
.page-menu {
  display: flex;
  flex-wrap: wrap;
  gap: 2px;
}
button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 34px;
  border: 0;
  border-radius: 999px;
  padding: 6px 12px;
  background: transparent;
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
}
button:hover {
  color: var(--fg);
  background: var(--hover);
}
.spacer {
  flex: 1;
}
.drawer-actions {
  display: none;
}
@media (max-width: 1023px) {
  .drawer-actions {
    display: flex;
  }
  .page-menu {
    display: none;
  }
}
@media (max-width: 480px) {
  .navbar {
    padding: 6px 8px;
    gap: 2px;
  }
  .brand {
    margin-right: 2px;
    font-size: 14px;
  }
  .brand img {
    width: 20px;
  }
  button {
    padding-inline: 8px;
  }
}
</style>
