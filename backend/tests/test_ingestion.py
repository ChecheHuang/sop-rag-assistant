import pytest

from sop_rag.services.ingestion import InvalidDocumentError, clean_filename


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("設備保養SOP.pdf", "設備保養SOP.pdf"),
        (r"C:\fakepath\料號表.xlsx", "料號表.xlsx"),
        ("../../etc/passwd.md", "passwd.md"),
        ("  新人須知.md  ", "新人須知.md"),
    ],
)
def test_clean_filename_keeps_only_the_name(raw, expected):
    assert clean_filename(raw) == expected


@pytest.mark.parametrize("raw", [None, "", "   ", "C:\\"])
def test_clean_filename_rejects_missing_name(raw):
    with pytest.raises(InvalidDocumentError):
        clean_filename(raw)
