"""Source integrations.

Each integration turns an external system into :class:`devin_pilot.models.SourceDataset`
so the analysis pipeline never depends on a vendor payload shape. GitHub is the only
fully implemented source today; :class:`ActivitySource` is the seam for adding Jira,
Linear, GitLab or CI providers later.
"""

from devin_pilot.integrations.base import ActivitySource

__all__ = ["ActivitySource"]
