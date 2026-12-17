"""Resource allocation planning against immutable inventory and demand snapshots."""

from .baselines import BASELINES, run_baseline
from .problem import AllocationProblem, validate_solution
from .solver import SolverConfig, SolverUnavailable, optimize

__all__ = [
    "BASELINES",
    "AllocationProblem",
    "SolverConfig",
    "SolverUnavailable",
    "optimize",
    "run_baseline",
    "validate_solution",
]
