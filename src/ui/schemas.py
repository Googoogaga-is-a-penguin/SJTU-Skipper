from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class CommandItem(ApiModel):
    id: str
    title: str = ""
    description: str = ""


class PoolInfo(ApiModel):
    id: str
    title: str = ""
    default_limit: int = 1
    limit: int = 1
    used: int = 0


class PhaseKey(ApiModel):
    class_id: str
    phase: str


class ClassSummary(ApiModel):
    class_id: str = ""
    title: str = ""
    state: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)


class PoolStatus(PoolInfo):
    pass


class StepDetail(ApiModel):
    id: str
    state: str = "pending"
    error: str | None = None
    quota: dict[str, int] = Field(default_factory=dict)
    reads: list[Any] = Field(default_factory=list)
    writes: list[str] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class StepGroupDetail(ApiModel):
    id: str
    state: str = "pending"
    depends_on: list[str] = Field(default_factory=list)
    steps: list[StepDetail] = Field(default_factory=list)


class PhaseDetail(ApiModel):
    class_id: str
    phase: str
    state: str = "pending"
    depends_on: list[str] = Field(default_factory=list)
    groups: list[StepGroupDetail] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class SchedulerState(ApiModel):
    pools: list[PoolInfo] = Field(default_factory=list)
    phase_order: list[PhaseKey] = Field(default_factory=list)
    phases: list[PhaseDetail] = Field(default_factory=list)


class BootstrapResponse(ApiModel):
    plugins: list[str] = Field(default_factory=list)
    commands: list[CommandItem] = Field(default_factory=list)
    pools: list[PoolInfo] = Field(default_factory=list)
    classes: list[ClassSummary] = Field(default_factory=list)
    scheduler: SchedulerState | dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] = Field(default_factory=dict)


class ReorderPhasesRequest(ApiModel):
    order: list[PhaseKey]


class CourseTreeResponse(ApiModel):
    classes: list[ClassSummary] = Field(default_factory=list)
    tree: Any = None


class StartClassRequest(ApiModel):
    mode: Literal["prepare", "note", "full"] = "full"


class ManualSourceRequest(ApiModel):
    title: str
    source: str
    kind: str = "recording"
    auto_note: bool = True


class ClassDocumentsResponse(ApiModel):
    published: list[Any] = Field(default_factory=list)
    chunks: list[Any] = Field(default_factory=list)
    drafts: list[Any] = Field(default_factory=list)


class DocumentContentResponse(ApiModel):
    content: str = ""
    markdown: str = ""
    toc: list[Any] = Field(default_factory=list)
    qa_items: list[Any] = Field(default_factory=list)
    readonly: bool = False


class QaItem(ApiModel):
    id: str
    parent_qa_id: str | None = None
    target_path: str = ""
    anchor_quote: str = ""
    before: str = ""
    after: str = ""
    question: str = ""
    answer: str = ""
    intensity: str = ""
    status: str = "pending"
    collapsed: bool = False


class NoteGenerateRequest(ApiModel):
    instruction: str | None = None
    resume_session: bool = False


class AskRequest(ApiModel):
    question: str
    parent_qa_id: str | None = None
    target_path: str = ""
    anchor_quote: str = ""
    before: str = ""
    after: str = ""
    intensity: str = "normal"


class CollapseRequest(ApiModel):
    collapsed: bool


class SttFeedResponse(ApiModel):
    entries: list[Any] = Field(default_factory=list)


class VlmFeedResponse(ApiModel):
    entries: list[Any] = Field(default_factory=list)


class SettingsGroup(ApiModel):
    name: str
    items: list[dict[str, Any]] = Field(default_factory=list)


class SettingsResponse(ApiModel):
    groups: list[SettingsGroup] = Field(default_factory=list)
    values: dict[str, Any] = Field(default_factory=dict)


class SettingsUpdateRequest(ApiModel):
    values: dict[str, Any] = Field(default_factory=dict)


class ModelDef(ApiModel):
    id: str = Field(min_length=1)
    name: str | None = None
    api: str | None = None
    baseUrl: str | None = None
    reasoning: bool | None = None
    input: list[Literal["text", "image"]] | None = None
    contextWindow: int | None = None
    maxContextWindow: int | None = None
    maxTokens: int | None = None
    cost: dict[str, float] | None = None
    headers: dict[str, str] | None = None
    compat: dict[str, Any] | None = None
    thinking: dict[str, Any] | None = None


class LlmProvider(ApiModel):
    id: str
    api: str
    auth: Literal["apiKey", "oauth", "none"]
    baseUrl: str
    configured: bool
    source: Literal["config", "project"]
    models: list[ModelDef]


class LlmRoleDefinition(ApiModel):
    id: str
    title: str
    input: list[Literal["text", "image"]]


class LlmResolvedRole(ApiModel):
    provider: str
    model: str
    thinkingLevel: str | None = None


class LlmRoleError(ApiModel):
    selector: str
    error: str


class LlmLoginState(ApiModel):
    provider: str
    uri: str
    code: str
    valid_for: float


class LlmCatalogResponse(ApiModel):
    providers: list[LlmProvider] = Field(default_factory=list)
    role_definitions: list[LlmRoleDefinition] = Field(default_factory=list)
    definitions: dict[str, Any] = Field(default_factory=dict)
    definition_schema: dict[str, Any] = Field(default_factory=dict)
    selectors: dict[str, str] = Field(default_factory=dict)
    roles: dict[str, LlmResolvedRole] = Field(default_factory=dict)
    role_errors: dict[str, LlmRoleError] = Field(default_factory=dict)
    login: LlmLoginState | None = None
    login_status: str = ""


class ProviderSaveRequest(ApiModel):
    id: str = Field(min_length=1)
    base_url: str | None = None
    api: str | None = None
    auth: Literal["apiKey", "oauth", "none"] | None = None
    models: list[ModelDef] | None = None


class LlmProviderRequest(ApiModel):
    provider: str = Field(min_length=1)


class LlmModelsRequest(LlmProviderRequest):
    models: list[ModelDef]


class LlmRoleRequest(ApiModel):
    role: str = Field(min_length=1)
    selector: str = Field(min_length=1)


class LlmCredentialsRequest(LlmProviderRequest):
    api_key: str = Field(min_length=1)


class LlmDiscoverResponse(ApiModel):
    base_url: str
    models: list[ModelDef]


class LlmLoginResponse(ApiModel):
    ok: bool
    message: str = ""
    login: LlmLoginState | None = None
    login_status: str = ""


class LearningUpsertRequest(ApiModel):
    topic: str
    level: str = ""
    evidence: str = ""


class PreferenceCreateRequest(ApiModel):
    scope: Literal["ask", "notes"]
    text: str


class PreferenceResolveRequest(ApiModel):
    accept: bool


class AgentLogResponse(ApiModel):
    blocks: list[Any] = Field(default_factory=list)
    entries: list[Any] = Field(default_factory=list)


class AgentMessageRequest(ApiModel):
    message: str


class WsEvent(ApiModel):
    type: Literal[
        "scheduler.updated",
        "agent.log.updated",
        "reader.updated",
        "stt.updated",
        "vlm.updated",
        "settings.updated",
        "toast",
    ]
    payload: dict[str, Any] = Field(default_factory=dict)
