from enum import StrEnum


class NoteKind(StrEnum):
    KNOWLEDGE = "knowledge"
    GOSSIP = "gossip"
    NOTICE = "notice"


class NotePublication(StrEnum):
    CHUNK = "chunk"
    FINAL = "final"


class NoteMode(StrEnum):
    DEFAULT = "default"
    ABSTRACT = "abstract"


class GenerationState(StrEnum):
    NOT_STARTED = "not_started"
    GENERATING = "generating"
    FINISHED = "finished"
