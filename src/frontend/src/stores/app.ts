import { computed, reactive } from "vue";
import { requestJson } from "../api/client";
import type { BootstrapResponse, SchedulerState, WsEvent } from "../api/schemas";
import { WsClient } from "../api/ws";

export type ThemeMode = "system" | "light" | "dark";

export interface OpenPage {
  id: string;
  title: string;
  kind: string;
  props: Record<string, unknown>;
}

export interface ToastItem {
  id: number;
  message: string;
  level: "info" | "error";
}

const emptyScheduler = (): SchedulerState => ({ pools: [], phase_order: [], phases: [] });

const state = reactive({
  bootstrap: null as BootstrapResponse | null,
  schedulerState: emptyScheduler(),
  selectedClassId: "",
  openPages: [] as OpenPage[],
  activePageId: "",
  themeMode: "system" as ThemeMode,
  paletteOpen: false,
  toasts: [] as ToastItem[],
});

let nextToastId = 1;
let ws: WsClient | null = null;

function isSchedulerState(value: unknown): value is SchedulerState {
  if (!value || typeof value !== "object") return false;
  const record = value as Record<string, unknown>;
  return (
    Array.isArray(record.pools) && Array.isArray(record.phase_order) && Array.isArray(record.phases)
  );
}

function applyTheme(mode: ThemeMode): void {
  document.documentElement.dataset.theme = mode;
  localStorage.setItem("theme", mode);
}

function toast(message: string, level: ToastItem["level"] = "info"): void {
  const item = { id: nextToastId++, message, level };
  state.toasts.push(item);
  window.setTimeout(() => {
    const index = state.toasts.findIndex((candidate) => candidate.id === item.id);
    if (index >= 0) state.toasts.splice(index, 1);
  }, 4_000);
}

function handleWs(event: WsEvent): void {
  if (event.type === "scheduler.updated" && isSchedulerState(event.payload)) {
    state.schedulerState = event.payload;
  }
  if (event.type === "toast") {
    const message = event.payload.message;
    if (typeof message === "string") toast(message);
  }
}

export const appStore = {
  state,
  activePage: computed(
    () => state.openPages.find((page) => page.id === state.activePageId) ?? null,
  ),
  async loadBootstrap(): Promise<BootstrapResponse> {
    const data = await requestJson<BootstrapResponse>("GET", "/api/bootstrap");
    state.bootstrap = data;
    if (isSchedulerState(data.scheduler)) state.schedulerState = data.scheduler;
    if (!state.selectedClassId) state.selectedClassId = data.classes[0]?.class_id ?? "";
    return data;
  },
  connectWebSocket(): void {
    if (ws) return;
    ws = new WsClient();
    ws.subscribe(handleWs);
    ws.connect();
  },
  disconnectWebSocket(): void {
    ws?.close();
    ws = null;
  },
  selectClass(classId: string): void {
    state.selectedClassId = classId;
  },
  openPage(page: OpenPage): void {
    const existing = state.openPages.findIndex((candidate) => candidate.id === page.id);
    if (existing >= 0) state.openPages.splice(existing, 1, page);
    else state.openPages.push(page);
    state.activePageId = page.id;
  },
  closePage(pageId: string): void {
    const index = state.openPages.findIndex((page) => page.id === pageId);
    if (index < 0) return;
    state.openPages.splice(index, 1);
    if (state.activePageId === pageId) state.activePageId = state.openPages.at(-1)?.id ?? "";
  },
  setTheme(mode: ThemeMode): void {
    state.themeMode = mode;
    applyTheme(mode);
  },
  initializeTheme(): void {
    const saved = localStorage.getItem("theme");
    const mode: ThemeMode = saved === "light" || saved === "dark" ? saved : "system";
    state.themeMode = mode;
    applyTheme(mode);
  },
  toast,
};
