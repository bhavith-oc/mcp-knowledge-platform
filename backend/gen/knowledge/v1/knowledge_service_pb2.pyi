from google.protobuf import timestamp_pb2 as _timestamp_pb2
from knowledge.v1 import common_pb2 as _common_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from typing import ClassVar as _ClassVar, Iterable as _Iterable, Mapping as _Mapping, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class RetrievalMode(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    RETRIEVAL_MODE_UNSPECIFIED: _ClassVar[RetrievalMode]
    RETRIEVAL_MODE_DENSE: _ClassVar[RetrievalMode]
    RETRIEVAL_MODE_SPARSE: _ClassVar[RetrievalMode]
    RETRIEVAL_MODE_HYBRID: _ClassVar[RetrievalMode]

class RetrievalStage(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    RETRIEVAL_STAGE_UNSPECIFIED: _ClassVar[RetrievalStage]
    RETRIEVAL_STAGE_NORMALIZE: _ClassVar[RetrievalStage]
    RETRIEVAL_STAGE_EMBED: _ClassVar[RetrievalStage]
    RETRIEVAL_STAGE_DENSE_SEARCH: _ClassVar[RetrievalStage]
    RETRIEVAL_STAGE_SPARSE_SEARCH: _ClassVar[RetrievalStage]
    RETRIEVAL_STAGE_FUSION: _ClassVar[RetrievalStage]
    RETRIEVAL_STAGE_RERANK: _ClassVar[RetrievalStage]
    RETRIEVAL_STAGE_POLICY_FILTER: _ClassVar[RetrievalStage]
    RETRIEVAL_STAGE_CONTEXT_BUILD: _ClassVar[RetrievalStage]
    RETRIEVAL_STAGE_GENERATE: _ClassVar[RetrievalStage]
RETRIEVAL_MODE_UNSPECIFIED: RetrievalMode
RETRIEVAL_MODE_DENSE: RetrievalMode
RETRIEVAL_MODE_SPARSE: RetrievalMode
RETRIEVAL_MODE_HYBRID: RetrievalMode
RETRIEVAL_STAGE_UNSPECIFIED: RetrievalStage
RETRIEVAL_STAGE_NORMALIZE: RetrievalStage
RETRIEVAL_STAGE_EMBED: RetrievalStage
RETRIEVAL_STAGE_DENSE_SEARCH: RetrievalStage
RETRIEVAL_STAGE_SPARSE_SEARCH: RetrievalStage
RETRIEVAL_STAGE_FUSION: RetrievalStage
RETRIEVAL_STAGE_RERANK: RetrievalStage
RETRIEVAL_STAGE_POLICY_FILTER: RetrievalStage
RETRIEVAL_STAGE_CONTEXT_BUILD: RetrievalStage
RETRIEVAL_STAGE_GENERATE: RetrievalStage

class RetrievalFilter(_message.Message):
    __slots__ = ("knowledge_base_ids", "document_ids", "metadata", "created_after")
    class MetadataEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    KNOWLEDGE_BASE_IDS_FIELD_NUMBER: _ClassVar[int]
    DOCUMENT_IDS_FIELD_NUMBER: _ClassVar[int]
    METADATA_FIELD_NUMBER: _ClassVar[int]
    CREATED_AFTER_FIELD_NUMBER: _ClassVar[int]
    knowledge_base_ids: _containers.RepeatedScalarFieldContainer[str]
    document_ids: _containers.RepeatedScalarFieldContainer[str]
    metadata: _containers.ScalarMap[str, str]
    created_after: _timestamp_pb2.Timestamp
    def __init__(self, knowledge_base_ids: _Optional[_Iterable[str]] = ..., document_ids: _Optional[_Iterable[str]] = ..., metadata: _Optional[_Mapping[str, str]] = ..., created_after: _Optional[_Union[_timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class ScoredChunk(_message.Message):
    __slots__ = ("chunk", "score", "rank", "stage")
    CHUNK_FIELD_NUMBER: _ClassVar[int]
    SCORE_FIELD_NUMBER: _ClassVar[int]
    RANK_FIELD_NUMBER: _ClassVar[int]
    STAGE_FIELD_NUMBER: _ClassVar[int]
    chunk: _common_pb2.Chunk
    score: float
    rank: int
    stage: RetrievalStage
    def __init__(self, chunk: _Optional[_Union[_common_pb2.Chunk, _Mapping]] = ..., score: _Optional[float] = ..., rank: _Optional[int] = ..., stage: _Optional[_Union[RetrievalStage, str]] = ...) -> None: ...

class StageTrace(_message.Message):
    __slots__ = ("stage", "duration_ms", "input_count", "output_count", "candidates", "attributes")
    class AttributesEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    STAGE_FIELD_NUMBER: _ClassVar[int]
    DURATION_MS_FIELD_NUMBER: _ClassVar[int]
    INPUT_COUNT_FIELD_NUMBER: _ClassVar[int]
    OUTPUT_COUNT_FIELD_NUMBER: _ClassVar[int]
    CANDIDATES_FIELD_NUMBER: _ClassVar[int]
    ATTRIBUTES_FIELD_NUMBER: _ClassVar[int]
    stage: RetrievalStage
    duration_ms: int
    input_count: int
    output_count: int
    candidates: _containers.RepeatedCompositeFieldContainer[ScoredChunk]
    attributes: _containers.ScalarMap[str, str]
    def __init__(self, stage: _Optional[_Union[RetrievalStage, str]] = ..., duration_ms: _Optional[int] = ..., input_count: _Optional[int] = ..., output_count: _Optional[int] = ..., candidates: _Optional[_Iterable[_Union[ScoredChunk, _Mapping]]] = ..., attributes: _Optional[_Mapping[str, str]] = ...) -> None: ...

class RetrievalTrace(_message.Message):
    __slots__ = ("retrieval_id", "original_query", "normalized_query", "mode", "stages", "total_duration_ms", "embedding_model", "reranker_model")
    RETRIEVAL_ID_FIELD_NUMBER: _ClassVar[int]
    ORIGINAL_QUERY_FIELD_NUMBER: _ClassVar[int]
    NORMALIZED_QUERY_FIELD_NUMBER: _ClassVar[int]
    MODE_FIELD_NUMBER: _ClassVar[int]
    STAGES_FIELD_NUMBER: _ClassVar[int]
    TOTAL_DURATION_MS_FIELD_NUMBER: _ClassVar[int]
    EMBEDDING_MODEL_FIELD_NUMBER: _ClassVar[int]
    RERANKER_MODEL_FIELD_NUMBER: _ClassVar[int]
    retrieval_id: str
    original_query: str
    normalized_query: str
    mode: RetrievalMode
    stages: _containers.RepeatedCompositeFieldContainer[StageTrace]
    total_duration_ms: int
    embedding_model: str
    reranker_model: str
    def __init__(self, retrieval_id: _Optional[str] = ..., original_query: _Optional[str] = ..., normalized_query: _Optional[str] = ..., mode: _Optional[_Union[RetrievalMode, str]] = ..., stages: _Optional[_Iterable[_Union[StageTrace, _Mapping]]] = ..., total_duration_ms: _Optional[int] = ..., embedding_model: _Optional[str] = ..., reranker_model: _Optional[str] = ...) -> None: ...

class SearchRequest(_message.Message):
    __slots__ = ("query", "filter", "limit", "mode", "include_trace")
    QUERY_FIELD_NUMBER: _ClassVar[int]
    FILTER_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    MODE_FIELD_NUMBER: _ClassVar[int]
    INCLUDE_TRACE_FIELD_NUMBER: _ClassVar[int]
    query: str
    filter: RetrievalFilter
    limit: int
    mode: RetrievalMode
    include_trace: bool
    def __init__(self, query: _Optional[str] = ..., filter: _Optional[_Union[RetrievalFilter, _Mapping]] = ..., limit: _Optional[int] = ..., mode: _Optional[_Union[RetrievalMode, str]] = ..., include_trace: bool = ...) -> None: ...

class SearchResponse(_message.Message):
    __slots__ = ("retrieval_id", "results", "trace")
    RETRIEVAL_ID_FIELD_NUMBER: _ClassVar[int]
    RESULTS_FIELD_NUMBER: _ClassVar[int]
    TRACE_FIELD_NUMBER: _ClassVar[int]
    retrieval_id: str
    results: _containers.RepeatedCompositeFieldContainer[ScoredChunk]
    trace: RetrievalTrace
    def __init__(self, retrieval_id: _Optional[str] = ..., results: _Optional[_Iterable[_Union[ScoredChunk, _Mapping]]] = ..., trace: _Optional[_Union[RetrievalTrace, _Mapping]] = ...) -> None: ...

class Citation(_message.Message):
    __slots__ = ("marker", "chunk_id", "document_id", "document_title", "location", "quote")
    MARKER_FIELD_NUMBER: _ClassVar[int]
    CHUNK_ID_FIELD_NUMBER: _ClassVar[int]
    DOCUMENT_ID_FIELD_NUMBER: _ClassVar[int]
    DOCUMENT_TITLE_FIELD_NUMBER: _ClassVar[int]
    LOCATION_FIELD_NUMBER: _ClassVar[int]
    QUOTE_FIELD_NUMBER: _ClassVar[int]
    marker: int
    chunk_id: str
    document_id: str
    document_title: str
    location: _common_pb2.SourceLocation
    quote: str
    def __init__(self, marker: _Optional[int] = ..., chunk_id: _Optional[str] = ..., document_id: _Optional[str] = ..., document_title: _Optional[str] = ..., location: _Optional[_Union[_common_pb2.SourceLocation, _Mapping]] = ..., quote: _Optional[str] = ...) -> None: ...

class AskRequest(_message.Message):
    __slots__ = ("question", "filter", "mode", "conversation_id", "include_trace")
    QUESTION_FIELD_NUMBER: _ClassVar[int]
    FILTER_FIELD_NUMBER: _ClassVar[int]
    MODE_FIELD_NUMBER: _ClassVar[int]
    CONVERSATION_ID_FIELD_NUMBER: _ClassVar[int]
    INCLUDE_TRACE_FIELD_NUMBER: _ClassVar[int]
    question: str
    filter: RetrievalFilter
    mode: RetrievalMode
    conversation_id: str
    include_trace: bool
    def __init__(self, question: _Optional[str] = ..., filter: _Optional[_Union[RetrievalFilter, _Mapping]] = ..., mode: _Optional[_Union[RetrievalMode, str]] = ..., conversation_id: _Optional[str] = ..., include_trace: bool = ...) -> None: ...

class AskResponse(_message.Message):
    __slots__ = ("started", "delta", "completed")
    STARTED_FIELD_NUMBER: _ClassVar[int]
    DELTA_FIELD_NUMBER: _ClassVar[int]
    COMPLETED_FIELD_NUMBER: _ClassVar[int]
    started: AskStarted
    delta: AskDelta
    completed: AskCompleted
    def __init__(self, started: _Optional[_Union[AskStarted, _Mapping]] = ..., delta: _Optional[_Union[AskDelta, _Mapping]] = ..., completed: _Optional[_Union[AskCompleted, _Mapping]] = ...) -> None: ...

class AskStarted(_message.Message):
    __slots__ = ("conversation_id", "retrieval_id")
    CONVERSATION_ID_FIELD_NUMBER: _ClassVar[int]
    RETRIEVAL_ID_FIELD_NUMBER: _ClassVar[int]
    conversation_id: str
    retrieval_id: str
    def __init__(self, conversation_id: _Optional[str] = ..., retrieval_id: _Optional[str] = ...) -> None: ...

class AskDelta(_message.Message):
    __slots__ = ("text",)
    TEXT_FIELD_NUMBER: _ClassVar[int]
    text: str
    def __init__(self, text: _Optional[str] = ...) -> None: ...

class AskCompleted(_message.Message):
    __slots__ = ("answer", "citations", "insufficient_evidence", "trace", "prompt_tokens", "completion_tokens", "llm_model")
    ANSWER_FIELD_NUMBER: _ClassVar[int]
    CITATIONS_FIELD_NUMBER: _ClassVar[int]
    INSUFFICIENT_EVIDENCE_FIELD_NUMBER: _ClassVar[int]
    TRACE_FIELD_NUMBER: _ClassVar[int]
    PROMPT_TOKENS_FIELD_NUMBER: _ClassVar[int]
    COMPLETION_TOKENS_FIELD_NUMBER: _ClassVar[int]
    LLM_MODEL_FIELD_NUMBER: _ClassVar[int]
    answer: str
    citations: _containers.RepeatedCompositeFieldContainer[Citation]
    insufficient_evidence: bool
    trace: RetrievalTrace
    prompt_tokens: int
    completion_tokens: int
    llm_model: str
    def __init__(self, answer: _Optional[str] = ..., citations: _Optional[_Iterable[_Union[Citation, _Mapping]]] = ..., insufficient_evidence: bool = ..., trace: _Optional[_Union[RetrievalTrace, _Mapping]] = ..., prompt_tokens: _Optional[int] = ..., completion_tokens: _Optional[int] = ..., llm_model: _Optional[str] = ...) -> None: ...

class GetDocumentRequest(_message.Message):
    __slots__ = ("document_id", "include_content")
    DOCUMENT_ID_FIELD_NUMBER: _ClassVar[int]
    INCLUDE_CONTENT_FIELD_NUMBER: _ClassVar[int]
    document_id: str
    include_content: bool
    def __init__(self, document_id: _Optional[str] = ..., include_content: bool = ...) -> None: ...

class GetDocumentResponse(_message.Message):
    __slots__ = ("document", "content")
    DOCUMENT_FIELD_NUMBER: _ClassVar[int]
    CONTENT_FIELD_NUMBER: _ClassVar[int]
    document: _common_pb2.Document
    content: str
    def __init__(self, document: _Optional[_Union[_common_pb2.Document, _Mapping]] = ..., content: _Optional[str] = ...) -> None: ...

class ListDocumentsRequest(_message.Message):
    __slots__ = ("knowledge_base_id", "page", "status")
    KNOWLEDGE_BASE_ID_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    knowledge_base_id: str
    page: _common_pb2.PageRequest
    status: _common_pb2.DocumentStatus
    def __init__(self, knowledge_base_id: _Optional[str] = ..., page: _Optional[_Union[_common_pb2.PageRequest, _Mapping]] = ..., status: _Optional[_Union[_common_pb2.DocumentStatus, str]] = ...) -> None: ...

class ListDocumentsResponse(_message.Message):
    __slots__ = ("documents", "page")
    DOCUMENTS_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    documents: _containers.RepeatedCompositeFieldContainer[_common_pb2.Document]
    page: _common_pb2.PageResponse
    def __init__(self, documents: _Optional[_Iterable[_Union[_common_pb2.Document, _Mapping]]] = ..., page: _Optional[_Union[_common_pb2.PageResponse, _Mapping]] = ...) -> None: ...

class ListKnowledgeBasesRequest(_message.Message):
    __slots__ = ("page",)
    PAGE_FIELD_NUMBER: _ClassVar[int]
    page: _common_pb2.PageRequest
    def __init__(self, page: _Optional[_Union[_common_pb2.PageRequest, _Mapping]] = ...) -> None: ...

class ListKnowledgeBasesResponse(_message.Message):
    __slots__ = ("knowledge_bases", "page")
    KNOWLEDGE_BASES_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    knowledge_bases: _containers.RepeatedCompositeFieldContainer[_common_pb2.KnowledgeBase]
    page: _common_pb2.PageResponse
    def __init__(self, knowledge_bases: _Optional[_Iterable[_Union[_common_pb2.KnowledgeBase, _Mapping]]] = ..., page: _Optional[_Union[_common_pb2.PageResponse, _Mapping]] = ...) -> None: ...
