"""Finished explainers over the synthetic environments, for previews and tests.

The articles in ``samples/`` were written by the real agents from public announcements and the
invented companies in ``sample_environment``. Impact groups are stored as queries and counted
here, so a preview shows the same tables as a report over a large tenant.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from scripts.offline_graph import OfflineResourceGraph
from scripts.sample_environment import large_sample_tables, sample_tables
from src.agent.models import UpdateReport
from src.agent.research import build_group
from src.rss.parser import AzureUpdate

SAMPLES = Path(__file__).parent / "samples"
ENTERPRISE_SUBSCRIPTIONS = 720
ENTERPRISE_RESOURCES = 100_000


async def sample_reports(
    subscriptions: int = ENTERPRISE_SUBSCRIPTIONS, resources: int = ENTERPRISE_RESOURCES
) -> list[tuple[AzureUpdate, UpdateReport]]:
    """Load every sample with its impact groups counted in the matching environment."""
    graphs = {
        "retail": OfflineResourceGraph(sample_tables()),
        "enterprise": OfflineResourceGraph(large_sample_tables(subscriptions, resources)),
    }
    samples = []
    for path in sorted(SAMPLES.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        graph = graphs[data["environment"]]
        groups = []
        for entry in data["report"].pop("impact_groups"):
            result = await graph.query(entry["kql"])
            group = await build_group(graph, entry["id"], entry["label"], result)
            if group is not None:
                groups.append(group)
        update = dict(data["update"])
        update["published_date"] = datetime.fromisoformat(update["published_date"])
        samples.append(
            (AzureUpdate(**update), UpdateReport(**data["report"], impact_groups=groups))
        )
    return samples
