<script setup lang="ts">
import { onMounted, ref } from "vue";
import { requestJson } from "../../api/client";
interface Provider {
  id: string;
  base_url?: string;
  api?: string;
  auth?: string;
  configured?: boolean;
}
interface Model {
  id: string;
  name?: string;
  provider?: string;
  capabilities?: string[];
  pricing?: unknown;
}
interface Role {
  id: string;
  title?: string;
  provider?: string;
  model?: string;
}
interface Catalog {
  providers: Provider[];
  models: Model[];
  roles: Role[];
}
const catalog = ref<Catalog>({ providers: [], models: [], roles: [] });
const message = ref(""),
  error = ref(""),
  id = ref(""),
  baseUrl = ref(""),
  key = ref(""),
  auth = ref("apiKey"),
  api = ref("openai-completions"),
  selected = ref("");
async function load(): Promise<void> {
  catalog.value = await requestJson<Catalog>("GET", "/api/llm");
}
async function save(): Promise<void> {
  error.value = "";
  try {
    const result = await requestJson<{ ok: boolean; message?: string }>(
      "POST",
      "/api/llm/providers",
      {
        provider_id: id.value || null,
        values: {
          provider: id.value,
          base_url: baseUrl.value,
          api: api.value,
          auth: auth.value,
          key: key.value,
        },
      },
    );
    message.value = result.message ?? "已保存";
    key.value = "";
    await load();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}
async function remove(provider: Provider): Promise<void> {
  await requestJson("DELETE", `/api/llm/providers/${encodeURIComponent(provider.id)}`);
  await load();
}
async function setRole(role: Role): Promise<void> {
  if (selected.value)
    await requestJson("PUT", `/api/llm/roles/${encodeURIComponent(role.id)}`, {
      selector: selected.value,
    });
  await load();
}
onMounted(() => {
  void load().catch((e: unknown) => {
    error.value = e instanceof Error ? e.message : String(e);
  });
});
</script>
<template>
  <section class="llm-settings">
    <h2>模型提供方</h2>
    <p>当前后端未提供 LLM HTTP 路由，因此此区域不发送未定义的 API 请求。</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <p>{{ message }}</p>
    <div v-for="provider in catalog.providers" :key="provider.id" class="provider">
      <strong>{{ provider.id }}</strong><span>{{ provider.base_url }}</span
      ><span>{{ provider.configured ? "已配置凭据" : "未配置凭据" }}</span
      ><button type="button" @click="remove(provider)">删除</button>
      <ul>
        <li
          v-for="model in catalog.models.filter((item) => item.provider === provider.id)"
          :key="model.id"
        >
          {{ model.name || model.id }} · {{ model.capabilities?.join(", ") }} ·
          {{ model.pricing ? JSON.stringify(model.pricing) : "价格未提供" }}
        </li>
      </ul>
    </div>
    <h3>添加或更新提供方</h3>
    <form @submit.prevent="save">
      <input v-model="id" placeholder="提供方 ID" required>
      <input v-model="baseUrl" placeholder="API 地址"><input v-model="api" placeholder="API 类型">
      <input v-model="auth" placeholder="认证类型">
      <input v-model="key" type="password" placeholder="API 密钥">
      <button type="submit">保存提供方</button>
    </form>
    <h3>角色模型</h3>
    <div v-for="role in catalog.roles" :key="role.id" class="role">
      <label
        >{{ role.title || role.id
        }}<select v-model="selected">
          <option value="">选择模型</option>
          <option
            v-for="model in catalog.models"
            :key="`${model.provider}/${model.id}`"
            :value="`${model.provider}/${model.id}`"
          >
            {{ model.provider }}/{{ model.name || model.id }}
          </option>
        </select></label
      ><button type="button" @click="setRole(role)">保存角色</button>
    </div>
  </section>
</template>
<style scoped>
.llm-settings {
  padding: 1rem;
  color: var(--color-text);
}
.provider,
.role {
  padding: 0.75rem;
  border-bottom: 1px solid var(--color-border);
  display: grid;
  gap: 0.5rem;
}
.provider span {
  color: var(--color-muted);
}
form {
  display: grid;
  gap: 0.5rem;
  margin: 1rem 0;
}
input,
select {
  padding: 0.5rem;
}
ul {
  margin: 0.25rem 0;
}
</style>
