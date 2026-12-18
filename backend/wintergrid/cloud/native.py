"""Fail the image build if its native Linux runtime cannot solve."""

import json
import platform
import sys

import numpy
import ortools
import pandas
import pydantic_core
from ortools.constraint_solver import pywrapcp
from ortools.sat.python import cp_model


def main():
    if (sys.version_info[:2], platform.system(), platform.machine()) != (
        (3, 11),
        "Linux",
        "x86_64",
    ):
        raise RuntimeError("Expected Python 3.11 Linux x86_64")
    model = cp_model.CpModel()
    point = model.new_int_var(0, 10, "point")
    model.maximize(point)
    solver = cp_model.CpSolver()
    status = solver.solve(model)
    if status != cp_model.OPTIMAL or solver.value(point) != 10:
        raise RuntimeError("Native CP-SAT failed")
    manager = pywrapcp.RoutingIndexManager(2, 1, 0)
    routing = pywrapcp.RoutingModel(manager)
    cost = routing.RegisterTransitCallback(lambda left, right: int(left != right))
    routing.SetArcCostEvaluatorOfAllVehicles(cost)
    solution = routing.SolveWithParameters(pywrapcp.DefaultRoutingSearchParameters())
    if solution is None or solution.ObjectiveValue() != 2:
        raise RuntimeError("Native RoutingModel failed")
    if numpy.arange(3).sum() != 3 or pandas.Series([1, 2]).sum() != 3:
        raise RuntimeError("Native numeric dependencies failed")
    assert pydantic_core.SchemaValidator({"type": "int"}).validate_python("3") == 3
    print(
        json.dumps(
            {
                "python": platform.python_version(),
                "architecture": platform.machine(),
                "libc": platform.libc_ver(),
                "numpy": numpy.__version__,
                "pandas": pandas.__version__,
                "pydantic_core": pydantic_core.__version__,
                "ortools": ortools.__version__,
                "cp_sat_status": solver.status_name(status),
                "objective": solver.objective_value,
                "route_cost": solution.ObjectiveValue(),
            }
        )
    )


if __name__ == "__main__":
    main()
