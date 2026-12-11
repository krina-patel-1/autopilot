import pytest

from autopilot.settings import normalize_database_url

GOOD = "postgresql+psycopg://u:pw@host.internal:5432/db"


@pytest.mark.parametrize("raw", [
    "postgresql://u:pw@host.internal:5432/db",
    "postgres://u:pw@host.internal:5432/db",
    "  postgresql://u:pw@host.internal:5432/db\n",
    '"postgresql://u:pw@host.internal:5432/db"',
    " 'postgresql://u:pw@host.internal:5432/db' ",
])
def test_pasted_urls_are_cleaned(raw):
    assert normalize_database_url(raw) == GOOD


@pytest.mark.parametrize("raw", ["", "   ", '""'])
def test_empty_falls_back_to_sqlite(raw):
    assert normalize_database_url(raw).startswith("sqlite:///")


def test_bad_url_error_does_not_leak_the_password():
    with pytest.raises(RuntimeError) as err:
        normalize_database_url("DATABASE_URL=postgresql://u:s3cret@host/db")
    assert "s3cret" not in str(err.value)


def test_unresolved_reference_is_named():
    with pytest.raises(RuntimeError, match="unresolved"):
        normalize_database_url("${{Postgres.DATABASE_URL}}")
