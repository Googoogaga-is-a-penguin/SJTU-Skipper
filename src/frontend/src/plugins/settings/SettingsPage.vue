<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { requestJson } from "../../api/client";
import type { SettingDefinition, SettingsGroup, SettingsResponse } from "../../api/schemas";

const schema = ref<SettingsGroup[]>([]);
const values = reactive<Record<string, unknown>>({});
const busy = ref(false);
const error = ref("");
const groups = computed(() =>
  schema.value
    .map((group) => ({
      name: group.name,
      items: group.items.filter((item) => !item.hidden && isVisible(item)),
    }))
    .filter((group) => group.items.length > 0),
);
function isVisible(item: SettingDefinition): boolean {
  const condition = item.visible_when;
  if (!condition) return true;
  return condition.values.includes(values[condition.key]);
}
function hasValue(value: unknown): boolean {
  return value !== null && value !== undefined;
}
function applySettings(response: SettingsResponse): void {
  schema.value = response.groups;
  for (const key of Object.keys(values)) delete values[key];
  Object.assign(values, response.values);
  for (const group of response.groups)
    for (const item of group.items) if (!(item.key in values)) values[item.key] = item.default;
}
async function load(): Promise<void> {
  applySettings(await requestJson<SettingsResponse>("GET", "/api/settings"));
}
async function save(): Promise<void> {
  busy.value = true;
  error.value = "";
  try {
    applySettings(
      await requestJson<SettingsResponse>("PUT", "/api/settings", { values: { ...values } }),
    );
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    busy.value = false;
  }
}
onMounted(() => {
  void load().catch((cause: unknown) => {
    error.value = cause instanceof Error ? cause.message : String(cause);
  });
});
</script>

<template>
  <main class="settings-page">
    <header>
      <h1>设置</h1>
      <button type="button" :disabled="busy" @click="save">保存设置</button>
    </header>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <section v-for="{ name, items } in groups" :key="name" class="group">
      <h2>{{ name }}</h2>
      <label v-for="item in items" :key="item.key" class="field">
        <span class="label"
          >{{ item.label }}<small v-if="item.description">{{ item.description }}</small></span
        >
        <input
          v-if="item.type === 'bool'"
          v-model="values[item.key]"
          type="checkbox"
          :disabled="item.readonly"
        >
        <select
          v-else-if="item.type === 'select'"
          v-model="values[item.key]"
          :disabled="item.readonly"
        >
          <option v-for="option in item.options" :key="String(option.value)" :value="option.value">
            {{ option.label }}
          </option>
        </select>
        <textarea
          v-else-if="item.type === 'text' || item.type === 'json'"
          v-model="values[item.key]"
          :placeholder="item.placeholder"
          :readonly="item.readonly"
        />
        <input
          v-else
          v-model="values[item.key]"
          :type="
            item.secret
              ? 'password'
              : item.type === 'int' || item.type === 'float'
                ? 'number'
                : 'text'
          "
          :step="item.type === 'float' ? 'any' : undefined"
          :placeholder="item.placeholder"
          :readonly="item.readonly"
        >
        <small v-if="item.nullable && !hasValue(values[item.key])" class="nullable">未设置</small>
      </label>
    </section>
  </main>
</template>

<style scoped>
.settings-page {
  padding: 1.25rem;
  color: var(--color-text);
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
h1 {
  font-size: 1.35rem;
}
.group {
  margin: 1.5rem 0;
  padding: 1rem;
  border: 1px solid var(--color-border);
  border-radius: 0.5rem;
}
h2 {
  margin-top: 0;
  font-size: 1.05rem;
}
.field {
  display: grid;
  grid-template-columns: minmax(12rem, 1fr) minmax(14rem, 2fr);
  gap: 0.75rem;
  align-items: start;
  padding: 0.65rem 0;
}
.label {
  font-weight: 600;
}
small {
  display: block;
  margin-top: 0.25rem;
  color: var(--color-muted);
  font-weight: 400;
}
input:not([type="checkbox"]),
select,
textarea {
  width: 100%;
  padding: 0.5rem;
}
textarea {
  min-height: 5rem;
  resize: vertical;
}
.error {
  color: var(--color-danger);
}
@media (max-width: 640px) {
  .field {
    grid-template-columns: 1fr;
  }
}
</style>
