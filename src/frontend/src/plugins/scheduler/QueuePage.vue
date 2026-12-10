<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import type { PhaseDetail, PhaseKey, PoolInfo, SchedulerState } from "../../api/schemas";
import { requestJson } from "../../api/client";
import { appStore } from "../../stores/app";

const state = ref<SchedulerState>({ pools: [], phase_order: [], phases: [] });
const error = ref("");
const busy = ref(false);
const phases = computed(() =>
  state.value.phase_order
    .map((key) =>
      state.value.phases.find(
        (phase) => phase.class_id === key.class_id && phase.phase === key.phase,
      ),
    )
    .filter((phase): phase is PhaseDetail => phase !== undefined),
);
let socket: WebSocket | undefined;

async function refresh() {
  try {
    state.value = await requestJson<SchedulerState>("GET", "/api/scheduler/state");
    error.value = "";
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  }
}
async function reorder(index: number, offset: number) {
  const next = [...state.value.phase_order];
  const target = index + offset;
  if (target < 0 || target >= next.length || busy.value) return;
  [next[index], next[target]] = [next[target] as PhaseKey, next[index] as PhaseKey];
  await mutate("POST", "/api/scheduler/phases/reorder", { order: next });
}
async function cancel(phase: PhaseDetail) {
  await mutate(
    "POST",
    `/api/scheduler/phases/${encodeURIComponent(phase.class_id)}/${encodeURIComponent(phase.phase)}/cancel`,
  );
}
async function mutate(method: string, path: string, body?: unknown) {
  busy.value = true;
  try {
    state.value = await requestJson<SchedulerState>(method, path, body);
    error.value = "";
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
function onMessage(event: MessageEvent<string>) {
  try {
    const message = JSON.parse(event.data) as { type?: string; payload?: SchedulerState };
    if (message.type === "scheduler.updated" && message.payload) state.value = message.payload;
  } catch {
    /* Ignore malformed WebSocket frames. */
  }
}
onMounted(() => {
  void refresh();
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  socket = new WebSocket(`${protocol}//${location.host}/ws`);
  socket.addEventListener("message", onMessage);
});
onUnmounted(() => socket?.close());
</script>

<template>
  <main class="queue-page">
    <h1>任务队列</h1>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <section aria-label="资源池状态" class="pools">
      <h2>资源池</h2>
      <p v-if="!state.pools.length">没有资源池状态．请刷新页面重试．</p>
      <div v-for="(pool, index) in state.pools as PoolInfo[]" :key="pool.id" class="pool">
        <strong>{{ pool.title || pool.id }}</strong><span>{{ pool.used }} / {{ pool.limit }}</span>
        <progress
          :max="pool.limit || 1"
          :value="pool.used"
          :aria-label="`${pool.title || pool.id} 使用量`"
        />
      </div>
    </section>
    <section aria-label="任务阶段" class="phases">
      <h2>阶段</h2>
      <p v-if="!phases.length">暂无任务．选择课次后开始处理．</p>
      <article
        v-for="(phase, index) in phases"
        :key="`${phase.class_id}/${phase.phase}`"
        class="phase"
      >
        <header>
          <div>
            <strong>{{ phase.meta.title || phase.phase }}</strong
            ><small>{{ phase.class_id }} · {{ phase.state }}</small>
          </div>
          <div class="actions">
            <button
              type="button"
              :disabled="busy || index === 0"
              aria-label="上移阶段"
              @click="reorder(index, -1)"
            >
              ↑
            </button><button
              type="button"
              :disabled="busy || index === phases.length - 1"
              aria-label="下移阶段"
              @click="reorder(index, 1)"
            >
              ↓
            </button><button
              type="button"
              :disabled="busy || ['completed', 'cancelled', 'failed'].includes(phase.state)"
              @click="cancel(phase)"
            >
              取消
            </button>
          </div>
        </header>
        <ul>
          <li v-for="group in phase.groups" :key="group.id">
            <span>{{ group.id }} · {{ group.state }}</span>
            <ul>
              <li v-for="step in group.steps" :key="step.id">
                <button
                  type="button"
                  v-if="step.meta.agent === true || step.meta.type === 'agent'"
                  class="step-link"
                  @click="
                    appStore.openPage({
                      id: `agent:${phase.class_id}:${phase.phase}:${step.id}`,
                      title: 'Agent 日志',
                      kind: 'agent-log',
                      props: { classId: phase.class_id, phase: phase.phase, stepId: step.id },
                    })
                  "
                >
                  {{ step.meta.title || step.id }} · {{ step.state }}
                </button><span v-else>{{ step.meta.title || step.id }} · {{ step.state }}</span
                ><span v-if="step.error" class="error">{{ step.error }}</span>
              </li>
            </ul>
          </li>
        </ul>
      </article>
    </section>
  </main>
</template>

<style scoped>
.step-link {
  padding: 0;
  border: 0;
  background: none;
  color: inherit;
  text-align: left;
  text-decoration: underline;
  cursor: pointer;
}
</style>
