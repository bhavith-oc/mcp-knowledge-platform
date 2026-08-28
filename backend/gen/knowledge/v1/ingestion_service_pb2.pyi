from google.protobuf import timestamp_pb2 as _timestamp_pb2
from knowledge.v1 import common_pb2 as _common_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from typing import ClassVar as _ClassVar, Iterable as _Iterable, Mapping as _Mapping, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class IngestionStep(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    INGESTION_STEP_UNSPECIFIED: _ClassVar[IngestionStep]
    INGESTION_STEP_REGISTER_SOURCE: _ClassVar[IngestionStep]
    INGESTION_STEP_FETCH: _ClassVar[IngestionStep]
    INGESTION_STEP_HASH: _ClassVar[IngestionStep]
    INGESTION_STEP_DEDUPLICATE: _ClassVar[IngestionStep]
    INGESTION_STEP_PARSE: _ClassVar[IngestionStep]
    INGESTION_STEP_NORMALIZE: _ClassVar[IngestionStep]
    INGESTION_STEP_CHUNK: _ClassVar[IngestionStep]
    INGESTION_STEP_EMBED: _ClassVar[IngestionStep]
    INGESTION_STEP_SPARSE_INDEX: _ClassVar[IngestionStep]
    INGESTION_STEP_PERSIST_METADATA: _ClassVar[IngestionStep]
    INGESTION_STEP_UPSERT_VECTORS: _ClassVar[IngestionStep]
    INGESTION_STEP_VALIDATE_INDEX: _ClassVar[IngestionStep]
    INGESTION_STEP_PUBLISH: _ClassVar[IngestionStep]
    INGESTION_STEP_STORE_CONTENT: _ClassVar[IngestionStep]

class IngestionStatus(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    INGESTION_STATUS_UNSPECIFIED: _ClassVar[IngestionStatus]
    INGESTION_STATUS_QUEUED: _ClassVar[IngestionStatus]
    INGESTION_STATUS_RUNNING: _ClassVar[IngestionStatus]
    INGESTION_STATUS_SUCCEEDED: _ClassVar[IngestionStatus]
    INGESTION_STATUS_FAILED: _ClassVar[IngestionStatus]
    INGESTION_STATUS_SKIPPED_DUPLICATE: _ClassVar[IngestionStatus]
    INGESTION_STATUS_CANCELLED: _ClassVar[IngestionStatus]
INGESTION_STEP_UNSPECIFIED: IngestionStep
INGESTION_STEP_REGISTER_SOURCE: IngestionStep
INGESTION_STEP_FETCH: IngestionStep
INGESTION_STEP_HASH: IngestionStep
INGESTION_STEP_DEDUPLICATE: IngestionStep
INGESTION_STEP_PARSE: IngestionStep
INGESTION_STEP_NORMALIZE: IngestionStep
INGESTION_STEP_CHUNK: IngestionStep
INGESTION_STEP_EMBED: IngestionStep
INGESTION_STEP_SPARSE_INDEX: IngestionStep
INGESTION_STEP_PERSIST_METADATA: IngestionStep
INGESTION_STEP_UPSERT_VECTORS: IngestionStep
INGESTION_STEP_VALIDATE_INDEX: IngestionStep
INGESTION_STEP_PUBLISH: IngestionStep
INGESTION_STEP_STORE_CONTENT: IngestionStep
INGESTION_STATUS_UNSPECIFIED: IngestionStatus
INGESTION_STATUS_QUEUED: IngestionStatus
INGESTION_STATUS_RUNNING: IngestionStatus
INGESTION_STATUS_SUCCEEDED: IngestionStatus
INGESTION_STATUS_FAILED: IngestionStatus
INGESTION_STATUS_SKIPPED_DUPLICATE: IngestionStatus
INGESTION_STATUS_CANCELLED: IngestionStatus

class StepProgress(_message.Message):
    __slots__ = ("step", "status", "started_at", "finished_at", "attempt_count", "failure_reason", "attributes")
    class AttributesEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    STEP_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    STARTED_AT_FIELD_NUMBER: _ClassVar[int]
    FINISHED_AT_FIELD_NUMBER: _ClassVar[int]
    ATTEMPT_COUNT_FIELD_NUMBER: _ClassVar[int]
    FAILURE_REASON_FIELD_NUMBER: _ClassVar[int]
    ATTRIBUTES_FIELD_NUMBER: _ClassVar[int]
    step: IngestionStep
    status: IngestionStatus
    started_at: _timestamp_pb2.Timestamp
    finished_at: _timestamp_pb2.Timestamp
    attempt_count: int
    failure_reason: str
    attributes: _containers.ScalarMap[str, str]
    def __init__(self, step: _Optional[_Union[IngestionStep, str]] = ..., status: _Optional[_Union[IngestionStatus, str]] = ..., started_at: _Optional[_Union[_timestamp_pb2.Timestamp, _Mapping]] = ..., finished_at: _Optional[_Union[_timestamp_pb2.Timestamp, _Mapping]] = ..., attempt_count: _Optional[int] = ..., failure_reason: _Optional[str] = ..., attributes: _Optional[_Mapping[str, str]] = ...) -> None: ...

class IngestionJob(_message.Message):
    __slots__ = ("id", "tenant_id", "knowledge_base_id", "source_id", "source_kind", "status", "current_step", "steps", "document_ids", "idempotency_key", "failure_reason", "created_at", "updated_at")
    ID_FIELD_NUMBER: _ClassVar[int]
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    KNOWLEDGE_BASE_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_KIND_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    CURRENT_STEP_FIELD_NUMBER: _ClassVar[int]
    STEPS_FIELD_NUMBER: _ClassVar[int]
    DOCUMENT_IDS_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    FAILURE_REASON_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_FIELD_NUMBER: _ClassVar[int]
    id: str
    tenant_id: str
    knowledge_base_id: str
    source_id: str
    source_kind: _common_pb2.SourceKind
    status: IngestionStatus
    current_step: IngestionStep
    steps: _containers.RepeatedCompositeFieldContainer[StepProgress]
    document_ids: _containers.RepeatedScalarFieldContainer[str]
    idempotency_key: str
    failure_reason: str
    created_at: _timestamp_pb2.Timestamp
    updated_at: _timestamp_pb2.Timestamp
    def __init__(self, id: _Optional[str] = ..., tenant_id: _Optional[str] = ..., knowledge_base_id: _Optional[str] = ..., source_id: _Optional[str] = ..., source_kind: _Optional[_Union[_common_pb2.SourceKind, str]] = ..., status: _Optional[_Union[IngestionStatus, str]] = ..., current_step: _Optional[_Union[IngestionStep, str]] = ..., steps: _Optional[_Iterable[_Union[StepProgress, _Mapping]]] = ..., document_ids: _Optional[_Iterable[str]] = ..., idempotency_key: _Optional[str] = ..., failure_reason: _Optional[str] = ..., created_at: _Optional[_Union[_timestamp_pb2.Timestamp, _Mapping]] = ..., updated_at: _Optional[_Union[_timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class UploadSource(_message.Message):
    __slots__ = ("filename", "media_type", "content")
    FILENAME_FIELD_NUMBER: _ClassVar[int]
    MEDIA_TYPE_FIELD_NUMBER: _ClassVar[int]
    CONTENT_FIELD_NUMBER: _ClassVar[int]
    filename: str
    media_type: str
    content: bytes
    def __init__(self, filename: _Optional[str] = ..., media_type: _Optional[str] = ..., content: _Optional[bytes] = ...) -> None: ...

class GitRepositorySource(_message.Message):
    __slots__ = ("uri", "revision", "include_globs", "exclude_globs")
    URI_FIELD_NUMBER: _ClassVar[int]
    REVISION_FIELD_NUMBER: _ClassVar[int]
    INCLUDE_GLOBS_FIELD_NUMBER: _ClassVar[int]
    EXCLUDE_GLOBS_FIELD_NUMBER: _ClassVar[int]
    uri: str
    revision: str
    include_globs: _containers.RepeatedScalarFieldContainer[str]
    exclude_globs: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, uri: _Optional[str] = ..., revision: _Optional[str] = ..., include_globs: _Optional[_Iterable[str]] = ..., exclude_globs: _Optional[_Iterable[str]] = ...) -> None: ...

class HttpSource(_message.Message):
    __slots__ = ("url",)
    URL_FIELD_NUMBER: _ClassVar[int]
    url: str
    def __init__(self, url: _Optional[str] = ...) -> None: ...

class StartIngestionRequest(_message.Message):
    __slots__ = ("knowledge_base_id", "upload", "git_repository", "http", "idempotency_key", "metadata")
    class MetadataEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    KNOWLEDGE_BASE_ID_FIELD_NUMBER: _ClassVar[int]
    UPLOAD_FIELD_NUMBER: _ClassVar[int]
    GIT_REPOSITORY_FIELD_NUMBER: _ClassVar[int]
    HTTP_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    METADATA_FIELD_NUMBER: _ClassVar[int]
    knowledge_base_id: str
    upload: UploadSource
    git_repository: GitRepositorySource
    http: HttpSource
    idempotency_key: str
    metadata: _containers.ScalarMap[str, str]
    def __init__(self, knowledge_base_id: _Optional[str] = ..., upload: _Optional[_Union[UploadSource, _Mapping]] = ..., git_repository: _Optional[_Union[GitRepositorySource, _Mapping]] = ..., http: _Optional[_Union[HttpSource, _Mapping]] = ..., idempotency_key: _Optional[str] = ..., metadata: _Optional[_Mapping[str, str]] = ...) -> None: ...

class StartIngestionResponse(_message.Message):
    __slots__ = ("job", "created")
    JOB_FIELD_NUMBER: _ClassVar[int]
    CREATED_FIELD_NUMBER: _ClassVar[int]
    job: IngestionJob
    created: bool
    def __init__(self, job: _Optional[_Union[IngestionJob, _Mapping]] = ..., created: bool = ...) -> None: ...

class GetIngestionRequest(_message.Message):
    __slots__ = ("ingestion_job_id",)
    INGESTION_JOB_ID_FIELD_NUMBER: _ClassVar[int]
    ingestion_job_id: str
    def __init__(self, ingestion_job_id: _Optional[str] = ...) -> None: ...

class GetIngestionResponse(_message.Message):
    __slots__ = ("job",)
    JOB_FIELD_NUMBER: _ClassVar[int]
    job: IngestionJob
    def __init__(self, job: _Optional[_Union[IngestionJob, _Mapping]] = ...) -> None: ...

class ListIngestionsRequest(_message.Message):
    __slots__ = ("knowledge_base_id", "page", "status")
    KNOWLEDGE_BASE_ID_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    knowledge_base_id: str
    page: _common_pb2.PageRequest
    status: IngestionStatus
    def __init__(self, knowledge_base_id: _Optional[str] = ..., page: _Optional[_Union[_common_pb2.PageRequest, _Mapping]] = ..., status: _Optional[_Union[IngestionStatus, str]] = ...) -> None: ...

class ListIngestionsResponse(_message.Message):
    __slots__ = ("jobs", "page")
    JOBS_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    jobs: _containers.RepeatedCompositeFieldContainer[IngestionJob]
    page: _common_pb2.PageResponse
    def __init__(self, jobs: _Optional[_Iterable[_Union[IngestionJob, _Mapping]]] = ..., page: _Optional[_Union[_common_pb2.PageResponse, _Mapping]] = ...) -> None: ...

class CancelIngestionRequest(_message.Message):
    __slots__ = ("ingestion_job_id",)
    INGESTION_JOB_ID_FIELD_NUMBER: _ClassVar[int]
    ingestion_job_id: str
    def __init__(self, ingestion_job_id: _Optional[str] = ...) -> None: ...

class CancelIngestionResponse(_message.Message):
    __slots__ = ("job",)
    JOB_FIELD_NUMBER: _ClassVar[int]
    job: IngestionJob
    def __init__(self, job: _Optional[_Union[IngestionJob, _Mapping]] = ...) -> None: ...
