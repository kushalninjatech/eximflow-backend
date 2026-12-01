"""S3-compatible storage (AWS S3 in cells, RustFS locally)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.clients.storage.base import content_disposition, tenant_key
from app.core.config import Settings
from app.core.tenancy import TenantContext

if TYPE_CHECKING:
    from mypy_boto3_s3.client import S3Client


class S3Storage:
    def __init__(self, settings: Settings) -> None:
        self._bucket = settings.s3_bucket
        self._client: S3Client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            region_name=settings.s3_region,
            aws_access_key_id=settings.s3_access_key.get_secret_value(),
            aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=2,
                read_timeout=10,
                retries={"max_attempts": 2},
            ),
        )

    async def ping(self) -> None:
        await asyncio.to_thread(self._client.head_bucket, Bucket=self._bucket)

    async def ensure_bucket(self) -> None:
        try:
            await self.ping()
        except ClientError:
            await asyncio.to_thread(self._client.create_bucket, Bucket=self._bucket)

    async def put(self, ctx: TenantContext, key: str, data: bytes, content_type: str) -> None:
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self._bucket,
            Key=tenant_key(ctx, key),
            Body=data,
            ContentType=content_type,
        )

    async def get(self, ctx: TenantContext, key: str) -> bytes:
        resp = await asyncio.to_thread(
            self._client.get_object, Bucket=self._bucket, Key=tenant_key(ctx, key)
        )
        return await asyncio.to_thread(resp["Body"].read)

    async def signed_url(
        self,
        ctx: TenantContext,
        key: str,
        expires: timedelta,
        *,
        download_name: str | None = None,
    ) -> str:
        params: dict[str, str] = {"Bucket": self._bucket, "Key": tenant_key(ctx, key)}
        if download_name is not None:
            params["ResponseContentDisposition"] = content_disposition(download_name)
        return await asyncio.to_thread(
            self._client.generate_presigned_url,
            "get_object",
            Params=params,
            ExpiresIn=int(expires.total_seconds()),
        )
