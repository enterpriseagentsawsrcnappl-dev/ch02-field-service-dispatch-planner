"""Model adapter for the planning agent. The agent needs one call: `order` (rank candidate jobs
for a technician, with a reason that names priority and travel time).

OfflineModel is deterministic: priority first, then the shorter travel. BedrockModel asks a Bedrock
model through Converse when DISPATCH_MODEL_PROVIDER=bedrock; it is never used in tests.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

from app.config import Settings


class PlanningModel(Protocol):
    name: str

    def order(self, candidates: list[dict[str, Any]]) -> list[tuple[str, str]]: ...


class OfflineModel:
    name = "offline-priority-travel-v1"

    def order(self, candidates: list[dict[str, Any]]) -> list[tuple[str, str]]:
        ranked = sorted(candidates, key=lambda c: (-c["priority"], c["travel_min"], c["id"]))
        return [(c["id"], f"priority {c['priority']}, {c['travel_min']} min travel") for c in ranked]


class BedrockModel:
    """Orders candidates with a Bedrock model. Needs AWS credentials; not used in tests."""

    name = "bedrock"

    def __init__(self, settings: Settings) -> None:
        import boto3

        self._client = boto3.client("bedrock-runtime", region_name=settings.aws_region)
        self._model_id = settings.bedrock_model_id

    def order(self, candidates: list[dict[str, Any]]) -> list[tuple[str, str]]:
        prompt = ("Order these field jobs for one technician, most important first, weighing priority against "
                  'travel time. Reply as JSON {"order": [{"id": ..., "reason": ...}]}.\n' + json.dumps(candidates))
        resp = self._client.converse(modelId=self._model_id, messages=[{"role": "user", "content": [{"text": prompt}]}],
                                     inferenceConfig={"maxTokens": 400, "temperature": 0})
        out = json.loads(resp["output"]["message"]["content"][0]["text"])
        known = {c["id"] for c in candidates}
        return [(item["id"], str(item.get("reason", ""))[:120]) for item in out["order"] if item["id"] in known]


def build_model(settings: Settings) -> PlanningModel:
    return BedrockModel(settings) if settings.model_provider == "bedrock" else OfflineModel()
