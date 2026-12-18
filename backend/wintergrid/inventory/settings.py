"""Environment configuration for DynamoDB Local and pre-existing cloud tables."""

import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class DynamoSettings:
    mode: str = "local"
    table: str = "wintergrid-inventory"
    region: str = "ap-south-1"
    endpoint: str | None = "http://127.0.0.1:8000"

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,255}", self.table):
            raise ValueError("invalid DynamoDB table name")
        if self.mode not in {"local", "cloud"}:
            raise ValueError("WINTERGRID_DATABASE_MODE must be local or cloud")
        if self.mode == "cloud":
            if self.endpoint is not None:
                raise ValueError("cloud configuration may not specify a DynamoDB endpoint")
            return
        url = urlsplit(self.endpoint or "")
        if (
            url.scheme != "http"
            or url.hostname not in {"127.0.0.1", "localhost", "::1"}
            or url.port is None
            or url.port == 0
            or url.path not in {"", "/"}
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise ValueError("DynamoDB Local requires an HTTP loopback endpoint with a port")

    @classmethod
    def from_env(cls) -> "DynamoSettings":
        mode = os.getenv("WINTERGRID_DATABASE_MODE", "local")
        endpoint = os.getenv("WINTERGRID_DYNAMODB_ENDPOINT")
        if mode == "local" and endpoint is None:
            port = os.getenv("WINTERGRID_DYNAMODB_PORT", "8000")
            endpoint = f"http://127.0.0.1:{port}"
        return cls(
            mode=mode,
            table=os.getenv("WINTERGRID_DYNAMODB_TABLE", "wintergrid-inventory"),
            region=os.getenv("WINTERGRID_AWS_REGION", os.getenv("AWS_REGION", "ap-south-1")),
            endpoint=endpoint,
        )
