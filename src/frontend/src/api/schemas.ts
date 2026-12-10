export type JsonPrimitive = string | number | boolean | null;
export type JsonValue = JsonPrimitive | JsonValue[] | { [key: string]: JsonValue };
export type JsonObject = { [key: string]: JsonValue };

export interface CommandItem {
  id: string;
  title: string;
  description: string;
  [key: string]: unknown;
}

export interface PoolInfo {
  id: string;
  title: string;
  default_limit: number;
  limit: number;
  used: number;
  [key: string]: unknown;
}

export type PoolStatus = PoolInfo;

export interface PhaseKey {
  class_id: string;
  phase: string;
  [key: string]: unknown;
}

export interface ClassSummary {
  class_id: string;
  title: string;
  state: string;
  meta: Record<string, unknown>;
  [key: string]: unknown;
}

export interface StepDetail {
  id: string;
  state: string;
  error: string | null;
  quota: Record<string, number>;
  reads: unknown[];
  writes: string[];
  meta: Record<string, unknown>;
  [key: string]: unknown;
}

export interface StepGroupDetail {
  id: string;
  state: string;
  depends_on: string[];
  steps: StepDetail[];
  [key: string]: unknown;
}

export interface PhaseDetail {
  class_id: string;
  phase: string;
  state: string;
  depends_on: string[];
  groups: StepGroupDetail[];
  meta: Record<string, unknown>;
  [key: string]: unknown;
}

export interface SchedulerState {
  pools: PoolInfo[];
  phase_order: PhaseKey[];
  phases: PhaseDetail[];
  [key: string]: unknown;
}

export interface BootstrapResponse {
  plugins?: string[];
  commands: CommandItem[];
  pools: PoolInfo[];
  classes: ClassSummary[];
  scheduler: SchedulerState | Record<string, unknown>;
  settings: Record<string, unknown>;
  [key: string]: unknown;
}

export interface ReorderPhasesRequest {
  order: PhaseKey[];
  [key: string]: unknown;
}

export interface CourseTreeResponse {
  classes: ClassSummary[];
  tree: unknown;
  [key: string]: unknown;
}

export interface StartClassRequest {
  mode: "prepare" | "note" | "full";
  [key: string]: unknown;
}

export interface ManualSourceRequest {
  title: string;
  source: string;
  kind: string;
  auto_note: boolean;
  [key: string]: unknown;
}

export interface ClassDocumentsResponse {
  published: unknown[];
  chunks: unknown[];
  drafts: unknown[];
  [key: string]: unknown;
}

export interface DocumentContentResponse {
  content: string;
  markdown: string;
  toc: unknown[];
  qa_items: unknown[];
  readonly: boolean;
  [key: string]: unknown;
}

export interface QaItem {
  id: string;
  parent_qa_id?: string | null;
  target_path: string;
  anchor_quote: string;
  before: string;
  after: string;
  question: string;
  answer: string;
  intensity: string;
  status: string;
  collapsed: boolean;
  [key: string]: unknown;
}

export interface NoteGenerateRequest {
  instruction?: string | null;
  resume_session: boolean;
  [key: string]: unknown;
}

export interface AskRequest {
  question: string;
  parent_qa_id: string | null;
  target_path: string;
  anchor_quote: string;
  before: string;
  after: string;
  intensity: string;
  [key: string]: unknown;
}

export interface CollapseRequest {
  collapsed: boolean;
  [key: string]: unknown;
}

export interface SttFeedResponse {
  entries: unknown[];
  [key: string]: unknown;
}

export interface VlmFeedResponse {
  entries: unknown[];
  [key: string]: unknown;
}

export interface SettingOption {
  value: unknown;
  label: string;
}

export interface SettingDefinition {
  key: string;
  label: string;
  type: string;
  default: unknown;
  nullable: boolean;
  group: string;
  section: string;
  description: string;
  options: SettingOption[];
  order: number;
  secret: boolean;
  placeholder: string;
  hidden: boolean;
  readonly: boolean;
  visible_when?: { key: string; values: unknown[] } | null;
}

export interface SettingsGroup {
  name: string;
  items: SettingDefinition[];
}

export interface SettingsResponse {
  groups: SettingsGroup[];
  values: Record<string, unknown>;
}

export interface SettingsUpdateRequest {
  values: Record<string, unknown>;
  [key: string]: unknown;
}

export interface ModelDef {
  id: string;
  name?: string;
  contextWindow?: number;
  maxTokens?: number;
  input?: ("text" | "image")[];
  reasoning?: boolean;
  cost?: { input?: number; output?: number; cacheRead?: number; cacheWrite?: number };
  [key: string]: unknown;
}

export interface LlmProvider {
  id: string;
  baseUrl: string;
  api: string;
  auth: "apiKey" | "oauth" | "none";
  configured: boolean;
  source: string;
  models: ModelDef[];
}

export interface LlmRoleDefinition {
  id: string;
  title: string;
  input: ("text" | "image")[];
}

export interface LlmLoginState {
  provider: string;
  uri: string;
  code: string;
  valid_for: number;
}

export interface LlmLoginResponse {
  ok: boolean;
  message: string;
  login: LlmLoginState | null;
  login_status: string;
}

export interface LlmCatalogResponse {
  providers: LlmProvider[];
  role_definitions: LlmRoleDefinition[];
  selectors: Record<string, string>;
  roles: Record<string, { provider: string; model: string; thinkingLevel?: string }>;
  role_errors: Record<string, { selector: string; error: string }>;
  login: LlmLoginState | null;
  login_status: string;
}

export interface ProviderSaveRequest {
  id: string;
  base_url: string;
  api: string;
  auth: LlmProvider["auth"];
  models?: ModelDef[];
}

export interface LearningUpsertRequest {
  topic: string;
  level: string;
  evidence: string;
  [key: string]: unknown;
}

export type PreferenceScope = "ask" | "notes";

export interface PreferenceCreateRequest {
  scope: PreferenceScope;
  text: string;
}

export interface PreferenceValue {
  text: string;
  scopes: PreferenceScope[];
}

export interface PreferenceItem extends PreferenceValue {
  id: string;
}

export interface PreferenceSuggestion {
  id: string;
  before: PreferenceValue | null;
  after: PreferenceValue | null;
}

export interface PreferencesResponse {
  confirmed: PreferenceItem[];
  pending: PreferenceSuggestion[];
}

export interface AgentLogResponse {
  blocks: unknown[];
  entries: unknown[];
  [key: string]: unknown;
}

export interface AgentMessageRequest {
  message: string;
  [key: string]: unknown;
}

export type WsEventType =
  | "scheduler.updated"
  | "agent.log.updated"
  | "reader.updated"
  | "stt.updated"
  | "vlm.updated"
  | "settings.updated"
  | "toast";

export interface WsEvent {
  type: WsEventType;
  payload: Record<string, unknown>;
  [key: string]: unknown;
}
