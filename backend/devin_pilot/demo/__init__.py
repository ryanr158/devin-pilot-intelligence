"""Demo mode: a realistic synthetic engineering organization.

The generator produces *raw engineering activity* (pull requests, issues, reviews,
CI outcomes), never analysis results. Every number the demo dashboard shows is
computed by the same pipeline that runs against real GitHub data.
"""

from devin_pilot.demo.synthetic import (
    DEMO_ORGANIZATION,
    SyntheticOrganizationSpec,
    generate_demo_dataset,
)

__all__ = ["DEMO_ORGANIZATION", "SyntheticOrganizationSpec", "generate_demo_dataset"]
