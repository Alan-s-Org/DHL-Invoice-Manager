"""
Validation module for DHL Invoice Manager.
Provides guardrails to ensure data integrity throughout the parsing pipeline.
"""
from datetime import datetime, timedelta
from typing import Optional, Tuple, List
from dataclasses import dataclass
import logging

logger = logging.getLogger("validators")

# ============== CONSTANTS ==============

# Exchange rate bounds (EUR/USD)
MIN_EXCHANGE_RATE = 0.80
MAX_EXCHANGE_RATE = 1.60
DEFAULT_EXCHANGE_RATE = 1.10

# Amount limits
MAX_FDDQ_AMOUNT = 50000  # FDDQ invoices rarely exceed 50k€
MAX_FRET_AMOUNT = 500000  # FRET invoices rarely exceed 500k€
MAX_AWB_SUBTOTAL = 100000  # Single AWB rarely exceeds 100k$

# Date bounds
MIN_DATE = datetime(2020, 1, 1)
MAX_DATE_OFFSET_DAYS = 365  # Max 1 year in future

# AWB validation
VALID_AWB_PREFIXES = ('2', '3', '4', '5', '6', '7', '8', '9')
AWB_LENGTH = 10

# Tolerance for total coherence
TOTAL_TOLERANCE_PERCENT = 0.01  # 1%
CONVERSION_TOLERANCE_EUR = 0.05  # 5 cents


# ============== DATA CLASSES ==============

@dataclass
class ValidationResult:
    """Result of a validation check."""
    is_valid: bool
    message: str
    field_name: Optional[str] = None
    actual_value: Optional[str] = None
    expected_value: Optional[str] = None


@dataclass
class ValidationReport:
    """Aggregated validation report for a parsed document."""
    document_type: str
    document_path: str
    results: List[ValidationResult]

    @property
    def is_valid(self) -> bool:
        return all(r.is_valid for r in self.results)

    @property
    def errors(self) -> List[ValidationResult]:
        return [r for r in self.results if not r.is_valid]

    @property
    def warnings(self) -> List[ValidationResult]:
        return [r for r in self.results if r.is_valid and "warning" in r.message.lower()]


# ============== VALIDATION FUNCTIONS ==============

def validate_exchange_rate(rate: Optional[float]) -> ValidationResult:
    """
    Validate that exchange rate is within reasonable bounds.

    Args:
        rate: EUR/USD exchange rate

    Returns:
        ValidationResult with status and message
    """
    if rate is None:
        return ValidationResult(
            is_valid=False,
            message="Exchange rate is None",
            field_name="exchange_rate",
            actual_value="None"
        )

    if not (MIN_EXCHANGE_RATE <= rate <= MAX_EXCHANGE_RATE):
        return ValidationResult(
            is_valid=False,
            message=f"Exchange rate {rate} outside valid range [{MIN_EXCHANGE_RATE}, {MAX_EXCHANGE_RATE}]",
            field_name="exchange_rate",
            actual_value=str(rate),
            expected_value=f"[{MIN_EXCHANGE_RATE}, {MAX_EXCHANGE_RATE}]"
        )

    return ValidationResult(
        is_valid=True,
        message="Exchange rate is valid",
        field_name="exchange_rate",
        actual_value=str(rate)
    )


def validate_amount(
    amount: Optional[float],
    amount_type: str = "generic"
) -> ValidationResult:
    """
    Validate that an amount is positive and within reasonable bounds.

    Args:
        amount: The amount to validate
        amount_type: One of 'fddq', 'fret', 'awb', 'generic'

    Returns:
        ValidationResult with status and message
    """
    if amount is None:
        return ValidationResult(
            is_valid=False,
            message=f"{amount_type} amount is None",
            field_name=f"{amount_type}_amount",
            actual_value="None"
        )

    if amount < 0:
        return ValidationResult(
            is_valid=False,
            message=f"{amount_type} amount is negative: {amount}",
            field_name=f"{amount_type}_amount",
            actual_value=str(amount),
            expected_value=">= 0"
        )

    max_values = {
        "fddq": MAX_FDDQ_AMOUNT,
        "fret": MAX_FRET_AMOUNT,
        "awb": MAX_AWB_SUBTOTAL,
        "generic": MAX_FRET_AMOUNT
    }
    max_val = max_values.get(amount_type, MAX_FRET_AMOUNT)

    if amount > max_val:
        return ValidationResult(
            is_valid=False,
            message=f"{amount_type} amount {amount} exceeds maximum {max_val}",
            field_name=f"{amount_type}_amount",
            actual_value=str(amount),
            expected_value=f"<= {max_val}"
        )

    return ValidationResult(
        is_valid=True,
        message=f"{amount_type} amount is valid",
        field_name=f"{amount_type}_amount",
        actual_value=str(amount)
    )


def validate_awb(awb: Optional[str]) -> ValidationResult:
    """
    Validate AWB number format.

    AWB must be exactly 10 digits and start with valid prefix.

    Args:
        awb: The AWB number to validate

    Returns:
        ValidationResult with status and message
    """
    if not awb:
        return ValidationResult(
            is_valid=False,
            message="AWB is empty or None",
            field_name="awb_number",
            actual_value=str(awb)
        )

    if not awb.isdigit():
        return ValidationResult(
            is_valid=False,
            message=f"AWB '{awb}' contains non-digit characters",
            field_name="awb_number",
            actual_value=awb,
            expected_value="10 digits only"
        )

    if len(awb) != AWB_LENGTH:
        return ValidationResult(
            is_valid=False,
            message=f"AWB '{awb}' has {len(awb)} digits instead of {AWB_LENGTH}",
            field_name="awb_number",
            actual_value=awb,
            expected_value=f"{AWB_LENGTH} digits"
        )

    if not awb.startswith(VALID_AWB_PREFIXES):
        return ValidationResult(
            is_valid=False,
            message=f"AWB '{awb}' starts with invalid prefix '{awb[0]}' (valid: {VALID_AWB_PREFIXES})",
            field_name="awb_number",
            actual_value=awb,
            expected_value=f"Starting with {VALID_AWB_PREFIXES}"
        )

    return ValidationResult(
        is_valid=True,
        message="AWB number is valid",
        field_name="awb_number",
        actual_value=awb
    )


def validate_date(
    date: Optional[datetime],
    date_name: str = "date"
) -> ValidationResult:
    """
    Validate that a date is within reasonable bounds.

    Args:
        date: The date to validate
        date_name: Name of the date field for error messages

    Returns:
        ValidationResult with status and message
    """
    if date is None:
        # Dates are often optional
        return ValidationResult(
            is_valid=True,
            message=f"{date_name} is None (optional field)",
            field_name=date_name
        )

    max_date = datetime.now() + timedelta(days=MAX_DATE_OFFSET_DAYS)

    if date < MIN_DATE:
        return ValidationResult(
            is_valid=False,
            message=f"{date_name} {date.strftime('%Y-%m-%d')} is before minimum {MIN_DATE.strftime('%Y-%m-%d')}",
            field_name=date_name,
            actual_value=date.strftime('%Y-%m-%d'),
            expected_value=f">= {MIN_DATE.strftime('%Y-%m-%d')}"
        )

    if date > max_date:
        return ValidationResult(
            is_valid=False,
            message=f"{date_name} {date.strftime('%Y-%m-%d')} is too far in the future",
            field_name=date_name,
            actual_value=date.strftime('%Y-%m-%d'),
            expected_value=f"<= {max_date.strftime('%Y-%m-%d')}"
        )

    return ValidationResult(
        is_valid=True,
        message=f"{date_name} is valid",
        field_name=date_name,
        actual_value=date.strftime('%Y-%m-%d')
    )


def validate_total_coherence(
    items_sum: float,
    declared_total: float,
    tolerance: float = TOTAL_TOLERANCE_PERCENT
) -> ValidationResult:
    """
    Validate that sum of items matches declared total within tolerance.

    Args:
        items_sum: Sum of individual items
        declared_total: Declared total to compare against
        tolerance: Acceptable difference as percentage (default 1%)

    Returns:
        ValidationResult with status and message
    """
    if declared_total == 0:
        if items_sum == 0:
            return ValidationResult(
                is_valid=True,
                message="Both sum and total are zero",
                field_name="total_coherence"
            )
        return ValidationResult(
            is_valid=False,
            message=f"Declared total is 0 but items sum to {items_sum}",
            field_name="total_coherence",
            actual_value=str(items_sum),
            expected_value="0"
        )

    diff_percent = abs(items_sum - declared_total) / declared_total

    if diff_percent > tolerance:
        return ValidationResult(
            is_valid=False,
            message=f"Sum {items_sum:.2f} differs from total {declared_total:.2f} by {diff_percent*100:.1f}% (max {tolerance*100}%)",
            field_name="total_coherence",
            actual_value=f"{items_sum:.2f}",
            expected_value=f"{declared_total:.2f}"
        )

    return ValidationResult(
        is_valid=True,
        message=f"Total coherence OK (diff: {diff_percent*100:.2f}%)",
        field_name="total_coherence",
        actual_value=f"sum={items_sum:.2f}, total={declared_total:.2f}"
    )


def validate_usd_eur_conversion(
    amount_usd: Optional[float],
    amount_eur: Optional[float],
    exchange_rate: Optional[float]
) -> ValidationResult:
    """
    Validate that EUR = USD / exchange_rate (within tolerance).

    Args:
        amount_usd: Amount in USD
        amount_eur: Amount in EUR
        exchange_rate: EUR/USD rate used

    Returns:
        ValidationResult with status and message
    """
    if not all([amount_usd, amount_eur, exchange_rate]):
        return ValidationResult(
            is_valid=True,
            message="Conversion validation skipped (missing values)",
            field_name="usd_eur_conversion"
        )

    expected_eur = round(amount_usd / exchange_rate, 2)
    diff = abs(expected_eur - amount_eur)

    if diff > CONVERSION_TOLERANCE_EUR:
        return ValidationResult(
            is_valid=False,
            message=f"EUR mismatch: {amount_usd}$ / {exchange_rate} = {expected_eur}€, got {amount_eur}€",
            field_name="usd_eur_conversion",
            actual_value=str(amount_eur),
            expected_value=str(expected_eur)
        )

    return ValidationResult(
        is_valid=True,
        message=f"USD/EUR conversion is correct",
        field_name="usd_eur_conversion",
        actual_value=f"{amount_usd}$ -> {amount_eur}€"
    )


# ============== DATE UTILITIES ==============

def smart_parse_date(
    date_str: str,
    reference_date: Optional[datetime] = None
) -> Optional[datetime]:
    """
    Parse DD/MM date string with intelligent year selection.

    If no reference date is provided, uses current year unless
    the month is significantly in the future (suggesting previous year).

    Args:
        date_str: Date in DD/MM format
        reference_date: Optional reference date for year context

    Returns:
        Parsed datetime or None if parsing fails
    """
    try:
        parts = date_str.strip().split("/")
        if len(parts) != 2:
            logger.warning(f"Invalid date format: {date_str}")
            return None

        day = int(parts[0])
        month = int(parts[1])

        if not (1 <= day <= 31 and 1 <= month <= 12):
            logger.warning(f"Invalid day/month values: {date_str}")
            return None

        # Determine year
        if reference_date:
            year = reference_date.year
        else:
            now = datetime.now()
            current_year = now.year
            current_month = now.month

            # If parsing in Jan/Feb and date is Nov/Dec, use previous year
            if current_month <= 2 and month >= 11:
                year = current_year - 1
            # If parsing in Nov/Dec and date is Jan/Feb, use next year
            elif current_month >= 11 and month <= 2:
                year = current_year + 1
            else:
                year = current_year

        return datetime(year, month, day)

    except (ValueError, AttributeError) as e:
        logger.warning(f"Failed to parse date '{date_str}': {e}")
        return None


# ============== DOCUMENT VALIDATORS ==============

def validate_fddq_data(data: dict, pdf_path: str = "") -> ValidationReport:
    """
    Validate all fields from a parsed FDDQ document.

    Args:
        data: Parsed FDDQ data dictionary
        pdf_path: Path to the source PDF

    Returns:
        ValidationReport with all validation results
    """
    results = []

    # AWB validation
    if data.get("awb_number"):
        results.append(validate_awb(data["awb_number"]))

    # Amount validation
    if data.get("total_amount") is not None:
        results.append(validate_amount(data["total_amount"], "fddq"))
    else:
        results.append(ValidationResult(
            is_valid=False,
            message="FDDQ total_amount is missing",
            field_name="total_amount"
        ))

    # Customs value (optional but validate if present)
    if data.get("customs_value") is not None:
        results.append(validate_amount(data["customs_value"], "generic"))

    # Date validation
    if data.get("invoice_date"):
        results.append(validate_date(data["invoice_date"], "invoice_date"))

    return ValidationReport(
        document_type="fddq",
        document_path=pdf_path,
        results=results
    )


def validate_ob_data(data: dict, pdf_path: str = "") -> ValidationReport:
    """
    Validate all fields from a parsed OB/IB document.

    Args:
        data: Parsed OB data dictionary
        pdf_path: Path to the source PDF

    Returns:
        ValidationReport with all validation results
    """
    results = []

    # Header validation
    if data.get("total_usd") is not None:
        results.append(validate_amount(data["total_usd"], "fret"))

    if data.get("invoice_date"):
        results.append(validate_date(data["invoice_date"], "invoice_date"))

    if data.get("due_date"):
        results.append(validate_date(data["due_date"], "due_date"))

    # AWB entries validation
    awb_entries = data.get("awb_entries", [])
    total_awb_sum = 0

    for i, entry in enumerate(awb_entries):
        # AWB number
        awb_result = validate_awb(entry.get("awb_number"))
        if not awb_result.is_valid:
            awb_result.message = f"Entry {i}: {awb_result.message}"
        results.append(awb_result)

        # Subtotal
        if entry.get("total_amount") is not None:
            amt_result = validate_amount(entry["total_amount"], "awb")
            if not amt_result.is_valid:
                amt_result.message = f"Entry {i} (AWB {entry.get('awb_number', '?')}): {amt_result.message}"
            results.append(amt_result)
            total_awb_sum += entry["total_amount"]

    # Total coherence check
    if data.get("total_usd") and awb_entries:
        results.append(validate_total_coherence(total_awb_sum, data["total_usd"]))

    return ValidationReport(
        document_type="ob",
        document_path=pdf_path,
        results=results
    )


def validate_antelope_data(data: dict, pdf_path: str = "") -> ValidationReport:
    """
    Validate all fields from a parsed Antelope invoice.

    Args:
        data: Parsed Antelope data dictionary
        pdf_path: Path to the source PDF

    Returns:
        ValidationReport with all validation results
    """
    results = []

    # Exchange rate validation
    if data.get("exchange_rate") is not None:
        results.append(validate_exchange_rate(data["exchange_rate"]))
    else:
        results.append(ValidationResult(
            is_valid=False,
            message="Exchange rate is missing from Antelope invoice",
            field_name="exchange_rate"
        ))

    # Total EUR validation
    if data.get("total_eur") is not None:
        results.append(validate_amount(data["total_eur"], "fret"))
    else:
        results.append(ValidationResult(
            is_valid=False,
            message="Total EUR is missing from Antelope invoice",
            field_name="total_eur"
        ))

    # Date validation
    if data.get("invoice_date"):
        results.append(validate_date(data["invoice_date"], "invoice_date"))

    if data.get("due_date"):
        results.append(validate_date(data["due_date"], "due_date"))

    return ValidationReport(
        document_type="antelope",
        document_path=pdf_path,
        results=results
    )


def log_validation_report(report: ValidationReport) -> None:
    """
    Log validation report to the appropriate log level.

    Args:
        report: ValidationReport to log
    """
    if report.is_valid:
        logger.info(f"[VALID] {report.document_type}: {report.document_path}")
    else:
        logger.warning(f"[INVALID] {report.document_type}: {report.document_path}")
        for error in report.errors:
            logger.warning(f"  - {error.field_name}: {error.message}")


def persist_validation_errors(
    db,
    report: ValidationReport,
    document_name: Optional[str] = None
) -> int:
    """
    Persist validation errors to the database for later review.

    Args:
        db: SQLAlchemy database session
        report: ValidationReport containing errors
        document_name: Optional friendly name for the document

    Returns:
        Number of errors persisted
    """
    if report.is_valid:
        return 0

    # Import here to avoid circular imports
    from .models import ParsingError

    count = 0
    for error in report.errors:
        parsing_error = ParsingError(
            document_type=report.document_type,
            document_path=report.document_path,
            document_name=document_name,
            error_type="validation",
            field_name=error.field_name,
            error_message=error.message,
            actual_value=error.actual_value,
            expected_value=error.expected_value,
        )
        db.add(parsing_error)
        count += 1

    db.commit()
    logger.info(f"[PERSIST] Saved {count} validation errors for {report.document_path}")
    return count


def log_parsing_error(
    db,
    document_type: str,
    document_path: str,
    error_type: str,
    error_message: str,
    document_name: Optional[str] = None,
    field_name: Optional[str] = None,
    actual_value: Optional[str] = None,
    expected_value: Optional[str] = None,
) -> None:
    """
    Log a single parsing error to both log and database.

    Args:
        db: SQLAlchemy database session
        document_type: Type of document ('fddq', 'ob', 'antelope')
        document_path: Path to the PDF file
        error_type: Type of error ('parsing', 'validation', 'conversion')
        error_message: Detailed error message
        document_name: Optional friendly name
        field_name: Optional field that caused the error
        actual_value: What was found
        expected_value: What was expected
    """
    from .models import ParsingError

    # Log to console/file
    logger.error(f"[{error_type.upper()}] {document_type}: {error_message}")
    if document_path:
        logger.error(f"  File: {document_path}")
    if field_name:
        logger.error(f"  Field: {field_name}")
    if actual_value:
        logger.error(f"  Got: {actual_value}")
    if expected_value:
        logger.error(f"  Expected: {expected_value}")

    # Persist to database
    try:
        parsing_error = ParsingError(
            document_type=document_type,
            document_path=document_path,
            document_name=document_name,
            error_type=error_type,
            field_name=field_name,
            error_message=error_message,
            actual_value=actual_value,
            expected_value=expected_value,
        )
        db.add(parsing_error)
        db.commit()
    except Exception as e:
        logger.error(f"Failed to persist parsing error: {e}")
