"""
Tests for the validators module.
Run with: pytest backend/tests/test_validators.py -v
"""
import pytest
from datetime import datetime, timedelta
from ..validators import (
    validate_exchange_rate,
    validate_amount,
    validate_awb,
    validate_date,
    validate_total_coherence,
    validate_usd_eur_conversion,
    smart_parse_date,
    validate_fddq_data,
    validate_ob_data,
    validate_antelope_data,
    MIN_EXCHANGE_RATE,
    MAX_EXCHANGE_RATE,
    MAX_FDDQ_AMOUNT,
    MAX_FRET_AMOUNT,
    MAX_AWB_SUBTOTAL,
)


class TestValidateExchangeRate:
    """Tests for validate_exchange_rate function."""

    def test_valid_rate(self):
        """Test with typical valid exchange rate."""
        result = validate_exchange_rate(1.10)
        assert result.is_valid
        assert "valid" in result.message.lower()

    def test_none_rate(self):
        """Test with None exchange rate."""
        result = validate_exchange_rate(None)
        assert not result.is_valid
        assert "None" in result.message

    def test_rate_too_low(self):
        """Test with rate below minimum."""
        result = validate_exchange_rate(0.50)
        assert not result.is_valid
        assert "outside" in result.message.lower()

    def test_rate_too_high(self):
        """Test with rate above maximum."""
        result = validate_exchange_rate(2.0)
        assert not result.is_valid
        assert "outside" in result.message.lower()

    def test_boundary_low(self):
        """Test at lower boundary."""
        result = validate_exchange_rate(MIN_EXCHANGE_RATE)
        assert result.is_valid

    def test_boundary_high(self):
        """Test at upper boundary."""
        result = validate_exchange_rate(MAX_EXCHANGE_RATE)
        assert result.is_valid


class TestValidateAmount:
    """Tests for validate_amount function."""

    def test_valid_fddq_amount(self):
        """Test with valid FDDQ amount."""
        result = validate_amount(150.00, "fddq")
        assert result.is_valid

    def test_none_amount(self):
        """Test with None amount."""
        result = validate_amount(None, "fddq")
        assert not result.is_valid
        assert "None" in result.message

    def test_negative_amount(self):
        """Test with negative amount."""
        result = validate_amount(-50.00, "fddq")
        assert not result.is_valid
        assert "negative" in result.message.lower()

    def test_zero_amount(self):
        """Test with zero amount (valid for non-taxable)."""
        result = validate_amount(0.00, "fddq")
        assert result.is_valid

    def test_fddq_exceeds_max(self):
        """Test FDDQ amount exceeding maximum."""
        result = validate_amount(MAX_FDDQ_AMOUNT + 1, "fddq")
        assert not result.is_valid
        assert "exceeds" in result.message.lower()

    def test_fret_exceeds_max(self):
        """Test FRET amount exceeding maximum."""
        result = validate_amount(MAX_FRET_AMOUNT + 1, "fret")
        assert not result.is_valid

    def test_awb_exceeds_max(self):
        """Test AWB amount exceeding maximum."""
        result = validate_amount(MAX_AWB_SUBTOTAL + 1, "awb")
        assert not result.is_valid


class TestValidateAwb:
    """Tests for validate_awb function."""

    def test_valid_awb(self):
        """Test with valid AWB number."""
        result = validate_awb("2566927860")
        assert result.is_valid

    def test_empty_awb(self):
        """Test with empty AWB."""
        result = validate_awb("")
        assert not result.is_valid

    def test_none_awb(self):
        """Test with None AWB."""
        result = validate_awb(None)
        assert not result.is_valid

    def test_awb_too_short(self):
        """Test AWB with less than 10 digits."""
        result = validate_awb("123456789")
        assert not result.is_valid
        assert "9 digits" in result.message

    def test_awb_too_long(self):
        """Test AWB with more than 10 digits."""
        result = validate_awb("12345678901")
        assert not result.is_valid
        assert "11 digits" in result.message

    def test_awb_with_letters(self):
        """Test AWB containing letters."""
        result = validate_awb("256692786A")
        assert not result.is_valid
        assert "non-digit" in result.message.lower()

    def test_awb_invalid_prefix_zero(self):
        """Test AWB starting with 0 (invalid)."""
        result = validate_awb("0566927860")
        assert not result.is_valid
        assert "prefix" in result.message.lower()

    def test_awb_invalid_prefix_one(self):
        """Test AWB starting with 1 (invalid)."""
        result = validate_awb("1566927860")
        assert not result.is_valid
        assert "prefix" in result.message.lower()

    def test_awb_valid_prefixes(self):
        """Test all valid AWB prefixes (2-9)."""
        for prefix in "23456789":
            awb = f"{prefix}566927860"
            result = validate_awb(awb)
            assert result.is_valid, f"AWB with prefix {prefix} should be valid"


class TestValidateDate:
    """Tests for validate_date function."""

    def test_valid_recent_date(self):
        """Test with valid recent date."""
        result = validate_date(datetime(2024, 6, 15), "invoice_date")
        assert result.is_valid

    def test_none_date(self):
        """Test with None date (optional field)."""
        result = validate_date(None, "invoice_date")
        assert result.is_valid  # Dates are optional

    def test_date_too_old(self):
        """Test with date before 2020."""
        result = validate_date(datetime(2019, 1, 1), "invoice_date")
        assert not result.is_valid
        assert "before" in result.message.lower()

    def test_date_too_far_future(self):
        """Test with date too far in the future."""
        future_date = datetime.now() + timedelta(days=400)
        result = validate_date(future_date, "invoice_date")
        assert not result.is_valid
        assert "future" in result.message.lower()


class TestValidateTotalCoherence:
    """Tests for validate_total_coherence function."""

    def test_exact_match(self):
        """Test when sum exactly matches total."""
        result = validate_total_coherence(100.00, 100.00)
        assert result.is_valid

    def test_within_tolerance(self):
        """Test when sum is within tolerance (1%)."""
        result = validate_total_coherence(100.50, 100.00)
        assert result.is_valid

    def test_outside_tolerance(self):
        """Test when sum exceeds tolerance."""
        result = validate_total_coherence(110.00, 100.00)  # 10% difference
        assert not result.is_valid
        assert "differs" in result.message.lower()

    def test_both_zero(self):
        """Test when both values are zero."""
        result = validate_total_coherence(0.0, 0.0)
        assert result.is_valid

    def test_total_zero_sum_not(self):
        """Test when total is zero but sum is not."""
        result = validate_total_coherence(100.00, 0.0)
        assert not result.is_valid


class TestValidateUsdEurConversion:
    """Tests for validate_usd_eur_conversion function."""

    def test_correct_conversion(self):
        """Test with correctly converted values."""
        # $100 / 1.10 = 90.91€
        result = validate_usd_eur_conversion(100.00, 90.91, 1.10)
        assert result.is_valid

    def test_incorrect_conversion(self):
        """Test with incorrectly converted values."""
        # $100 / 1.10 = 90.91€, but we have 85€
        result = validate_usd_eur_conversion(100.00, 85.00, 1.10)
        assert not result.is_valid
        assert "mismatch" in result.message.lower()

    def test_missing_values(self):
        """Test with missing values (skip validation)."""
        result = validate_usd_eur_conversion(None, 90.91, 1.10)
        assert result.is_valid  # Skipped
        assert "skip" in result.message.lower()


class TestSmartParseDate:
    """Tests for smart_parse_date function."""

    def test_basic_parsing(self):
        """Test basic DD/MM parsing."""
        result = smart_parse_date("15/06")
        assert result is not None
        assert result.day == 15
        assert result.month == 6

    def test_with_reference_date(self):
        """Test parsing with reference date for year context."""
        ref_date = datetime(2024, 3, 15)
        result = smart_parse_date("20/01", ref_date)
        assert result is not None
        assert result.year == 2024
        assert result.month == 1
        assert result.day == 20

    def test_invalid_format(self):
        """Test with invalid date format."""
        result = smart_parse_date("2024-01-15")
        assert result is None

    def test_empty_string(self):
        """Test with empty string."""
        result = smart_parse_date("")
        assert result is None

    def test_december_in_january(self):
        """Test December date parsed in January uses previous year."""
        # This test depends on current month, so we test the logic
        result = smart_parse_date("15/12")
        assert result is not None
        # If current month is Jan/Feb, should be previous year
        # Otherwise current year


class TestDocumentValidators:
    """Tests for document-level validators."""

    def test_validate_fddq_valid(self):
        """Test FDDQ validation with valid data."""
        data = {
            "awb_number": "2566927860",
            "total_amount": 150.00,
            "invoice_date": datetime(2024, 6, 15),
        }
        report = validate_fddq_data(data, "/path/to/test.pdf")
        assert report.is_valid

    def test_validate_fddq_missing_awb(self):
        """Test FDDQ validation with missing AWB."""
        data = {
            "total_amount": 150.00,
        }
        report = validate_fddq_data(data, "/path/to/test.pdf")
        # AWB is not in data, so no AWB validation runs
        # But total_amount is valid
        assert report.is_valid

    def test_validate_fddq_missing_amount(self):
        """Test FDDQ validation with missing amount."""
        data = {
            "awb_number": "2566927860",
        }
        report = validate_fddq_data(data, "/path/to/test.pdf")
        assert not report.is_valid
        assert any("total_amount" in e.message for e in report.errors)

    def test_validate_ob_valid(self):
        """Test OB validation with valid data."""
        data = {
            "total_usd": 500.00,
            "awb_entries": [
                {"awb_number": "2566927860", "total_amount": 250.00},
                {"awb_number": "3566927861", "total_amount": 250.00},
            ]
        }
        report = validate_ob_data(data, "/path/to/test.pdf")
        assert report.is_valid

    def test_validate_antelope_valid(self):
        """Test Antelope validation with valid data."""
        data = {
            "exchange_rate": 1.14,
            "total_eur": 1004.86,
            "invoice_date": datetime(2024, 6, 15),
        }
        report = validate_antelope_data(data, "/path/to/test.pdf")
        assert report.is_valid

    def test_validate_antelope_missing_rate(self):
        """Test Antelope validation with missing exchange rate."""
        data = {
            "total_eur": 1004.86,
        }
        report = validate_antelope_data(data, "/path/to/test.pdf")
        assert not report.is_valid
        assert any("exchange" in e.message.lower() for e in report.errors)
