<script setup lang="ts">
import Hls from "hls.js";
import mpegts from "mpegts.js";
import { onBeforeUnmount, onMounted, ref, watch } from "vue";

const props = defineProps<{ src: string; kind?: "hls" | "mpegts" | "native" }>();
const video = ref<HTMLVideoElement | null>(null);
let hls: Hls | null = null;
let player: mpegts.Player | null = null;
function attach(): void {
  if (!video.value || !props.src) return;
  hls?.destroy();
  hls = null;
  player?.destroy();
  player = null;
  const kind =
    props.kind ??
    (props.src.includes(".m3u8") ? "hls" : props.src.includes(".flv") ? "mpegts" : "native");
  if (kind === "hls" && Hls.isSupported()) {
    hls = new Hls();
    hls.loadSource(props.src);
    hls.attachMedia(video.value);
  } else if (kind === "mpegts" && mpegts.isSupported()) {
    player = mpegts.createPlayer({ type: "flv", url: props.src });
    player.attachMediaElement(video.value);
    player.load();
  } else video.value.src = props.src;
}
watch(() => [props.src, props.kind], attach);
onMounted(attach);
onBeforeUnmount(() => {
  hls?.destroy();
  player?.destroy();
});
</script>

<template
  ><video ref="video" controls playsinline /></template
>

<style scoped>
video {
  display: block;
  width: 100%;
  max-height: 70vh;
  background: #000;
}
</style>
