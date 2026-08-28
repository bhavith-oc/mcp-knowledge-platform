"""S3-compatible object storage.

Only standard S3 operations are used -- `put_object`, `get_object`,
`head_object`, `delete_object` -- so MinIO locally and AWS S3 in production are
genuinely interchangeable rather than nominally so.
"""

from __future__ import annotations

from types import TracebackType
from typing import Any, Self

import aioboto3
from aiobotocore.config import AioConfig
from botocore.exceptions import BotoCoreError, ClientError

from knowledge_platform.domain.errors import DependencyUnavailableError, NotFoundError
from knowledge_platform.infrastructure.logging import get_logger

_log = get_logger(__name__)

# Response codes meaning "the key is not there", which differ between S3
# operations: get_object says NoSuchKey, head_object says 404.
_MISSING = {"NoSuchKey", "404", "NoSuchBucket"}


class S3ObjectStore:
    """Implements the `ObjectStore` port against any S3-compatible service."""

    def __init__(
        self,
        *,
        bucket: str,
        endpoint_url: str | None,
        region: str,
        access_key_id: str,
        secret_access_key: str,
        use_path_style: bool = True,
    ) -> None:
        self._bucket = bucket
        self._endpoint_url = endpoint_url
        self._session = aioboto3.Session(
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name=region,
        )
        self._config = AioConfig(
            # MinIO requires path-style addressing; AWS S3 accepts it. Choosing
            # it keeps one code path for both.
            s3={"addressing_style": "path" if use_path_style else "virtual"},
            # Bounded, so a hung object store surfaces as a slow request rather
            # than a request that never returns.
            connect_timeout=5,
            read_timeout=30,
            # botocore retries idempotent operations itself. Every operation
            # used here is idempotent, so this is safe.
            retries={"max_attempts": 3, "mode": "standard"},
        )
        self._client: Any | None = None
        self._context: Any | None = None

    async def open(self) -> None:
        """Create the underlying client.

        Separate from construction for the same reason the database pool is:
        building the application must not require a reachable dependency.
        """
        self._context = self._session.client(
            "s3", endpoint_url=self._endpoint_url, config=self._config
        )
        self._client = await self._context.__aenter__()
        _log.info("object_store_opened", bucket=self._bucket)

    async def close(self) -> None:
        if self._context is not None:
            await self._context.__aexit__(None, None, None)
            self._context = None
            self._client = None
            _log.info("object_store_closed")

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
    def _s3(self) -> Any:
        if self._client is None:
            raise RuntimeError("object store used before open()")
        return self._client

    async def put(
        self,
        key: str,
        content: bytes,
        *,
        content_type: str,
        metadata: dict[str, str] | None = None,
    ) -> None:
        try:
            await self._s3.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=content,
                ContentType=content_type,
                # S3 user metadata must be ASCII header-safe. Values here are
                # server-generated (hashes, ids), never raw filenames.
                Metadata=metadata or {},
            )
        except (ClientError, BotoCoreError) as exc:
            raise self._translate(exc, key) from exc

    async def get(self, key: str) -> bytes:
        try:
            response = await self._s3.get_object(Bucket=self._bucket, Key=key)
            body: bytes = await response["Body"].read()
            return body
        except (ClientError, BotoCoreError) as exc:
            raise self._translate(exc, key) from exc

    async def delete(self, key: str) -> None:
        try:
            # S3 delete is idempotent: removing an absent key succeeds. That is
            # what makes a retried cleanup step safe.
            await self._s3.delete_object(Bucket=self._bucket, Key=key)
        except (ClientError, BotoCoreError) as exc:
            raise self._translate(exc, key) from exc

    async def exists(self, key: str) -> bool:
        try:
            await self._s3.head_object(Bucket=self._bucket, Key=key)
            return True
        except ClientError as exc:
            if self._error_code(exc) in _MISSING:
                return False
            raise self._translate(exc, key) from exc
        except BotoCoreError as exc:
            raise self._translate(exc, key) from exc

    async def ping(self) -> str:
        """Confirm the bucket is reachable and exists.

        `head_bucket` rather than `list_buckets`: it checks the one bucket this
        application uses, and needs no permission to enumerate others.
        """
        try:
            await self._s3.head_bucket(Bucket=self._bucket)
        except (ClientError, BotoCoreError) as exc:
            raise self._translate(exc, self._bucket) from exc
        return f"bucket {self._bucket}"

    @staticmethod
    def _error_code(exc: ClientError) -> str:
        return str(exc.response.get("Error", {}).get("Code", ""))

    def _translate(self, exc: Exception, key: str) -> Exception:
        """Map a client error to the domain taxonomy.

        The botocore message can carry the endpoint URL and, in some failure
        modes, credentials, so it goes to `log_detail` and never to the client.
        """
        if isinstance(exc, ClientError) and self._error_code(exc) in _MISSING:
            return NotFoundError(
                "That document content is not available.",
                log_detail=f"object store key {key!r} not found",
            )
        return DependencyUnavailableError(
            "object storage", log_detail=f"{type(exc).__name__} on key {key!r}"
        )
