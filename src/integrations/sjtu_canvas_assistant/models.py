from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CanvasModel(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)


class Teacher(CanvasModel):
    id: int | None = None
    display_name: str = ""
    avatar_image_url: str = ""
    html_url: str = ""


class Term(CanvasModel):
    id: int | None = None
    name: str = ""
    start_at: str | None = None
    end_at: str | None = None
    workflow_state: str = ""


class Enrollment(CanvasModel):
    type: str = ""
    role: str = ""
    enrollment_state: str = ""


class Course(CanvasModel):
    id: int
    uuid: str = ""
    name: str = ""
    course_code: str = ""
    enrollments: list[Enrollment] = Field(default_factory=list)
    access_restricted_by_date: bool | None = None
    teachers: list[Teacher] = Field(default_factory=list)
    term: Term | None = None
    workflow_state: str = ""

    @property
    def display_name(self) -> str:
        return self.name or self.course_code or f"course-{self.id}"


class User(CanvasModel):
    id: int
    name: str = ""
    sortable_name: str = ""
    short_name: str = ""
    login_id: str = ""
    email: str | None = None


class Folder(CanvasModel):
    id: int
    name: str = ""
    full_name: str = ""
    parent_folder_id: int | None = None
    locked: bool = False
    files_count: int = 0
    folders_count: int = 0


class CanvasFile(CanvasModel):
    id: int
    uuid: str = ""
    folder_id: int | None = None
    display_name: str = ""
    filename: str = ""
    url: str = ""
    size: int = 0
    locked: bool = False
    hidden: bool | None = None
    mime_class: str = ""
    content_type: str = Field(default="", alias="content-type")
    created_at: str | None = None
    updated_at: str | None = None
    modified_at: str | None = None

    @property
    def effective_name(self) -> str:
        return self.display_name or self.filename or f"file-{self.id}"


class CompletionRequirement(CanvasModel):
    type: str = ""
    min_score: float | None = None
    completed: bool | None = None


class ContentDetails(CanvasModel):
    points_possible: float | None = None
    due_at: str | None = None
    unlock_at: str | None = None
    lock_at: str | None = None


class ModuleItem(CanvasModel):
    id: int
    module_id: int | None = None
    position: int = 0
    title: str = ""
    indent: int = 0
    type: str = ""
    content_id: int | None = None
    html_url: str = ""
    url: str | None = None
    page_url: str | None = None
    external_url: str | None = None
    new_tab: bool | None = None
    completion_requirement: CompletionRequirement | None = None
    content_details: ContentDetails | None = None
    published: bool | None = None


class Module(CanvasModel):
    id: int
    position: int = 0
    name: str = ""
    unlock_at: str | None = None
    require_sequential_progress: bool = False
    prerequisite_module_ids: list[int] = Field(default_factory=list)
    items_count: int = 0
    items_url: str = ""
    items: list[ModuleItem] = Field(default_factory=list)
    state: str | None = None
    completed_at: str | None = None
    published: bool | None = None


class AssignmentDate(CanvasModel):
    id: int | None = None
    base: bool = False
    title: str = ""
    due_at: str | None = None
    unlock_at: str | None = None
    lock_at: str | None = None


class Assignment(CanvasModel):
    id: int
    course_id: int | None = None
    name: str = ""
    description: str | None = None
    due_at: str | None = None
    unlock_at: str | None = None
    lock_at: str | None = None
    points_possible: float | None = None
    html_url: str = ""
    submission_types: list[str] = Field(default_factory=list)
    allowed_extensions: list[str] = Field(default_factory=list)
    has_submitted_submissions: bool | None = None
    published: bool | None = None
    submissions_download_url: str = ""
    all_dates: list[AssignmentDate] = Field(default_factory=list)
    grading_type: str = ""


class SubmissionAttachment(CanvasModel):
    id: int
    uuid: str = ""
    display_name: str = ""
    filename: str = ""
    url: str = ""
    size: int = 0
    content_type: str = Field(default="", alias="content-type")
    created_at: str | None = None
    updated_at: str | None = None
    modified_at: str | None = None

    @property
    def effective_name(self) -> str:
        return self.display_name or self.filename or f"submission-file-{self.id}"

    @field_validator("display_name", "filename", "url", "content_type", mode="before")
    @classmethod
    def _stringify(cls, value: object) -> str:
        return "" if value is None else str(value)


class SubmissionAttempt(CanvasModel):
    id: int | None = None
    attempt: int | None = None
    submitted_at: str | None = None
    submission_type: str = ""
    workflow_state: str = ""
    attachments: list[SubmissionAttachment] = Field(default_factory=list)
    body: str | None = None
    url: str | None = None

    @field_validator("submission_type", "workflow_state", mode="before")
    @classmethod
    def _stringify(cls, value: object) -> str:
        return "" if value is None else str(value)


class Submission(CanvasModel):
    id: int | None = None
    assignment_id: int | None = None
    user_id: int | None = None
    submitted_at: str | None = None
    attempt: int | None = None
    workflow_state: str = ""
    submission_type: str = ""
    grade: str | None = None
    score: float | None = None
    late: bool | None = None
    missing: bool | None = None
    excused: bool | None = None
    attachments: list[SubmissionAttachment] = Field(default_factory=list)
    submission_history: list[SubmissionAttempt] = Field(default_factory=list)
    body: str | None = None
    url: str | None = None
    preview_url: str = ""

    @field_validator("workflow_state", "submission_type", "preview_url", mode="before")
    @classmethod
    def _stringify(cls, value: object) -> str:
        return "" if value is None else str(value)


class MySubmission(CanvasModel):
    assignment: Assignment
    submission: Submission


class VideoAuthSource(StrEnum):
    NONE = ""
    ENVIRONMENT = "environment"
    CANVAS_SESSIONLESS_LTI = "canvas_sessionless_lti"


class VideoAuth(CanvasModel):
    """Resolved SJTU video service auth for one Canvas course.

    The token is intentionally not included in normal CLI/MCP outputs.
    """

    video_token: str = ""
    video_course_id: str = ""
    source: VideoAuthSource = VideoAuthSource.NONE


class CanvasVideo(CanvasModel):
    video_id: str = Field(default="", alias="videoId")
    video_name: str = Field(default="", alias="videoName")
    user_name: str = Field(default="", alias="userName")
    classroom_name: str = Field(default="", alias="classroomName")
    course_begin_time: str = Field(default="", alias="courseBeginTime")
    course_end_time: str = Field(default="", alias="courseEndTime")
    canvas_course_id: str = Field(default="", alias="canvasCourseId")
    cour_id: str = Field(default="", alias="courId")

    @property
    def display_name(self) -> str:
        return self.video_name or f"video-{self.video_id}"

    @field_validator(
        "video_id",
        "video_name",
        "user_name",
        "classroom_name",
        "course_begin_time",
        "course_end_time",
        "canvas_course_id",
        "cour_id",
        mode="before",
    )
    @classmethod
    def _stringify(cls, value: object) -> str:
        return "" if value is None else str(value)


class VideoInfo(CanvasModel):
    id: str = ""
    cour_id: str = Field(default="", alias="courId")
    video_id: str = Field(default="", alias="videoId")
    video_name: str = Field(default="", alias="videoName")
    user_name: str = Field(default="", alias="userName")
    classroom_name: str = Field(default="", alias="classroomName")
    course_begin_time: str = Field(default="", alias="courseBeginTime")
    course_end_time: str = Field(default="", alias="courseEndTime")
    video_play_response_vo_list: list[dict[str, Any]] = Field(
        default_factory=list, alias="videoPlayResponseVoList"
    )
    video_play_response_vo_list_snake: list[dict[str, Any]] = Field(
        default_factory=list, alias="video_play_response_vo_list"
    )
    course_vod_view_list: list[dict[str, Any]] = Field(
        default_factory=list, alias="courseVodViewList"
    )

    @property
    def play_items(self) -> list[dict[str, Any]]:
        return (
            self.video_play_response_vo_list
            or self.video_play_response_vo_list_snake
            or self.course_vod_view_list
        )

    def get_stream_url(self, view_num: int = 1) -> str | None:
        for item in self.play_items:
            if item.get("viewNum") == view_num and item.get("url"):
                return str(item["url"])
        for item in self.play_items:
            url = (
                item.get("url")
                or item.get("playUrl")
                or item.get("videoUrl")
                or item.get("hlsUrl")
            )
            if url:
                return str(url)
        return None

    @field_validator(
        "id",
        "cour_id",
        "video_id",
        "video_name",
        "user_name",
        "classroom_name",
        "course_begin_time",
        "course_end_time",
        mode="before",
    )
    @classmethod
    def _stringify(cls, value: object) -> str:
        return "" if value is None else str(value)
