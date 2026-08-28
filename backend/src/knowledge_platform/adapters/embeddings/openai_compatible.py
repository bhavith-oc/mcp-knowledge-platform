"""Embeddings over an OpenAI-compatible HTTP interface.

Written against the `/v1/embeddings` contract rather than against Text
Embeddings Inference specifically, so the same adapter serves TEI locally,
vLLM, Infinity, or a hosted provider. Nothing here reads a TEI-only field on a
path that matters -- the capability probe degrades to configuration when the
server has no `/info`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from types import TracebackType
from typing import Any, Self

import httpx

from knowledge_platform.domain.errors import DependencyUnavailableError, InvalidArgumentError
from knowledge_platform.domain.ports import EmbeddingBatch, EmbeddingModel
from knowledge_platform.infrastructure.logging import get_logger

_log = get_logger(__name__)

# The server rejects an input above its token limit with this status. Named
# because the reaction has to differ from every other 4xx: it is a property of
# the content, not of the request.
_PAYLOAD_TOO_LARGE = 413

_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class OpenAICompatibleEmbedder:
    """Implements the `EmbeddingProvider` port against an OpenAI-shaped API."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        dimensions: int,
        api_key: str | None = None,
        timeout_seconds: float = 30.0,
        batch_size: int = 32,
        max_input_tokens: int = 512,
        max_attempts: int = 3,
        query_prefix: str = "",
        document_prefix: str = "",
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._configured_model = model
        self._configured_dimensions = dimensions
        self._timeout = timeout_seconds
        self._batch_size = batch_size
        self._max_attempts = max_attempts

        # Several model families expect an instruction prefix on the query and
        # none on the passage. Asymmetry is the norm, not an exception, so it
        # is configuration rather than a subclass.
        self._query_prefix = query_prefix
        self._document_prefix = document_prefix

        self._headers = {"content-type": "application/json"}
        if api_key:
            self._headers["authorization"] = f"Bearer {api_key}"

        # The capability endpoint sits at the server root, one level above the
        # OpenAI-compatible `/v1` prefix, so it needs its own base.
        self._root_url = self._base_url.removesuffix("/v1")

        self._client: httpx.AsyncClient | None = None
        self._model = EmbeddingModel(
            name=model, dimensions=dimensions, max_input_tokens=max_input_tokens
        )

    async def open(self) -> None:
        """Connect, then ask the server what it is actually serving.

        The probe is what makes a configuration mistake a startup failure
        rather than a corpus of vectors with the wrong dimensionality.
        """
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(self._timeout, connect=5.0),
            headers=self._headers,
        )
        await self._probe()
        _log.info(
            "embedder_opened",
            model=self._model.name,
            dimensions=self._model.dimensions,
            max_input_tokens=self._model.max_input_tokens,
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
            _log.info("embedder_closed")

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

    def describe(self) -> EmbeddingModel:
        return self._model

    @property
    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("embedder used before open()")
        return self._client

    async def embed_documents(self, texts: Sequence[str]) -> EmbeddingBatch:
        if not texts:
            return EmbeddingBatch(vectors=(), prompt_tokens=0)

        prefixed = (
            [f"{self._document_prefix}{t}" for t in texts] if self._document_prefix else list(texts)
        )

        vectors: list[tuple[float, ...]] = []
        tokens = 0
        for start in range(0, len(prefixed), self._batch_size):
            batch = prefixed[start : start + self._batch_size]
            result = await self._request(batch)
            vectors.extend(result.vectors)
            tokens += result.prompt_tokens

        # Order is the caller's only way to pair a vector with its chunk, so a
        # server that reorders or drops one has to be caught here rather than
        # producing a corpus where text and vector disagree.
        if len(vectors) != len(texts):
            raise DependencyUnavailableError(
                "embedding provider",
                log_detail=f"asked for {len(texts)} vectors, received {len(vectors)}",
            )

        return EmbeddingBatch(vectors=tuple(vectors), prompt_tokens=tokens)

    async def embed_query(self, text: str) -> tuple[float, ...]:
        result = await self._request([f"{self._query_prefix}{text}"])
        return result.vectors[0]

    async def ping(self) -> str:
        # Embedding one token exercises the model itself, not merely the HTTP
        # listener. A server whose weights failed to load answers /health and
        # cannot embed.
        await self._request(["ok"])
        return f"{self._model.name} ({self._model.dimensions}d)"

    async def _probe(self) -> None:
        """Reconcile configuration against what the server reports.

        `/info` is a TEI convention rather than part of the OpenAI interface, so
        its absence is not an error -- configuration stands. When it is present
        and disagrees, the server wins, because it is the thing producing the
        vectors.
        """
        try:
            response = await self._http.get(f"{self._root_url}/info")
            info: dict[str, Any] = response.json() if response.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            info = {}

        if not info:
            _log.info("embedder_probe_skipped", base_url=self._base_url)
            self._model = await self._probe_by_embedding()
            return

        served = str(info.get("model_id") or self._configured_model)
        max_tokens = int(info.get("max_input_length") or self._model.max_input_tokens)

        if served != self._configured_model:
            # Not fatal, and worth shouting about: every vector already in the
            # index came from the configured model, and this one will not match.
            _log.warning(
                "embedding_model_mismatch",
                configured=self._configured_model,
                served=served,
            )

        probed = await self._probe_by_embedding()
        self._model = EmbeddingModel(
            name=served, dimensions=probed.dimensions, max_input_tokens=max_tokens
        )

        if probed.dimensions != self._configured_dimensions:
            raise DependencyUnavailableError(
                "embedding provider",
                log_detail=(
                    f"configured dimensions {self._configured_dimensions} but the server "
                    f"produces {probed.dimensions}; a mismatched index is unsearchable"
                ),
            )

    async def _probe_by_embedding(self) -> EmbeddingModel:
        """Measure dimensionality by embedding one token.

        The only portable way to learn it: the OpenAI interface has no endpoint
        that reports it, and the value has to be right before a collection is
        created with it.
        """
        result = await self._request(["dimension probe"])
        return EmbeddingModel(
            name=self._configured_model,
            dimensions=len(result.vectors[0]),
            max_input_tokens=self._model.max_input_tokens,
        )

    async def _request(self, inputs: Sequence[str]) -> EmbeddingBatch:
        last: Exception | None = None

        for attempt in range(1, self._max_attempts + 1):
            try:
                response = await self._http.post(
                    "/embeddings",
                    json={"input": list(inputs), "model": self._configured_model},
                )
            except httpx.HTTPError as exc:
                last = exc
                await self._backoff(attempt)
                continue

            if response.status_code == 200:
                return self._parse(response.json(), len(inputs))

            if response.status_code == _PAYLOAD_TOO_LARGE:
                # Content, not transport. Retrying sends the same bytes and
                # gets the same answer, and the caller can act on it.
                raise InvalidArgumentError(
                    "That passage is too long for the embedding model.",
                    log_detail=f"413 from embedding server: {response.text[:200]}",
                    field_violations={
                        "text": f"must fit within {self._model.max_input_tokens} tokens"
                    },
                )

            if response.status_code in _RETRYABLE_STATUS and attempt < self._max_attempts:
                await self._backoff(attempt)
                continue

            raise DependencyUnavailableError(
                "embedding provider",
                log_detail=f"HTTP {response.status_code} from {self._base_url}/embeddings",
            )

        raise DependencyUnavailableError(
            "embedding provider",
            log_detail=f"{type(last).__name__} after {self._max_attempts} attempts",
        )

    @staticmethod
    async def _backoff(attempt: int) -> None:
        # Exponential, capped. A model server under load recovers slowly, and
        # retrying hard is how a slow dependency becomes a dead one.
        await asyncio.sleep(min(0.25 * 2 ** (attempt - 1), 2.0))

    def _parse(self, payload: dict[str, Any], expected: int) -> EmbeddingBatch:
        data = payload.get("data")
        if not isinstance(data, list) or len(data) != expected:
            raise DependencyUnavailableError(
                "embedding provider",
                log_detail=f"expected {expected} embeddings, got {type(data).__name__}",
            )

        # The interface permits results in any order and identifies them by
        # `index`. Sorting is cheap; assuming order is how vectors end up
        # attached to the wrong chunks.
        ordered = sorted(data, key=lambda item: int(item.get("index", 0)))

        vectors = tuple(tuple(float(v) for v in item["embedding"]) for item in ordered)
        usage = payload.get("usage") or {}
        return EmbeddingBatch(vectors=vectors, prompt_tokens=int(usage.get("prompt_tokens", 0)))
