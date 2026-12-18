"""Lambda handlers shared by SAM and local integration tests."""

import os
from functools import lru_cache
from logging import getLogger

import boto3
from botocore.config import Config

from wintergrid.api.application import Application
from wintergrid.api.http import create_app
from wintergrid.inventory.dynamo import DynamoRepository
from wintergrid.inventory.repository import StorageError
from wintergrid.inventory.settings import DynamoSettings

from .events import Publisher, process_event, recover_due
from .gateway import http_handler, resolve_verified_principal

LOGGER = getLogger(__name__)


@lru_cache
def repository():
    return DynamoRepository(DynamoSettings.from_env())


@lru_cache
def application():
    return Application(
        repository(),
        float(os.getenv("WINTERGRID_API_ALLOCATION_SECONDS", "3")),
        float(os.getenv("WINTERGRID_API_ROUTING_SECONDS", "1")),
    )


@lru_cache
def publisher():
    return Publisher(
        boto3.client(
            "events",
            config=Config(
                connect_timeout=1,
                read_timeout=2,
                retries={"total_max_attempts": 1},
                ignore_configured_endpoint_urls=True,
            ),
        ),
        os.environ["WINTERGRID_EVENT_BUS"],
    )


@lru_cache
def api_app():
    return create_app(
        application(),
        settings=DynamoSettings.from_env(),
        resolve_identity=resolve_verified_principal,
        dispatch=lambda event_id: publisher()(event_id),
    )


def api(event, _context):
    return http_handler(api_app(), event)


def worker(event, _context):
    try:
        return process_event(application(), event)
    except StorageError:
        LOGGER.error("worker_storage_failure")
        raise StorageError("optimization storage unavailable") from None


def recovery(event, _context):
    if (event.get("source"), event.get("detail-type")) != ("aws.events", "Scheduled Event"):
        raise ValueError("unexpected recovery event")
    return recover_due(repository(), publisher().publish)
