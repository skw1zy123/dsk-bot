from datetime import UTC, datetime
from types import SimpleNamespace

from nexus.services.transcript import render_transcript


class FakeAuthor:
    id = 123

    def __str__(self) -> str:
        return "<script>"


def test_transcript_escapes_markup_and_includes_attachment_metadata():
    message = SimpleNamespace(
        author=FakeAuthor(),
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        content="<img src=x onerror=alert(1)>",
        attachments=[
            SimpleNamespace(url="https://cdn.example/file.png?a=1&b=2", filename="file.png", size=42)
        ],
    )
    result = render_transcript([message], title="Ticket <1>")
    assert "&lt;img" in result
    assert "&lt;script&gt; (123)" in result
    assert "file.png" in result
    assert "<img src=x" not in result
    assert "&lt;img src=x onerror=alert(1)&gt;" in result
