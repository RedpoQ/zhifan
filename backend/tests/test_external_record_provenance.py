"""Provenance rules of one external learning record (#118) and their error type."""
from __future__ import annotations

import pytest

from app.services import activity_service
from app.services.activity_errors import ActivityError
from app.services.external_record_provenance import (
    SOURCE_URL_MAX_LENGTH,
    normalize_platform,
    normalize_source_url,
    require_calendar_day,
)


def test_the_activity_domain_keeps_one_error_type_across_the_split():
    assert activity_service.ActivityError is ActivityError


@pytest.mark.parametrize("value", [None, "", "   ", "\t \n"])
def test_an_unstated_platform_is_null_not_an_empty_label(value):
    assert normalize_platform(value) is None


def test_a_stated_platform_is_trimmed_and_kept_verbatim():
    assert normalize_platform("  B站 ") == "B站"
    assert normalize_platform("Coursera") == "Coursera"


def test_a_platform_that_is_not_text_or_too_long_is_refused():
    with pytest.raises(ActivityError) as not_text:
        normalize_platform(7)
    assert not_text.value.code == "INVALID_EXTERNAL_RECORD"
    assert not_text.value.status == 422

    with pytest.raises(ActivityError) as too_long:
        normalize_platform("长" * 81)
    assert too_long.value.code == "INVALID_EXTERNAL_RECORD"
    assert "80" in str(too_long.value)


@pytest.mark.parametrize("value", [None, "", "   "])
def test_an_unstated_link_is_null(value):
    assert normalize_source_url(value) is None


@pytest.mark.parametrize("value", ["https://example.com/a", "HTTP://Example.COM/b"])
def test_a_stated_link_keeps_its_own_spelling(value):
    assert normalize_source_url(f"  {value} ") == value


@pytest.mark.parametrize("value", ["example.com/a", "ftp://example.com/a", "javascript:alert(1)"])
def test_a_link_without_an_http_scheme_is_refused(value):
    with pytest.raises(ActivityError) as refused:
        normalize_source_url(value)
    assert refused.value.code == "INVALID_EXTERNAL_RECORD"


def test_a_link_over_the_bound_or_not_text_is_refused():
    with pytest.raises(ActivityError) as too_long:
        normalize_source_url("https://example.com/" + "a" * SOURCE_URL_MAX_LENGTH)
    assert too_long.value.code == "INVALID_EXTERNAL_RECORD"

    with pytest.raises(ActivityError) as not_text:
        normalize_source_url(7)
    assert not_text.value.code == "INVALID_EXTERNAL_RECORD"


@pytest.mark.parametrize("value", ["2026-12-28", "2026-01-01"])
def test_a_calendar_day_is_accepted(value):
    assert require_calendar_day(value) is None


@pytest.mark.parametrize("value", ["2026-12-8", "2026/12/28", "20261228", "2026-13-01", ""])
def test_anything_that_is_not_a_calendar_day_is_refused(value):
    with pytest.raises(ActivityError) as refused:
        require_calendar_day(value)
    assert refused.value.code == "INVALID_EXTERNAL_RECORD"
    assert refused.value.status == 422
