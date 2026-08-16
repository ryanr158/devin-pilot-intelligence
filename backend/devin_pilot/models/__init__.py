"""Domain models for Devin Pilot Intelligence.

The models are split into three layers, deliberately:

* :mod:`devin_pilot.models.source` -- normalized *observations* collected from a
  source of engineering activity (GitHub today, Jira/GitLab/CI tomorrow).
* :mod:`devin_pilot.models.task` -- an engineering *task*: a pull request turned
  into measured features, plus the discovered task patterns they group into.
* :mod:`devin_pilot.models.opportunity` -- scored, ranked automation
  opportunities, pilot plans and experiment results.

Keeping the layers separate is what makes the analysis auditable: every number in
an opportunity can be traced back to the task features it was computed from, and
every task feature can be traced back to a source observation.
"""

from devin_pilot.models.opportunity import (
    Confidence,
    EvidenceItem,
    ExperimentOutcome,
    ExperimentRun,
    ExperimentTaskResult,
    ImpactLevel,
    Opportunity,
    OpportunityRanking,
    PilotPlan,
    PilotTask,
    PredictionComparison,
    ScoreComponent,
    SuitabilityScore,
)
from devin_pilot.models.report import (
    AnalysisReport,
    OrganizationSummary,
    RepositorySummary,
)
from devin_pilot.models.source import (
    Comment,
    Contributor,
    Issue,
    Organization,
    PullRequest,
    PullRequestCommit,
    PullRequestFile,
    Repository,
    RepositoryInfrastructure,
    Review,
    SourceDataset,
)
from devin_pilot.models.task import (
    TaskCategory,
    TaskFeatures,
    TaskObservation,
    TaskPattern,
    TaskPatternMetrics,
)

__all__ = [
    "AnalysisReport",
    "Comment",
    "Confidence",
    "Contributor",
    "EvidenceItem",
    "ExperimentOutcome",
    "ExperimentRun",
    "ExperimentTaskResult",
    "ImpactLevel",
    "Issue",
    "Opportunity",
    "OpportunityRanking",
    "Organization",
    "OrganizationSummary",
    "PilotPlan",
    "PilotTask",
    "PredictionComparison",
    "PullRequest",
    "PullRequestCommit",
    "PullRequestFile",
    "Repository",
    "RepositoryInfrastructure",
    "RepositorySummary",
    "Review",
    "ScoreComponent",
    "SourceDataset",
    "SuitabilityScore",
    "TaskCategory",
    "TaskFeatures",
    "TaskObservation",
    "TaskPattern",
    "TaskPatternMetrics",
]
