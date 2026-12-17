"""Field cleaning: every format the extracts use, and the ways each field goes wrong."""
from datetime import date
from decimal import Decimal

import pytest

from crm_etl.parsers import (LEAD_STATUSES, InvalidValue, clean_name, parse_amount, parse_choice, parse_company_size,
                             parse_country, parse_date, parse_email, parse_phone)


class TestDates:
    @pytest.mark.parametrize("raw, expected", [
        ("2026-11-16", date(2026, 11, 16)),
        ("16/11/2026", date(2026, 11, 16)),
        ("16-Nov-2026", date(2026, 11, 16)),
        ("16-nov-2026", date(2026, 11, 16)),   # month case does not matter
        ("  2026-11-16 ", date(2026, 11, 16)),  # padding
        ("5/3/2026", date(2026, 3, 5)),         # single digits
    ])
    def test_supported_formats(self, raw, expected):
        assert parse_date(raw) == expected

    def test_slash_dates_are_day_first(self):
        # Ambiguous on its own; the dictionary says DD/MM and every contract in the data is then 365 days.
        assert parse_date("11/08/2026") == date(2026, 8, 11)

    @pytest.mark.parametrize("raw", ["31/02/2026", "2026-13-01", "00/01/2026"])
    def test_impossible_dates_are_rejected(self, raw):
        with pytest.raises(InvalidValue, match="impossible"):
            parse_date(raw)

    @pytest.mark.parametrize("raw", ["", "  ", None, "11/16/26", "Nov 16 2026", "16-Foo-2026", "2026/11/16"])
    def test_unknown_or_missing(self, raw):
        with pytest.raises(InvalidValue):
            parse_date(raw)


class TestEmail:
    def test_trims_and_lowercases(self):
        assert parse_email("  HANA.PATEL@BRIGHT-WORKS-57.EXAMPLE.COM ") == "hana.patel@bright-works-57.example.com"

    @pytest.mark.parametrize("raw", ["john.doe@@mail.com", "no-at-sign.com", "a@b", "x y@z.com", "a..b@x.com",
                                     "@x.com", "a@.com", ""])
    def test_invalid(self, raw):
        with pytest.raises(InvalidValue):
            parse_email(raw)


class TestPhone:
    @pytest.mark.parametrize("raw, expected", [
        ("(885) 555-6147", "+18855556147"),
        ("+91 9877834855", "+919877834855"),
        ("+91 98778 34855", "+919877834855"),
        ("+44 2079460000", "+442079460000"),
        ("885.555.6147", "+18855556147"),
    ])
    def test_normalised_to_e164(self, raw, expected):
        assert parse_phone(raw) == expected

    @pytest.mark.parametrize("raw", ["12345", "+91 12345", "555-1234", "call me", "+999 123456789"])
    def test_placeholders_and_junk(self, raw):
        with pytest.raises(InvalidValue):
            parse_phone(raw)


class TestCategories:
    @pytest.mark.parametrize("raw, code", [("India", "IN"), ("india", "IN"), ("IN", "IN"), ("USA", "US"), ("US", "US"),
                                           ("United States", "US"), ("UK", "GB"), ("United Kingdom", "GB"),
                                           ("Germany", "DE"), ("UAE", "AE"), (" uae ", "AE")])
    def test_country_spellings(self, raw, code):
        assert parse_country(raw) == code

    def test_unknown_country(self):
        with pytest.raises(InvalidValue, match="unknown country"):
            parse_country("Atlantis")

    @pytest.mark.parametrize("raw", ["NEW", "new", "New", " new "])
    def test_status_casing(self, raw):
        assert parse_choice(raw, LEAD_STATUSES, "lead_status") == "New"

    def test_unknown_status(self):
        with pytest.raises(InvalidValue, match="unknown lead_status"):
            parse_choice("Maybe", LEAD_STATUSES, "lead_status")


class TestNumbersAndNames:
    @pytest.mark.parametrize("raw, expected", [("$24,000", Decimal(24000)), ("24000", Decimal(24000)),
                                               (" $1,234.50 ", Decimal("1234.50"))])
    def test_amounts(self, raw, expected):
        assert parse_amount(raw) == expected

    @pytest.mark.parametrize("raw", ["", "abc", "-500", "0", "$", "NaN", "Infinity"])
    def test_bad_amounts(self, raw):
        with pytest.raises(InvalidValue):
            parse_amount(raw)

    def test_company_size(self):
        assert parse_company_size("1,200") == 1200
        for raw in ("", "ten", "-5", "0", "12.5"):
            with pytest.raises(InvalidValue):
                parse_company_size(raw)

    @pytest.mark.parametrize("raw, expected", [("JOHN", "John"), ("smith", "Smith"), ("McDonald", "McDonald"),
                                               ("  Mary   Ann ", "Mary Ann"), ("MÜLLER", "Müller"), ("", "")])
    def test_name_casing(self, raw, expected):
        assert clean_name(raw) == expected
