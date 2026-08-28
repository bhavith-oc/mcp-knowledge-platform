"""Qdrant as the dense vector index.

A derived projection, never the system of record. Every point is keyed on a
canonical PostgreSQL chunk id and carries the identifiers retrieval filters on,
so the whole collection can be dropped and rebuilt from the database and object
storage without losing anything.

Filtering happens **inside** the index rather than after it. A post-filter would
score every tenant's vectors and then discard the ones the caller may not see,
which is both wasteful and wrong: a page could come back empty while matches
exist further down a list that was never fetched.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from types import TracebackType
from typing import Any, Self

from qdrant_client import AsyncQdrantClient, models
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from knowledge_platform.domain.errors import DependencyUnavailableError, FailedPreconditionError
from knowledge_platform.domain.ports import VectorMatch, VectorRecord
from knowledge_platform.infrastructure.logging import get_logger

_log = get_logger(__name__)

# Payload keys. Named constants because they appear in three places -- the
# index definitions, the written payload, and the query filter -- and a typo in
# any one of them silently disables a filter rather than raising.
_TENANT = "tenant_id"
_KNOWLEDGE_BASE = "knowledge_base_id"
_DOCUMENT = "document_id"
_VERSION = "document_version_id"
_ORDINAL = "ordinal"
_CREATED_AT = "created_at"
_METADATA = "metadata"
_MODEL = "embedding_model"


class QdrantVectorIndex:
    """Implements the `VectorIndex` port."""

    def __init__(
        self,
        *,
        url: str,
        collection: str,
        api_key: str | None = None,
        timeout_seconds: float = 15.0,
        upsert_batch_size: int = 256,
    ) -> None:
        self._url = url
        self._collection = collection
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._batch_size = upsert_batch_size
        self._client: AsyncQdrantClient | None = None

    async def open(self) -> None:
        self._client = AsyncQdrantClient(
            url=self._url, api_key=self._api_key, timeout=int(self._timeout)
        )
        _log.info("vector_index_opened", collection=self._collection)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
            _log.info("vector_index_closed")

    async def __aenter__(self) -> Self:
        await self.open()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    @property
    def _qdrant(self) -> AsyncQdrantClient:
        if self._client is None:
            raise RuntimeError("vector index used before open()")
        return self._client

    async def ensure_collection(self, *, dimensions: int, model: str) -> None:
        """Create the collection and its payload indexes, or verify an existing one.

        Refuses to reuse a collection whose dimensionality differs. Cosine
        similarity between vectors from different models is a number that looks
        like a score and means nothing, so the only safe response is to stop.
        """
        try:
            existing = await self._qdrant.collection_exists(self._collection)

            if existing:
                info = await self._qdrant.get_collection(self._collection)
                current = self._dimensions_of(info)
                if current is not None and current != dimensions:
                    raise FailedPreconditionError(
                        "The vector index was built with a different embedding model.",
                        log_detail=(
                            f"collection {self._collection!r} has {current} dimensions, "
                            f"model {model!r} produces {dimensions}; re-embed or use a "
                            f"different collection"
                        ),
                    )
                await self._ensure_payload_indexes()
                return

            await self._qdrant.create_collection(
                collection_name=self._collection,
                vectors_config=models.VectorParams(
                    size=dimensions,
                    # Cosine, because the embedding model is trained for it and
                    # because it is invariant to vector length -- so a long
                    # passage does not outrank a short one on magnitude alone.
                    distance=models.Distance.COSINE,
                ),
            )
            await self._ensure_payload_indexes()
            _log.info(
                "vector_collection_created",
                collection=self._collection,
                dimensions=dimensions,
                model=model,
            )
        except (UnexpectedResponse, ResponseHandlingException, OSError) as exc:
            raise self._translate(exc) from exc

    async def _ensure_payload_indexes(self) -> None:
        """Index the fields every query filters on.

        Without these Qdrant still filters correctly and does it by scanning,
        which turns the tenant predicate -- present on every single query --
        into a full pass over the collection.
        """
        keyword_fields = (_TENANT, _KNOWLEDGE_BASE, _DOCUMENT, _VERSION, _MODEL)
        for field_name in keyword_fields:
            await self._create_index(field_name, models.PayloadSchemaType.KEYWORD)
        await self._create_index(_CREATED_AT, models.PayloadSchemaType.DATETIME)

    async def _create_index(self, field_name: str, schema: models.PayloadSchemaType) -> None:
        try:
            await self._qdrant.create_payload_index(
                collection_name=self._collection,
                field_name=field_name,
                field_schema=schema,
            )
        except UnexpectedResponse as exc:
            # Creating an index that exists is reported as a conflict. The
            # operation is meant to be idempotent, so that is success.
            if exc.status_code not in (400, 409):
                raise

    async def upsert(self, records: Sequence[VectorRecord]) -> int:
        if not records:
            return 0

        try:
            written = 0
            for start in range(0, len(records), self._batch_size):
                batch = records[start : start + self._batch_size]
                await self._qdrant.upsert(
                    collection_name=self._collection,
                    # Blocking until the write is visible. Ingestion publishes a
                    # document immediately afterwards, and publishing content
                    # that is not yet searchable is exactly the inconsistency
                    # the workflow ordering exists to prevent.
                    wait=True,
                    points=[self._to_point(record) for record in batch],
                )
                written += len(batch)
            return written
        except (UnexpectedResponse, ResponseHandlingException, OSError) as exc:
            raise self._translate(exc) from exc

    @staticmethod
    def _to_point(record: VectorRecord) -> models.PointStruct:
        # The point id *is* the chunk id, so re-running an embed step overwrites
        # the same point rather than adding a second copy of one passage.
        payload: dict[str, Any] = {
            _TENANT: record.tenant_id,
            _KNOWLEDGE_BASE: record.knowledge_base_id,
            _DOCUMENT: record.document_id,
            _VERSION: record.document_version_id,
            _ORDINAL: record.ordinal,
            _METADATA: record.metadata,
        }
        if record.created_at is not None:
            payload[_CREATED_AT] = record.created_at.isoformat()

        return models.PointStruct(id=record.chunk_id, vector=list(record.vector), payload=payload)

    async def search(
        self,
        *,
        vector: Sequence[float],
        tenant_id: str,
        limit: int,
        knowledge_base_ids: Sequence[str] = (),
        document_ids: Sequence[str] = (),
        metadata: dict[str, str] | None = None,
        created_after: datetime | None = None,
    ) -> Sequence[VectorMatch]:
        conditions: list[models.Condition] = [
            models.FieldCondition(key=_TENANT, match=models.MatchValue(value=tenant_id))
        ]

        if knowledge_base_ids:
            conditions.append(
                models.FieldCondition(
                    key=_KNOWLEDGE_BASE, match=models.MatchAny(any=list(knowledge_base_ids))
                )
            )
        if document_ids:
            conditions.append(
                models.FieldCondition(key=_DOCUMENT, match=models.MatchAny(any=list(document_ids)))
            )
        for key, value in (metadata or {}).items():
            conditions.append(
                models.FieldCondition(
                    key=f"{_METADATA}.{key}", match=models.MatchValue(value=value)
                )
            )
        if created_after is not None:
            conditions.append(
                models.FieldCondition(
                    key=_CREATED_AT,
                    range=models.DatetimeRange(gte=created_after),
                )
            )

        try:
            response = await self._qdrant.query_points(
                collection_name=self._collection,
                query=list(vector),
                query_filter=models.Filter(must=conditions),
                limit=limit,
                # Only the id and the score are needed: every field a caller
                # renders comes from PostgreSQL, which is canonical. Returning
                # payload here would ship a second copy of the truth.
                with_payload=False,
                with_vectors=False,
            )
        except (UnexpectedResponse, ResponseHandlingException, OSError) as exc:
            raise self._translate(exc) from exc

        return [VectorMatch(chunk_id=str(p.id), score=float(p.score)) for p in response.points]

    async def delete_document(self, *, tenant_id: str, document_id: str) -> int:
        return await self._delete_where(
            models.FieldCondition(key=_DOCUMENT, match=models.MatchValue(value=document_id)),
            tenant_id=tenant_id,
        )

    async def delete_version(self, *, tenant_id: str, document_version_id: str) -> int:
        return await self._delete_where(
            models.FieldCondition(key=_VERSION, match=models.MatchValue(value=document_version_id)),
            tenant_id=tenant_id,
        )

    async def _delete_where(self, condition: models.Condition, *, tenant_id: str) -> int:
        # The tenant predicate is present on a delete for the same reason it is
        # present on a search: a document id from one tenant must never address
        # another tenant's points, even by accident.
        selector = models.Filter(
            must=[
                models.FieldCondition(key=_TENANT, match=models.MatchValue(value=tenant_id)),
                condition,
            ]
        )
        try:
            before = await self._count_where(selector)
            await self._qdrant.delete(
                collection_name=self._collection,
                points_selector=models.FilterSelector(filter=selector),
                wait=True,
            )
            return before
        except (UnexpectedResponse, ResponseHandlingException, OSError) as exc:
            raise self._translate(exc) from exc

    async def count(self, *, tenant_id: str | None = None) -> int:
        selector = None
        if tenant_id is not None:
            selector = models.Filter(
                must=[models.FieldCondition(key=_TENANT, match=models.MatchValue(value=tenant_id))]
            )
        try:
            return await self._count_where(selector)
        except (UnexpectedResponse, ResponseHandlingException, OSError) as exc:
            raise self._translate(exc) from exc

    async def _count_where(self, selector: models.Filter | None) -> int:
        result = await self._qdrant.count(
            collection_name=self._collection, count_filter=selector, exact=True
        )
        return int(result.count)

    async def drop_collection(self) -> None:
        try:
            await self._qdrant.delete_collection(self._collection)
            _log.warning("vector_collection_dropped", collection=self._collection)
        except (UnexpectedResponse, ResponseHandlingException, OSError) as exc:
            raise self._translate(exc) from exc

    async def ping(self) -> str:
        try:
            if not await self._qdrant.collection_exists(self._collection):
                # Reachable but unusable. Reporting healthy here would route
                # traffic to a replica whose every search returns nothing.
                raise DependencyUnavailableError(
                    "vector index",
                    log_detail=f"collection {self._collection!r} does not exist",
                )
            points = await self._count_where(None)
        except (UnexpectedResponse, ResponseHandlingException, OSError) as exc:
            raise self._translate(exc) from exc
        return f"collection {self._collection} ({points} points)"

    @staticmethod
    def _dimensions_of(info: Any) -> int | None:
        """Read the configured vector size out of a collection description.

        Defensive about the shape: Qdrant supports named vectors, where the
        config is a mapping rather than a single object, and this project uses
        the unnamed form. Returning None where the shape is unfamiliar means an
        unrecognised layout does not block startup.
        """
        params = getattr(getattr(info.config, "params", None), "vectors", None)
        size = getattr(params, "size", None)
        return int(size) if isinstance(size, int) else None

    def _translate(self, exc: Exception) -> Exception:
        """Map a client error to the domain taxonomy.

        The client's message can carry the URL and, with an API key in the
        query string, credential material, so it goes to `log_detail` only.
        """
        if isinstance(exc, FailedPreconditionError):
            return exc
        return DependencyUnavailableError(
            "vector index",
            log_detail=f"{type(exc).__name__} against collection {self._collection!r}",
        )
