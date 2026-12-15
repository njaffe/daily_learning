"""Load and validate config/sources.yaml."""

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

SourceKind = Literal["newsletter", "blog", "papers", "discussion", "social"]


class SourceConfig(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    name: str
    adapter: str
    kind: SourceKind
    trust: float = Field(default=0.5, ge=0, le=1)
    enabled: bool = True
    options: dict[str, Any] = Field(default_factory=dict)


class SourcesFile(BaseModel):
    sources: list[SourceConfig]


def load_sources(path: Path) -> list[SourceConfig]:
    data = yaml.safe_load(path.read_text())
    sources = SourcesFile.model_validate(data).sources
    keys = [s.key for s in sources]
    dupes = {k for k in keys if keys.count(k) > 1}
    if dupes:
        raise ValueError(f"duplicate source keys in {path}: {sorted(dupes)}")
    return sources
