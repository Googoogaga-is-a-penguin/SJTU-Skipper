<script setup lang="ts">
import { Logs } from "@lucide/vue";
import AppButton from "./AppButton.vue";
import { appStore } from "../stores/app";

const props = defineProps<{ classId: string; phase: string; stepId: string }>();
function open(): void {
  appStore.openPage({
    id: `agent:${props.classId}:${props.phase}:${props.stepId}`,
    title: "Agent 日志",
    kind: "agent-log",
    props: { classId: props.classId, phase: props.phase, stepId: props.stepId },
  });
}
</script>

<template>
  <AppButton :icon="Logs" variant="text" type="button" @click="open"><slot /></AppButton>
</template>
