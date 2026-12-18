"""DynamoDB repository using conditional, all-or-nothing boto3 transactions."""

from collections.abc import Iterator
from typing import TYPE_CHECKING, Any, Protocol
from uuid import uuid4

if TYPE_CHECKING:
    from botocore.exceptions import ClientError

from .repository import (
    Action,
    AmbiguousWrite,
    Record,
    RetryableStorageError,
    StorageError,
    TransactionConflict,
    TransactionLimitError,
    VersionCheck,
    WriteConflict,
    check_reads,
    check_writes,
)
from .settings import DynamoSettings

_THROTTLED = {
    "ProvisionedThroughputExceeded",
    "ProvisionedThroughputExceededException",
    "ThrottlingError",
    "ThrottlingException",
    "RequestLimitExceeded",
}
_CONFLICT = {"ConditionalCheckFailed", "ConditionalCheckFailedException"}
_TRANSACTION_CONFLICT = {"TransactionConflict", "TransactionConflictException"}
_AMBIGUOUS = {"TransactionInProgressException", "InternalServerError", "ServiceUnavailable"}
OPERATION_INDEX = "operation-due"


def client(settings: DynamoSettings) -> Any:
    import boto3
    from botocore.config import Config

    options = {
        "region_name": settings.region,
        "config": Config(
            connect_timeout=2,
            read_timeout=5,
            max_pool_connections=128,
            retries={"total_max_attempts": 1},
            ignore_configured_endpoint_urls=True,
        ),
    }
    if settings.mode == "local":
        options.update(
            endpoint_url=settings.endpoint,
            aws_access_key_id="wintergridlocal",
            aws_secret_access_key="wintergridlocal",
        )
        options["config"] = options["config"].merge(Config(proxies={}))
    return boto3.client("dynamodb", **options)


def _key(key: str) -> dict:
    return {"pk": {"S": key}}


def _encode(record: Record) -> dict:
    item = {
        **_key(record.key),
        "revision": {"N": str(record.version)},
        "payload": {"S": record.payload},
    }
    if record.operation_due is not None:
        item["operation_queue"] = {"S": "optimization"}
        item["operation_due"] = {"N": str(record.operation_due)}
    return item


def _decode(item: dict) -> Record:
    due = item.get("operation_due")
    return Record(
        item["pk"]["S"],
        int(item["revision"]["N"]),
        item["payload"]["S"],
        int(due["N"]) if due else None,
    )


class _ErrorResponse(Protocol):
    @property
    def response(self) -> dict: ...


def _error(error: "_ErrorResponse | ClientError", *, write: bool) -> Exception:
    failure = error.response["Error"]
    code = failure["Code"]
    message = failure.get("Message", code)
    if code == "TransactionCanceledException":
        reasons = {
            item["Code"]
            for item in error.response.get("CancellationReasons", [])
            if item.get("Code") not in {None, "None"}
        }
        if not reasons and "[" in message:
            reasons = set(message.rsplit("[", 1)[1].partition("]")[0].replace(" ", "").split(","))
            reasons.discard("None")
        if reasons and reasons <= (_THROTTLED | _CONFLICT | _TRANSACTION_CONFLICT):
            if reasons & _TRANSACTION_CONFLICT:
                return TransactionConflict(message)
            if reasons & _CONFLICT:
                return WriteConflict(message)
            return RetryableStorageError(message)
    if code in _TRANSACTION_CONFLICT:
        return TransactionConflict(message)
    if code in _CONFLICT:
        return WriteConflict(message)
    if code in _THROTTLED:
        return RetryableStorageError(message)
    if (
        code in _AMBIGUOUS
        or error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0) >= 500
    ):
        return AmbiguousWrite(message) if write else RetryableStorageError(message)
    text = message.lower()
    if (
        "size" in text and any(word in text for word in ("limit", "too large", "exceed"))
    ) or "4 mb" in text:
        return TransactionLimitError(message)
    return StorageError(f"{code}: {message}")


class DynamoRepository:
    def __init__(self, settings: DynamoSettings, *, sdk_client: Any | None = None) -> None:
        self.settings = settings
        self.client = client(settings) if sdk_client is None else sdk_client
        self.table = settings.table

    def _call(self, method: str, *, write: bool = False, **arguments: Any) -> dict:
        from botocore.exceptions import ClientError, ConnectionError, HTTPClientError

        try:
            return getattr(self.client, method)(**arguments)
        except ClientError as error:
            raise _error(error, write=write) from error
        except (ConnectionError, HTTPClientError) as error:
            failure = AmbiguousWrite if write else RetryableStorageError
            raise failure(f"DynamoDB transport failed during {method}") from error

    def initialize_local_table(self, *, operation_index: bool = False) -> None:
        if self.settings.mode != "local":
            raise ValueError("table initialization is available only for DynamoDB Local")
        attributes = [{"AttributeName": "pk", "AttributeType": "S"}]
        indexes = {}
        if operation_index:
            attributes.extend(
                [
                    {"AttributeName": "operation_queue", "AttributeType": "S"},
                    {"AttributeName": "operation_due", "AttributeType": "N"},
                ]
            )
            indexes["GlobalSecondaryIndexes"] = [
                {
                    "IndexName": OPERATION_INDEX,
                    "KeySchema": [
                        {"AttributeName": "operation_queue", "KeyType": "HASH"},
                        {"AttributeName": "operation_due", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "KEYS_ONLY"},
                }
            ]
        try:
            self.client.create_table(
                TableName=self.table,
                KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
                AttributeDefinitions=attributes,
                BillingMode="PAY_PER_REQUEST",
                **indexes,
            )
        except self.client.exceptions.ResourceInUseException:
            pass
        self.client.get_waiter("table_exists").wait(
            TableName=self.table, WaiterConfig={"Delay": 1, "MaxAttempts": 15}
        )
        table = self.client.describe_table(TableName=self.table)["Table"]
        if table["KeySchema"] != [{"AttributeName": "pk", "KeyType": "HASH"}]:
            raise StorageError("configured table does not use the WinterGrid partition key")
        if operation_index and not any(
            index["IndexName"] == OPERATION_INDEX
            for index in table.get("GlobalSecondaryIndexes", [])
        ):
            raise StorageError("configured table lacks the operation recovery index")

    def due_operations(self, before: int, limit: int) -> tuple[str, ...]:
        page = self._call(
            "query",
            TableName=self.table,
            IndexName=OPERATION_INDEX,
            KeyConditionExpression="operation_queue = :queue AND operation_due <= :due",
            ExpressionAttributeValues={":queue": {"S": "optimization"}, ":due": {"N": str(before)}},
            Limit=limit,
        )
        return tuple(row["pk"]["S"].removeprefix("api-operation#") for row in page["Items"])

    def get(self, key: str) -> Record | None:
        response = self._call("get_item", TableName=self.table, Key=_key(key), ConsistentRead=True)
        return _decode(response["Item"]) if "Item" in response else None

    def read(self, keys: tuple[str, ...]) -> dict[str, Record]:
        check_reads(keys)
        if not keys:
            return {}
        items = [{"Get": {"TableName": self.table, "Key": _key(key)}} for key in keys]
        response = self._call("transact_get_items", TransactItems=items)
        records = [_decode(row["Item"]) for row in response["Responses"] if "Item" in row]
        return {record.key: record for record in records}

    def commit(self, writes: tuple[Action, ...]) -> None:
        check_writes(writes)
        operations = []
        for write in writes:
            if isinstance(write, VersionCheck):
                operations.append(
                    {
                        "ConditionCheck": {
                            "TableName": self.table,
                            "Key": _key(write.key),
                            "ConditionExpression": "#revision = :expected",
                            "ExpressionAttributeNames": {"#revision": "revision"},
                            "ExpressionAttributeValues": {
                                ":expected": {"N": str(write.expected_version)}
                            },
                        }
                    }
                )
                continue
            put = {"TableName": self.table, "Item": _encode(write.record)}
            if write.expected_version is None:
                put.update(
                    ConditionExpression="attribute_not_exists(#pk)",
                    ExpressionAttributeNames={"#pk": "pk"},
                )
            else:
                put.update(
                    ConditionExpression="#revision = :expected",
                    ExpressionAttributeNames={"#revision": "revision"},
                    ExpressionAttributeValues={":expected": {"N": str(write.expected_version)}},
                )
            operations.append({"Put": put})
        # The persistent operation record is the idempotency boundary. Each fresh
        # attempt has its own SDK token because optimistic re-planning can change the writes.
        self._call(
            "transact_write_items",
            write=True,
            TransactItems=operations,
            ClientRequestToken=str(uuid4()),
        )

    def scan(self, prefix: str) -> Iterator[Record]:
        arguments = {
            "TableName": self.table,
            "ConsistentRead": True,
            "FilterExpression": "begins_with(#pk, :prefix)",
            "ExpressionAttributeNames": {"#pk": "pk"},
            "ExpressionAttributeValues": {":prefix": {"S": prefix}},
        }
        while True:
            page = self._call("scan", **arguments)
            yield from map(_decode, page["Items"])
            if "LastEvaluatedKey" not in page:
                break
            arguments["ExclusiveStartKey"] = page["LastEvaluatedKey"]
