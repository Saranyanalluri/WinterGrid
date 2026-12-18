"""Exercise independent SDK clients, processes and optimistic transactions."""

from concurrent.futures import ThreadPoolExecutor
from functools import partial
from multiprocessing import get_context
from queue import Empty
from threading import BrokenBarrierError
from time import perf_counter

from .benchmark import prepare_contention, reconcile_contention, sample
from .dynamo import DynamoRepository
from .service import InventoryService


def _release(clock):
    clock.value = perf_counter()


def _batch(settings, offsets, commands, ready, complete):
    try:
        service = InventoryService(DynamoRepository(settings))

        def reserve(command):
            ready.wait(timeout=90)
            return sample(service, command)

        with ThreadPoolExecutor(max_workers=len(commands)) as workers:
            outcomes = list(workers.map(reserve, commands))
        complete.put(("ok", tuple(zip(offsets, outcomes, strict=True))))
    except Exception as exc:
        complete.put(("error", type(exc).__name__))


def run_multiprocess(repository, requests: int, stock: int, processes: int):
    if repository.settings.mode != "local":
        raise ValueError("multiprocess benchmarking requires DynamoDB Local")
    if not __debug__:
        raise RuntimeError("benchmark reconciliation requires Python assertions")
    if not 2 <= processes <= requests or not 0 < stock <= requests:
        raise ValueError("benchmark requires 2 <= processes <= requests and 0 < stock <= requests")

    commands = prepare_contention(repository, requests, stock)
    ctx = get_context("spawn")
    clock = ctx.Value("d", 0)
    ready = ctx.Barrier(requests + 1, action=partial(_release, clock))
    complete = ctx.Queue()
    children = []
    try:
        for worker in range(processes):
            indexes = tuple(range(worker, requests, processes))
            process = ctx.Process(
                target=_batch,
                args=(repository.settings, indexes, commands[worker::processes], ready, complete),
            )
            process.start()
            children.append(process)
        ready.wait(timeout=90)
        samples = {}
        deadline = perf_counter() + 120
        for _ in children:
            status, payload = complete.get(timeout=max(0.1, deadline - perf_counter()))
            if status != "ok":
                raise RuntimeError(f"reservation worker failed: {payload}")
            samples.update(payload)
        for process in children:
            process.join(timeout=5)
            if process.exitcode != 0:
                raise RuntimeError("reservation worker did not exit cleanly")
    except (BrokenBarrierError, Empty) as exc:
        raise RuntimeError(
            "reservation processes did not complete their synchronized wave"
        ) from exc
    finally:
        for process in children:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
            process.close()
        complete.close()
    measured = reconcile_contention(
        repository,
        commands,
        [samples[index] for index in range(requests)],
        stock,
        requests,
        clock.value,
    )
    if len(measured["process_ids"]) != processes:
        raise AssertionError("contention wave did not use the requested independent processes")
    return measured
