"""Source adapters. Importing this package registers every built-in adapter."""

from dl.adapters import arxiv, hf_papers, rss  # noqa: F401  (registration side effects)
from dl.adapters.base import ADAPTERS, ItemCandidate, RawDoc, SourceAdapter, get_adapter

__all__ = ["ADAPTERS", "ItemCandidate", "RawDoc", "SourceAdapter", "get_adapter"]
