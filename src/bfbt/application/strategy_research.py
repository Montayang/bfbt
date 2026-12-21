"""Public application surface for supervised signal-to-Event strategy research.

All functions require an explicit RuntimeContext. Runtime policy/admission remains
owned by the integrating environment; no function here administers members.
"""
from bfbt.strategy_research.service import freeze, inspect_request, load_plan, run_plan, strategy_sheet
from bfbt.strategy_research.experiments import freeze_experiment, run_experiment, select_candidate, freeze_confirmation
from bfbt.strategy_research.benchmarks import freeze_benchmark, run_benchmark
from bfbt.strategy_research.library import publish_recipe, discover
from bfbt.strategy_research.signals import from_factor, from_predictions, from_saved_study, equal_weight, publish_signal, resolve_signal
from bfbt.strategy_research.jobs import start, status, resume, cancel
from bfbt.strategy_research.reports import explain, rebuild_report

__all__ = ["freeze", "inspect_request", "load_plan", "run_plan", "strategy_sheet", "freeze_experiment", "run_experiment",
           "select_candidate", "freeze_confirmation", "freeze_benchmark", "run_benchmark", "publish_recipe", "discover",
           "from_factor", "from_predictions", "from_saved_study", "equal_weight", "publish_signal", "resolve_signal",
           "start", "status", "resume", "cancel", "explain", "rebuild_report"]
