from pathlib import Path

from dl.extract.links import extract_links, html_to_text, is_descriptive_anchor

HTML = (Path(__file__).parent / "fixtures" / "newsletter.html").read_text()


def test_extracts_content_links_with_context():
    links = extract_links(HTML)
    urls = [link.url for link in links]
    assert "https://example.substack.com/p/this-issue" not in urls  # "View in browser"
    assert "https://example.substack.com/p/older-issue" in urls  # own-site; dropped via skip_hosts
    repo = next(link for link in links if "github.com" in link.url)
    assert repo.anchor_text == "GitHub repo"
    assert "internal inference stack" in repo.context


def test_drops_newsletter_boilerplate():
    urls = [link.url for link in extract_links(HTML)]
    assert not any("subscribe" in u or "sharer" in u or "disable_email" in u for u in urls)


def test_skip_hosts():
    links = extract_links(HTML, skip_hosts={"example.substack.com"})
    assert not any("example.substack.com" in link.url for link in links)
    assert len(links) == 4  # repo, paper, tweet, HF model


def test_descriptive_anchor():
    assert is_descriptive_anchor("Validating the Comparison")
    assert is_descriptive_anchor("Qwen/Qwen-Drive-1.0-4B")
    assert not is_descriptive_anchor("here")
    assert not is_descriptive_anchor("source")
    assert not is_descriptive_anchor("[3]")
    assert not is_descriptive_anchor(None)


def test_html_to_text():
    assert html_to_text("<p>Hello <b>world</b></p><script>x()</script>") == "Hello world"
