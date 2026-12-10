<script setup lang="ts">
import { computed } from "vue";
import katex from "katex";
import "katex/dist/katex.min.css";

const props = defineProps<{ source: string }>();

function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function inline(value: string): string {
  const math: string[] = [];
  let text = value.replace(
    /\$\$([\s\S]+?)\$\$|\\\(([\s\S]+?)\\\)/g,
    (_match, display: string | undefined, compact: string | undefined) => {
      const source = display ?? compact ?? "";
      const html = katex.renderToString(source, {
        displayMode: display !== undefined,
        throwOnError: false,
        output: "html",
      });
      const index = math.push(html) - 1;
      return `@@MATH_${index}@@`;
    },
  );
  text = escapeHtml(text);
  text = text.replace(/`([^`]+)`/g, "<code>$1</code>");
  text = text
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>");
  text = text.replace(
    /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a href="$2" rel="noopener noreferrer">$1</a>',
  );
  return text.replace(/@@MATH_(\d+)@@/g, (match, index: string) => math[Number(index)] ?? match);
}

function render(source: string): string {
  const lines = source.replaceAll("\r\n", "\n").split("\n");
  const output: string[] = [];
  let paragraph: string[] = [];
  let list: "ul" | "ol" | "" = "";
  let fence = false;
  let code: string[] = [];
  const flushParagraph = () => {
    if (paragraph.length) output.push(`<p>${paragraph.map(inline).join("<br>")}</p>`);
    paragraph = [];
  };
  const flushList = () => {
    if (list) output.push(`</${list}>`);
    list = "";
  };
  for (const line of lines) {
    if (line.trimStart().startsWith("```")) {
      flushParagraph();
      flushList();
      if (fence) {
        output.push(`<pre><code>${escapeHtml(code.join("\n"))}</code></pre>`);
        code = [];
      } else fence = true;
      continue;
    }
    if (fence) {
      code.push(line);
      continue;
    }
    const heading = /^(#{1,6})\s+(.+)$/.exec(line);
    const bullet = /^\s*[-*+]\s+(.+)$/.exec(line);
    const numbered = /^\s*\d+[.)]\s+(.+)$/.exec(line);
    if (!line.trim()) {
      flushParagraph();
      flushList();
      continue;
    }
    if (heading) {
      flushParagraph();
      flushList();
      const level = heading[1]?.length ?? 1;
      output.push(`<h${level}>${inline(heading[2] ?? "")}</h${level}>`);
      continue;
    }
    if (line.trim() === "---" || line.trim() === "***") {
      flushParagraph();
      flushList();
      output.push("<hr>");
      continue;
    }
    if (bullet || numbered) {
      flushParagraph();
      const next = bullet ? "ul" : "ol";
      if (list !== next) {
        flushList();
        list = next;
        output.push(`<${list}>`);
      }
      output.push(`<li>${inline(bullet?.[1] ?? numbered?.[1] ?? "")}</li>`);
      continue;
    }
    flushList();
    paragraph.push(line);
  }
  if (fence) output.push(`<pre><code>${escapeHtml(code.join("\n"))}</code></pre>`);
  flushParagraph();
  flushList();
  return output.join("");
}

const html = computed(() => render(props.source));
</script>

<template>
  <div class="markdown-view" v-html="html" />
</template>

<style scoped>
.markdown-view {
  line-height: 1.7;
  overflow-wrap: anywhere;
}
.markdown-view :deep(h1),
.markdown-view :deep(h2),
.markdown-view :deep(h3) {
  margin: 1.15em 0 0.55em;
}
.markdown-view :deep(p) {
  margin: 0.55em 0;
}
.markdown-view :deep(pre) {
  overflow-x: auto;
  padding: 0.8em;
  background: var(--surface-muted, #f3f4f6);
  border-radius: 0.4em;
}
.markdown-view :deep(code) {
  font-family: var(--font-mono, monospace);
}
.markdown-view :deep(blockquote) {
  margin-left: 0;
  padding-left: 1em;
  border-left: 3px solid var(--border, #ccc);
}
.markdown-view :deep(.katex-display) {
  overflow-x: auto;
  overflow-y: hidden;
}
</style>
