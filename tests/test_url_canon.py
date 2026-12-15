import pytest

from dl.extract.url_canon import canonicalize_url


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://www.example.com/post/?utm_source=x&utm_medium=email", "https://example.com/post"),
        ("http://Example.COM/a?b=2&a=1", "https://example.com/a?a=1&b=2"),
        ("https://example.com/a#section", "https://example.com/a"),
        ("https://example.com/", "https://example.com/"),
        ("https://twitter.com/karpathy/status/123?s=20&t=abc", "https://x.com/karpathy/status/123"),
        ("https://youtu.be/dQw4w9WgXcQ?si=xyz", "https://youtube.com/watch?v=dQw4w9WgXcQ"),
        ("https://www.youtube.com/watch?v=abc&feature=share", "https://youtube.com/watch?v=abc"),
        (
            "https://news.ycombinator.com/item?id=42&ref=x",
            "https://news.ycombinator.com/item?id=42",
        ),
        (
            "https://old.reddit.com/r/LocalLLaMA/comments/x/",
            "https://reddit.com/r/LocalLLaMA/comments/x",
        ),
        (
            "https://foo.substack.com/p/bar?r=abc&triedRedirect=true",
            "https://foo.substack.com/p/bar",
        ),
        ("//example.com/x", "https://example.com/x"),
        ("https://example.com:8443/x", "https://example.com:8443/x"),
    ],
)
def test_canonicalize(raw, expected):
    assert canonicalize_url(raw) == expected


@pytest.mark.parametrize(
    "raw", ["", "mailto:a@b.c", "javascript:void(0)", "/relative/path", "ftp://x/y"]
)
def test_rejects_non_web_urls(raw):
    assert canonicalize_url(raw) is None
