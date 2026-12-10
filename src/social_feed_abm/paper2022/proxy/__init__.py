"""Public API for proxy-compatible Paper-2022 estimation.

Everything exported here is strict-ineligible by construction.  Strict
``paper_literal`` execution remains in the parent package.
"""

from .data import (
    ProxyDatasetArtifact,
    ProxyDatasetSplitManifest,
    prepare_proxy_dataset,
)
from .follower import (
    FollowerProxyEstimate,
    FollowerProxyScenario,
    effective_participant_population,
    estimate_follower_proxy,
    paper_figure_inverse,
)
from .inference import (
    CounterfactualSensitivityResult,
    HoldoutResult,
    ProxyWorkflowResult,
    estimate_proxy_parameters,
    evaluate_proxy_holdout,
    run_proxy_sensitivity,
)
from .schema import (
    CompatibilityParticle,
    IdentifiabilityReport,
    Proxy2022Config,
    ProxyEvidence,
    ProxySplitManifest,
)

__all__ = [
    "CompatibilityParticle",
    "CounterfactualSensitivityResult",
    "FollowerProxyEstimate",
    "FollowerProxyScenario",
    "HoldoutResult",
    "IdentifiabilityReport",
    "Proxy2022Config",
    "ProxyDatasetArtifact",
    "ProxyDatasetSplitManifest",
    "ProxyEvidence",
    "ProxySplitManifest",
    "ProxyWorkflowResult",
    "effective_participant_population",
    "estimate_follower_proxy",
    "estimate_proxy_parameters",
    "evaluate_proxy_holdout",
    "paper_figure_inverse",
    "prepare_proxy_dataset",
    "run_proxy_sensitivity",
]
