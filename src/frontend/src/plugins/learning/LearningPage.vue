<script setup lang="ts">
import { onMounted, ref } from "vue";
import { requestJson } from "../../api/client";
interface Assessment {
  id?: number;
  topic: string;
  level: string;
  evidence: string;
  score?: number;
}
const rows = ref<Assessment[]>([]),
  query = ref(""),
  topic = ref(""),
  evidence = ref(""),
  level = ref("unfamiliar"),
  error = ref("");
async function search(): Promise<void> {
  try {
    rows.value = await requestJson<Assessment[]>(
      "GET",
      `/api/learning?q=${encodeURIComponent(query.value)}`,
    );
    error.value = "";
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}
async function save(): Promise<void> {
  await requestJson("POST", "/api/learning", {
    topic: topic.value,
    level: level.value,
    evidence: evidence.value,
  });
  topic.value = "";
  evidence.value = "";
  await search();
}
async function remove(row: Assessment): Promise<void> {
  if (row.id !== undefined) {
    await requestJson("DELETE", `/api/learning/${row.id}`);
    await search();
  }
}
onMounted(() => {
  void search();
});
</script>
<template>
  <main class="learning-page">
    <h1>学情</h1>
    <form @submit.prevent="save">
      <input v-model="topic" aria-label="知识点" placeholder="知识点" required>
      <select v-model="level" aria-label="掌握程度">
        <option value="unfamiliar">不了解</option>
        <option value="impression">能说出用途，细节不清楚</option>
        <option value="understand">看得懂给出的推导</option>
        <option value="proficient">能独立运用</option>
      </select><textarea v-model="evidence" aria-label="判断依据" placeholder="判断依据" required />
      <button type="submit">记录学情</button>
    </form>
    <form class="search" @submit.prevent="search">
      <input v-model="query" aria-label="搜索学情" placeholder="搜索知识点">
      <button type="submit">搜索</button>
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
    <article v-for="row in rows" :key="row.id ?? row.topic">
      <strong>{{ row.topic }}</strong><span>{{ row.level }}</span>
      <p>{{ row.evidence }}</p>
      <button type="button" @click="remove(row)">删除</button>
    </article>
  </main>
</template>
<style scoped>
.learning-page {
  padding: 1rem;
  color: var(--color-text);
}
form {
  display: grid;
  gap: 0.5rem;
  margin-bottom: 1rem;
}
input,
select,
textarea {
  padding: 0.5rem;
}
article {
  padding: 0.75rem;
  border-bottom: 1px solid var(--color-border);
}
article span {
  margin-left: 0.75rem;
  color: var(--color-muted);
}
article p {
  white-space: pre-wrap;
}
</style>
