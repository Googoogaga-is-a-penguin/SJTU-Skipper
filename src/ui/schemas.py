from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.scheduler import FileSpec, TaskState
from core.settings_spec import SettingType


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
    state: TaskState = TaskState.PENDING
    error: str | None = None
    quota: dict[str, int] = Field(default_factory=dict)
    reads: list[FileSpec] = Field(default_factory=list)
    writes: list[str] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class StepGroupDetail(ApiModel):
    id: str
    state: TaskState = TaskState.PENDING
    depends_on: list[str] = Field(default_factory=list)
    steps: list[StepDetail] = Field(default_factory=list)


class PhaseDetail(ApiModel):
    class_id: str
    phase: str
    state: TaskState = TaskState.PENDING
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
    scheduler: SchedulerState = Field(default_factory=SchedulerState)
    settings: dict[str, Any] = Field(default_factory=dict)


class ReorderPhasesRequest(ApiModel):
    order: list[PhaseKey]


class CourseAction(ApiModel):
    action: Literal["input.open_class"]
    value: ClassSource


class ClassSource(ApiModel):
    id: str
    kind: Literal["live", "recording"]
    course: str
    name: str
    label: str
    videos: list[str] = Field(default_factory=list)
    live_id: str | None = None


class CourseClassNode(ApiModel):
    id: str
    label: str
    subtitle: str = ""
    action: CourseAction
    live: bool = False


class CourseNode(ApiModel):
    id: str
    course_id: str
    loaded: bool = False
    label: str
    children: list[CourseClassNode] = Field(default_factory=list)


class CourseTreeResponse(ApiModel):
    classes: list[ClassSummary] = Field(default_factory=list)
    tree: list[CourseNode] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class StartClassRequest(ApiModel):
    auto_note: bool = True


class ManualSourceRequest(ApiModel):
    title: str
    source: str
    kind: Literal["live", "recording"] = "recording"
    auto_note: bool = True


class DocumentVideoRange(ApiModel):
    video_number: int
    start: float
    end: float


class DocEntry(ApiModel):
    key: str
    label: str
    title: str
    path: str
    phase: str
    source_kind: Literal["published", "chunk", "draft"]
    step_id: str | None = None
    start: float | None = None
    end: float | None = None
    video_ranges: list[DocumentVideoRange] = Field(default_factory=list)


class ClassDocumentsResponse(ApiModel):
    published: list[DocEntry] = Field(default_factory=list)
    chunks: list[DocEntry] = Field(default_factory=list)
    drafts: list[DocEntry] = Field(default_factory=list)


class TocItem(ApiModel):
    id: str
    title: str
    level: int


class DocumentContentResponse(ApiModel):
    content: str = ""
    markdown: str = ""
    toc: list[TocItem] = Field(default_factory=list)
    qa_items: list[QaItem] = Field(default_factory=list)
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
    intensity: Literal["instant", "research"] = "instant"
    status: Literal["pending", "done", "error"] = "pending"
    collapsed: bool = False


class NoteGenerateRequest(ApiModel):
    instruction: str | None = None


class AskRequest(ApiModel):
    question: str
    parent_qa_id: str | None = None
    target_path: str = ""
    anchor_quote: str = ""
    before: str = ""
    after: str = ""
    intensity: Literal["instant", "research"] = "instant"


class CollapseRequest(ApiModel):
    collapsed: bool


class TranscriptSegment(ApiModel):
    start: float
    end: float
    text: str


class BoardEntry(TranscriptSegment):
    image_path: str | None = None


class SttFeedResponse(ApiModel):
    class_id: str
    entries: list[TranscriptSegment] = Field(default_factory=list)
    items: list[TranscriptSegment] = Field(default_factory=list)


class VlmFeedResponse(ApiModel):
    class_id: str
    entries: list[BoardEntry] = Field(default_factory=list)
    items: list[BoardEntry] = Field(default_factory=list)


class SettingOption(ApiModel):
    value: Any
    label: str


class SettingVisibility(ApiModel):
    key: str
    values: list[Any]


class SettingItem(ApiModel):
    key: str
    label: str
    type: SettingType
    default: Any = None
    nullable: bool = False
    group: str
    section: str = ""
    description: str = ""
    options: list[SettingOption] = Field(default_factory=list)
    order: float = 0
    placeholder: str = ""
    hidden: bool = False
    readonly: bool = False
    visible_when: SettingVisibility | None = None


class SettingsGroup(ApiModel):
    name: str
    items: list[SettingItem] = Field(default_factory=list)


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
    baseUrl: str | None = None
    api: str | None = None
    auth: Literal["apiKey", "oauth", "none"] | None = None
    models: list[ModelDef] | None = None
    headers: dict[str, str] | None = None
    compat: dict[str, Any] | None = None
    modelOverrides: dict[str, dict[str, Any]] | None = None


class LlmConfigurationRequest(ApiModel):
    models: dict[str, Any]
    roles: dict[str, Any]


class LlmProviderRequest(ApiModel):
    provider: str = Field(min_length=1)


class LlmLoginRequest(LlmProviderRequest):
    force: bool = False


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


class ExecutionBlock(ApiModel):
    id: str
    kind: str
    status: str
    text: str | None = None
    name: str | None = None
    arguments: Any = None
    result: Any = None
    seconds: float | None = None


class ExecutionAgent(ApiModel):
    id: str
    name: str
    role: str
    blocks: list[ExecutionBlock] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)


class AgentLogResponse(ApiModel):
    step_id: str
    state: str
    agent_session_id: str | None
    can_message: bool
    agents: dict[str, ExecutionAgent] = Field(default_factory=dict)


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
