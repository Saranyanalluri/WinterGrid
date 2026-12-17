"""Deterministic greedy baselines that use the same allocation inputs and constraints."""

from time import perf_counter

from .problem import URGENCY_WEIGHT, AllocationProblem, Arc, Network
from .results import AllocationResult, Method, Status, build_plan

BASELINES = (Method.FIFO, Method.NEAREST_FIRST, Method.URGENCY_FIRST)


def run_baseline(problem: AllocationProblem, method: Method) -> AllocationResult:
    if method not in BASELINES:
        raise ValueError(f"unknown baseline: {method}")
    start = perf_counter()
    network = Network.build(problem)

    def order(arc: Arc) -> tuple:
        item = network.demands[arc.demand_id]
        fifo = (item.request.created_at, arc.demand_id, arc.center)
        if method is Method.NEAREST_FIRST:
            return (arc.metres, *fifo)
        if method is Method.URGENCY_FIRST:
            return (-URGENCY_WEIGHT[item.urgency], *fifo)
        return fifo

    stock = network.stock.copy()
    unmet = {
        demand_id: item.request.outstanding_quantity for demand_id, item in network.demands.items()
    }
    quantities = {}
    for arc in sorted(network.arcs, key=order):
        quantity = min(stock[arc.stock], unmet[arc.demand_id])
        if quantity > 0:
            quantities[arc.center, arc.demand_id] = quantity
            stock[arc.stock] -= quantity
            unmet[arc.demand_id] -= quantity
    plan = build_plan(network, network.materialize(quantities))
    return AllocationResult(
        method=method, status=Status.FEASIBLE, plan=plan, elapsed_seconds=perf_counter() - start
    )
