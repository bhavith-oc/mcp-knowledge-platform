from google.protobuf import timestamp_pb2 as _timestamp_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from typing import ClassVar as _ClassVar, Iterable as _Iterable, Mapping as _Mapping, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class ServingStatus(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    SERVING_STATUS_UNSPECIFIED: _ClassVar[ServingStatus]
    SERVING_STATUS_HEALTHY: _ClassVar[ServingStatus]
    SERVING_STATUS_DEGRADED: _ClassVar[ServingStatus]
    SERVING_STATUS_UNHEALTHY: _ClassVar[ServingStatus]
SERVING_STATUS_UNSPECIFIED: ServingStatus
SERVING_STATUS_HEALTHY: ServingStatus
SERVING_STATUS_DEGRADED: ServingStatus
SERVING_STATUS_UNHEALTHY: ServingStatus

class DependencyHealth(_message.Message):
    __slots__ = ("name", "status", "latency_ms", "detail")
    NAME_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    LATENCY_MS_FIELD_NUMBER: _ClassVar[int]
    DETAIL_FIELD_NUMBER: _ClassVar[int]
    name: str
    status: ServingStatus
    latency_ms: int
    detail: str
    def __init__(self, name: _Optional[str] = ..., status: _Optional[_Union[ServingStatus, str]] = ..., latency_ms: _Optional[int] = ..., detail: _Optional[str] = ...) -> None: ...

class GetSystemHealthRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class GetSystemHealthResponse(_message.Message):
    __slots__ = ("status", "dependencies", "version", "git_sha", "started_at")
    STATUS_FIELD_NUMBER: _ClassVar[int]
    DEPENDENCIES_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    GIT_SHA_FIELD_NUMBER: _ClassVar[int]
    STARTED_AT_FIELD_NUMBER: _ClassVar[int]
    status: ServingStatus
    dependencies: _containers.RepeatedCompositeFieldContainer[DependencyHealth]
    version: str
    git_sha: str
    started_at: _timestamp_pb2.Timestamp
    def __init__(self, status: _Optional[_Union[ServingStatus, str]] = ..., dependencies: _Optional[_Iterable[_Union[DependencyHealth, _Mapping]]] = ..., version: _Optional[str] = ..., git_sha: _Optional[str] = ..., started_at: _Optional[_Union[_timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class GetRetrievalStatsRequest(_message.Message):
    __slots__ = ("since", "knowledge_base_id")
    SINCE_FIELD_NUMBER: _ClassVar[int]
    KNOWLEDGE_BASE_ID_FIELD_NUMBER: _ClassVar[int]
    since: _timestamp_pb2.Timestamp
    knowledge_base_id: str
    def __init__(self, since: _Optional[_Union[_timestamp_pb2.Timestamp, _Mapping]] = ..., knowledge_base_id: _Optional[str] = ...) -> None: ...

class GetRetrievalStatsResponse(_message.Message):
    __slots__ = ("total_queries", "total_documents", "total_chunks", "p50_latency_ms", "p95_latency_ms", "p99_latency_ms", "insufficient_evidence_rate", "queries_by_mode", "active_embedding_model", "embedding_dimensions")
    class QueriesByModeEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: int
        def __init__(self, key: _Optional[str] = ..., value: _Optional[int] = ...) -> None: ...
    TOTAL_QUERIES_FIELD_NUMBER: _ClassVar[int]
    TOTAL_DOCUMENTS_FIELD_NUMBER: _ClassVar[int]
    TOTAL_CHUNKS_FIELD_NUMBER: _ClassVar[int]
    P50_LATENCY_MS_FIELD_NUMBER: _ClassVar[int]
    P95_LATENCY_MS_FIELD_NUMBER: _ClassVar[int]
    P99_LATENCY_MS_FIELD_NUMBER: _ClassVar[int]
    INSUFFICIENT_EVIDENCE_RATE_FIELD_NUMBER: _ClassVar[int]
    QUERIES_BY_MODE_FIELD_NUMBER: _ClassVar[int]
    ACTIVE_EMBEDDING_MODEL_FIELD_NUMBER: _ClassVar[int]
    EMBEDDING_DIMENSIONS_FIELD_NUMBER: _ClassVar[int]
    total_queries: int
    total_documents: int
    total_chunks: int
    p50_latency_ms: float
    p95_latency_ms: float
    p99_latency_ms: float
    insufficient_evidence_rate: float
    queries_by_mode: _containers.ScalarMap[str, int]
    active_embedding_model: str
    embedding_dimensions: int
    def __init__(self, total_queries: _Optional[int] = ..., total_documents: _Optional[int] = ..., total_chunks: _Optional[int] = ..., p50_latency_ms: _Optional[float] = ..., p95_latency_ms: _Optional[float] = ..., p99_latency_ms: _Optional[float] = ..., insufficient_evidence_rate: _Optional[float] = ..., queries_by_mode: _Optional[_Mapping[str, int]] = ..., active_embedding_model: _Optional[str] = ..., embedding_dimensions: _Optional[int] = ...) -> None: ...
