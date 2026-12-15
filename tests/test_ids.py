import pytest

from dl.extract.ids import classify_url, find_arxiv_ids_in_text, normalize_arxiv_id


@pytest.mark.parametrize(
    "url",
    [
        "https://arxiv.org/abs/2610.31678",
        "https://arxiv.org/abs/2610.31678v3",
        "https://arxiv.org/pdf/2610.31678v1",
        "https://arxiv.org/pdf/2610.31678.pdf",
        "https://arxiv.org/html/2610.31678v2",
        "http://export.arxiv.org/abs/2610.31678",
        "https://www.alphaxiv.org/abs/2610.31678",
        "https://huggingface.co/papers/2610.31678",
        "https://doi.org/10.48550/arXiv.2610.31678",
    ],
)
def test_arxiv_variants_collapse_to_one_id(url):
    ref = classify_url(url)
    assert ref.canonical_id == "arxiv:2610.31678"
    assert ref.kind == "paper"
    assert ref.url == "https://arxiv.org/abs/2610.31678"


def test_old_style_arxiv_id():
    assert classify_url("https://arxiv.org/abs/cs/0101001v2").canonical_id == "arxiv:cs/0101001"


@pytest.mark.parametrize(
    ("url", "cid"),
    [
        ("https://github.com/DeepSeek-AI/DeepInfer", "github:deepseek-ai/deepinfer"),
        ("https://github.com/deepseek-ai/deepinfer.git", "github:deepseek-ai/deepinfer"),
        ("https://github.com/deepseek-ai/deepinfer/tree/main/src", "github:deepseek-ai/deepinfer"),
        ("https://github.com/deepseek-ai/deepinfer/issues/12", "github:deepseek-ai/deepinfer"),
    ],
)
def test_github_repo(url, cid):
    ref = classify_url(url)
    assert (ref.canonical_id, ref.kind) == (cid, "repo")


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/features/copilot",
        "https://github.com/deepseek-ai",
        "https://github.com/",
    ],
)
def test_github_non_repo_pages_fall_back_to_url(url):
    assert classify_url(url).kind == "article"


@pytest.mark.parametrize(
    ("url", "cid", "kind"),
    [
        (
            "https://huggingface.co/Qwen/Qwen-Drive-1.0-4B",
            "hf-model:Qwen/Qwen-Drive-1.0-4B",
            "model",
        ),
        (
            "https://huggingface.co/Qwen/Qwen-Drive-1.0-4B/tree/main",
            "hf-model:Qwen/Qwen-Drive-1.0-4B",
            "model",
        ),
        (
            "https://huggingface.co/datasets/HuggingFaceFW/fineweb",
            "hf-dataset:HuggingFaceFW/fineweb",
            "dataset",
        ),
        ("https://huggingface.co/spaces/owner/demo", "hf-space:owner/demo", "space"),
        (
            "https://huggingface.co/blog/some-post",
            "url:https://huggingface.co/blog/some-post",
            "article",
        ),
    ],
)
def test_huggingface(url, cid, kind):
    ref = classify_url(url)
    assert (ref.canonical_id, ref.kind) == (cid, kind)


@pytest.mark.parametrize(
    "url",
    [
        "https://x.com/karpathy/status/1234567890",
        "https://twitter.com/karpathy/status/1234567890?s=20",
        "https://mobile.twitter.com/karpathy/status/1234567890/photo/1",
    ],
)
def test_tweets(url):
    ref = classify_url(url)
    assert ref.canonical_id == "tweet:1234567890"
    assert ref.url == "https://x.com/karpathy/status/1234567890"


def test_x_profile_is_not_a_tweet():
    assert classify_url("https://x.com/karpathy").kind == "article"


def test_doi_and_fallback():
    assert classify_url("https://doi.org/10.1145/3290605").canonical_id == "doi:10.1145/3290605"
    assert classify_url("https://openai.com/index/x/?utm_source=a").canonical_id == (
        "url:https://openai.com/index/x"
    )
    assert classify_url("not a url") is None


def test_arxiv_ids_in_prose():
    text = "See arXiv:2609.00111v2 and ARXIV: 2610.31678, plus arXiv:2609.00111 again."
    assert find_arxiv_ids_in_text(text) == ["2609.00111", "2610.31678"]
    assert normalize_arxiv_id("2610.31678v4") == "2610.31678"
    assert normalize_arxiv_id("hello") is None
