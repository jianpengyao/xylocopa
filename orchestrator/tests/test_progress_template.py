"""The entry format that PROGRESS.md describes is the one that the import of its lessons reads."""

from agent_dispatcher import _INSIGHT_RE
from project_scaffolder import DEFAULT_PROGRESS
from routers.projects import _SECTION_DATE_RE


def test_described_entry_can_be_imported():
    example = DEFAULT_PROGRESS.split("<!--")[1].split("-->")[0]
    assert not _SECTION_DATE_RE.search(DEFAULT_PROGRESS)  # the example itself is no entry
    entry = example.replace("YYYY-MM-DD", "2026-01-02")
    assert _SECTION_DATE_RE.findall(entry) == ["2026-01-02"]
    assert len(_INSIGHT_RE.findall(entry)) == 1
