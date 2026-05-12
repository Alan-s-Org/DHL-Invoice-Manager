"""DHL and Ship24 Tracking API clients for shipment tracking."""
import os
import json
import logging
import asyncio
from datetime import datetime, date, timezone
from typing import Optional, Dict, List, Any
from decimal import Decimal

import httpx
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("dhl-tracking")

# DHL API Configuration
DHL_API_BASE_URL = "https://api-eu.dhl.com/track/shipments"
DHL_API_KEY = os.getenv("DHL_API_KEY", "")
DHL_API_SECRET = os.getenv("DHL_API_SECRET", "")

# Ship24 API Configuration (free alternative)
SHIP24_API_BASE_URL = "https://api.ship24.com/public/v1"
SHIP24_API_KEY = os.getenv("SHIP24_API_KEY", "")

# Force tracking provider: "dhl", "ship24", or "" (auto-detect)
TRACKING_PROVIDER = os.getenv("TRACKING_PROVIDER", "").lower()

# Rate limiting: max 1 call per 5 seconds, 250 calls per day (default estimate)
MIN_REQUEST_INTERVAL = 5  # seconds
MAX_DAILY_REQUESTS = 250  # Fallback if API doesn't report real limits

# Watch rules — notify on specific events at specific locations.
# Each rule: (location_pattern, event_type)
#   location_pattern: matched case-insensitively against event location + description
#   event_type: "arrival", "departure", or "any"
# A special "*" location_pattern matches any location (used for delays).
LOCATION_WATCH_RULES = [
    ("CINCINNATI HUB", "arrival"),
    ("SAN JUAN", "arrival"),
    ("SAN JUAN", "departure"),
]

# Keywords in event descriptions that indicate arrival vs departure
_ARRIVAL_KEYWORDS = ["arrived", "arrival", "processed at", "customs", "clearance"]
_DEPARTURE_KEYWORDS = ["departed", "departure", "depart", "left"]

# Keywords that indicate a delay (matched against any event, regardless of location)
_DELAY_KEYWORDS = [
    "delay", "delayed", "held", "on hold", "pending clearance",
    "shipment on hold", "further detail", "missed sort",
]

# Status mapping from DHL to our internal statuses
# DHL Unified Tracking API official statusCode values: pre-transit, transit, delivered, failure, unknown
# See: https://support-developer.dhl.com/support/solutions/articles/47001197243
#
# IMPORTANT: As of Jan 30, 2025, DHL changed the API response:
# - statusCode: High-level status (the 5 official values above)
# - status: Now contains ecommerce codes (e.g. "600"), NOT text
# - description: Human-readable status text
#
# We map statusCode values first (exact match), then fall back to description text matching.
DHL_STATUS_MAP = {
    # === OFFICIAL DHL statusCode VALUES (exact match, lowercase) ===
    "pre-transit": "pending",
    "transit": "in_transit",
    "delivered": "delivered",
    "failure": "exception",
    "unknown": "pending",

    # === DESCRIPTION TEXT FALLBACKS (for partial matching) ===
    # Pre-transit descriptions
    "electronic shipment information received": "pending",
    "shipment information received": "pending",
    "information received": "pending",
    "label created": "pending",

    # In transit descriptions
    "in transit": "in_transit",
    "departed facility": "in_transit",
    "arrived at facility": "in_transit",
    "processed": "in_transit",
    "clearance event": "in_transit",
    "customs clearance": "in_transit",
    "customs": "in_transit",
    "arrived at delivery facility": "in_transit",
    "in transit to destination": "in_transit",
    "shipment picked up": "in_transit",

    # Out for delivery (planned DHL status - not yet officially released)
    "out for delivery": "out_for_delivery",
    "with delivery courier": "out_for_delivery",

    # Delivered descriptions
    "shipment delivered": "delivered",
    "successfully delivered": "delivered",
    "signed for by": "delivered",

    # Failure/Exception descriptions
    # Failure = shipment could not be delivered (no name on doorbell, moved, wrong address, customs, expired, returned)
    "exception": "exception",
    "delivery exception": "exception",
    "returned": "exception",
    "undeliverable": "exception",
    "delivery attempt failed": "exception",
    "failed delivery attempt": "exception",
}


# ============== API CALL TRACKING ==============

def get_api_call_count(db) -> int:
    """Get today's API call count from database (UTC date, matching DHL's 24:00 GMT reset)."""
    from .models import AppSetting
    today_key = f"api_calls_{datetime.now(timezone.utc).date().isoformat()}"
    setting = db.query(AppSetting).filter(AppSetting.key == today_key).first()
    return int(setting.value) if setting else 0


def increment_api_call_count(db) -> int:
    """Increment today's API call count and return new value (UTC date)."""
    from .models import AppSetting
    today_key = f"api_calls_{datetime.now(timezone.utc).date().isoformat()}"
    setting = db.query(AppSetting).filter(AppSetting.key == today_key).first()

    if setting:
        new_count = int(setting.value) + 1
        setting.value = str(new_count)
    else:
        new_count = 1
        setting = AppSetting(key=today_key, value="1")
        db.add(setting)

    # Clean up old day keys (any api_calls_* that isn't today)
    db.query(AppSetting).filter(
        AppSetting.key.like("api_calls_%"),
        AppSetting.key != today_key,
    ).delete(synchronize_session=False)

    db.commit()
    return new_count


_headers_logged = False  # Log all headers once for debugging


def _extract_rate_limit_headers(response) -> Optional[Dict[str, Any]]:
    """Extract rate limit info from API response headers.

    Logs ALL response headers on the first call to help discover
    what the API actually sends (DHL doesn't document their headers).
    """
    global _headers_logged
    headers = response.headers

    # Log ALL headers once per process so we can see what DHL actually sends
    if not _headers_logged:
        _headers_logged = True
        all_headers = {k: v for k, v in headers.items()}
        logger.info(f"[RATE-LIMIT] All API response headers (first call): {all_headers}")

    info = {}

    # Prioritize daily limits over per-second limits
    header_map = {
        "remaining": [
            "x-ratelimit-remaining-day",
            "x-ratelimit-remaining", "ratelimit-remaining",
            "x-rate-limit-remaining",
        ],
        "limit": [
            "x-ratelimit-limit-day",
            "x-ratelimit-limit", "ratelimit-limit",
            "x-rate-limit-limit",
        ],
        "reset": [
            "x-ratelimit-reset", "ratelimit-reset",
            "x-rate-limit-reset",
        ],
    }

    for key, header_names in header_map.items():
        for header_name in header_names:
            value = headers.get(header_name)
            if value is not None:
                try:
                    info[key] = int(value)
                except ValueError:
                    info[key] = value
                break

    # Ignore per-second limits — they're useless for daily tracking
    per_second_headers = ["x-ratelimit-remaining-second", "x-ratelimit-limit-second"]
    for h in per_second_headers:
        val = headers.get(h)
        if val is not None:
            logger.debug(f"[RATE-LIMIT] Ignoring per-second header {h}: {val}")

    if info:
        logger.info(f"[RATE-LIMIT] Extracted rate limit: {info}")
        return info
    return None



def get_api_usage_stats(db) -> Dict[str, Any]:
    """Get API usage statistics including remaining calls and recommended interval.

    The DB counter (incremented before every API call) is the source of truth.
    DHL does not send rate limit headers, so this counter is all we have.
    """
    from .models import TrackedShipment

    today_calls = get_api_call_count(db)
    remaining = max(0, MAX_DAILY_REQUESTS - today_calls)

    # Count active shipments
    active_count = db.query(TrackedShipment).filter(
        TrackedShipment.is_active == True
    ).count()

    # Calculate optimal interval based on remaining calls and active shipments
    now = datetime.now()
    hours_remaining = max(1, 24 - now.hour - (now.minute / 60))

    if active_count > 0 and remaining > 0:
        cycles_possible = remaining / active_count
        optimal_interval = max(10, int((hours_remaining * 60) / cycles_possible))
        optimal_interval = min(optimal_interval, 120)
    else:
        optimal_interval = 60

    return {
        "today_calls": today_calls,
        "max_daily": MAX_DAILY_REQUESTS,
        "remaining": remaining,
        "active_shipments": active_count,
        "optimal_interval_minutes": optimal_interval,
        "hours_remaining": round(hours_remaining, 1),
    }


class DHLTrackingError(Exception):
    """Exception raised for DHL API errors."""
    pass


class DHLRateLimitError(DHLTrackingError):
    """Exception raised when rate limit is exceeded."""
    pass


class DHLTrackingClient:
    """Client for DHL Shipment Tracking API."""

    def __init__(self, api_key: str = None, api_secret: str = None):
        self.api_key = api_key or DHL_API_KEY
        self.api_secret = api_secret or DHL_API_SECRET
        self.base_url = DHL_API_BASE_URL
        self._last_request_time = None

    async def _wait_for_rate_limit(self):
        """Wait if needed to respect per-second rate limits."""
        if self._last_request_time:
            elapsed = (datetime.now(timezone.utc) - self._last_request_time).total_seconds()
            if elapsed < MIN_REQUEST_INTERVAL:
                wait_time = MIN_REQUEST_INTERVAL - elapsed
                logger.debug(f"Rate limit: waiting {wait_time:.1f}s")
                await asyncio.sleep(wait_time)

    async def track_shipment(self, awb_number: str) -> Dict[str, Any]:
        """
        Track a shipment by AWB number.

        Args:
            awb_number: The AWB/tracking number (10 digits)

        Returns:
            Dictionary with tracking information
        """
        if not self.api_key:
            raise DHLTrackingError(
                "DHL_API_KEY not configured. Please add it to your .env file."
            )

        if not self.api_secret:
            raise DHLTrackingError(
                "DHL_API_SECRET not configured. Please add it to your .env file. "
                "Both DHL_API_KEY and DHL_API_SECRET are required for tracking."
            )

        # Validate AWB format (10 digits)
        clean_awb = awb_number.strip().replace(" ", "").replace("-", "")
        if not clean_awb.isdigit() or len(clean_awb) != 10:
            raise DHLTrackingError(
                f"Invalid AWB format: {awb_number}. Expected 10 digits."
            )

        await self._wait_for_rate_limit()

        headers = {
            "DHL-API-Key": self.api_key,
            "Accept": "application/json",
        }
        if self.api_secret:
            headers["DHL-API-Secret"] = self.api_secret

        params = {
            "trackingNumber": clean_awb,
            "service": "express",  # DHL Express
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                self._last_request_time = datetime.now(timezone.utc)

                response = await client.get(
                    self.base_url,
                    headers=headers,
                    params=params
                )

                # Extract rate limit headers from every response
                rate_limit = _extract_rate_limit_headers(response)

                if response.status_code == 429:
                    error = DHLRateLimitError("DHL API rate limit exceeded. Please wait.")
                    error.rate_limit = rate_limit
                    raise error

                if response.status_code == 401:
                    raise DHLTrackingError(
                        "DHL API authentication failed. Please verify your DHL_API_KEY "
                        "and DHL_API_SECRET are correct in your .env file."
                    )

                if response.status_code == 404:
                    result = {
                        "found": False,
                        "awb_number": clean_awb,
                        "error": "Shipment not found in DHL system"
                    }
                    if rate_limit:
                        result["rate_limit"] = rate_limit
                    return result

                if response.status_code != 200:
                    error_msg = f"DHL API error: {response.status_code}"
                    try:
                        error_data = response.json()
                        if "detail" in error_data:
                            error_msg = error_data["detail"]
                    except:
                        pass
                    raise DHLTrackingError(error_msg)

                data = response.json()
                result = self._parse_tracking_response(clean_awb, data)
                if rate_limit:
                    result["rate_limit"] = rate_limit
                return result

        except httpx.TimeoutException:
            raise DHLTrackingError("DHL API request timed out")
        except httpx.RequestError as e:
            raise DHLTrackingError(f"Network error: {str(e)}")

    def _parse_tracking_response(self, awb_number: str, data: Dict) -> Dict[str, Any]:
        """Parse the DHL API response into our internal format.

        NOTE: As of Jan 30, 2025, DHL changed the API response:
        - status.statusCode: High-level status (pre-transit, transit, delivered, failure, unknown)
        - status.status: Now contains ecommerce codes (e.g. "600"), NOT text
        - status.description: Human-readable status text (where old status.status moved)
        - status.remark: Secondary event description

        We must use statusCode for mapping, not status.status anymore.
        """
        result = {
            "found": True,
            "awb_number": awb_number,
            "shipments": [],
        }

        shipments = data.get("shipments", [])
        if not shipments:
            return {
                "found": False,
                "awb_number": awb_number,
                "error": "No shipment data returned"
            }

        # Process first shipment (should only be one for AWB)
        shipment = shipments[0]

        # Extract basic info
        result["tracking_id"] = shipment.get("id", awb_number)
        result["service"] = shipment.get("service", "")

        # Origin/Destination
        origin = shipment.get("origin", {})
        destination = shipment.get("destination", {})

        result["origin"] = {
            "code": origin.get("address", {}).get("countryCode", ""),
            "city": origin.get("address", {}).get("addressLocality", ""),
        }
        result["destination"] = {
            "code": destination.get("address", {}).get("countryCode", ""),
            "city": destination.get("address", {}).get("addressLocality", ""),
        }

        # Status - DHL API changed Jan 30, 2025:
        # - statusCode = high-level (pre-transit, transit, delivered, failure, unknown)
        # - status = now ecommerce codes (e.g. "600"), not text
        # - description = human-readable text
        status = shipment.get("status", {})
        status_code = status.get("statusCode", "").lower()  # Primary: transit, delivered, etc.
        status_description = status.get("description", "")  # Human-readable detail
        events = shipment.get("events", [])
        latest_event = events[0] if events else {}

        # Map using the official statusCode first (this is the most reliable)
        mapped_status = self._map_status(status_code)

        logger.info(f"DHL API - statusCode: '{status_code}', description: '{status_description}', "
                    f"mapped: '{mapped_status}'")

        # If still in_transit, check the latest event for delivered status
        # (DHL API sometimes has status lag between shipment level and events)
        if mapped_status == "in_transit" and latest_event:
            # Check event's statusCode first (most reliable)
            event_status_code = latest_event.get("statusCode", "").lower()
            if event_status_code:
                event_based_status = self._map_status(event_status_code)
                if event_based_status == "delivered":
                    mapped_status = "delivered"
                    logger.info(f"DHL status corrected to 'delivered' based on event statusCode: {event_status_code}")

            # Also check event's description for "delivered" keyword
            if mapped_status == "in_transit":
                event_description = latest_event.get("description", "").lower()
                if "delivered" in event_description or "livré" in event_description:
                    mapped_status = "delivered"
                    logger.info(f"DHL status corrected to 'delivered' based on event description: {event_description}")

        result["status"] = {
            "code": status_code,  # Use statusCode, not the ecommerce code
            "status": mapped_status,
            "description": status_description or status_code,  # Human-readable
            "timestamp": status.get("timestamp"),
            "location": status.get("location", {}).get("address", {}).get("addressLocality", ""),
        }

        # Estimated delivery
        estimated = shipment.get("estimatedTimeOfDelivery")
        if estimated:
            result["estimated_delivery"] = estimated

        # Details (pieces, weight)
        details = shipment.get("details", {})
        result["pieces"] = details.get("totalNumberOfPieces")
        result["weight_kg"] = details.get("weight", {}).get("value")

        # Events (already fetched above for status check)
        # Note: Event structure also changed - description is the main human-readable field
        result["events"] = []

        for event in events:
            event_status_code = event.get("statusCode", "")
            event_description = event.get("description", "")
            # For display, prefer description (human-readable) over statusCode
            display_status = event_description or event_status_code

            parsed_event = {
                "timestamp": event.get("timestamp"),
                "status_code": event_status_code,
                "status": display_status,  # Human-readable for UI
                "description": event_description,
                "location": event.get("location", {}).get("address", {}).get("addressLocality", ""),
                "location_code": event.get("location", {}).get("address", {}).get("countryCode", ""),
            }
            result["events"].append(parsed_event)

        return result

    def _map_status(self, status_text: str) -> str:
        """Map DHL status text to our internal status."""
        status_lower = status_text.lower()

        # Check for exact match
        if status_lower in DHL_STATUS_MAP:
            return DHL_STATUS_MAP[status_lower]

        # Check for partial match
        for key, value in DHL_STATUS_MAP.items():
            if key in status_lower:
                return value

        # Default
        return "in_transit"


# Ship24 status mapping - covers various statusMilestone and statusCode values
# Ship24 provides normalized status milestones across carriers
SHIP24_STATUS_MAP = {
    # Pending states
    "pending": "pending",
    "info_received": "pending",
    "information_received": "pending",
    "shipment_information_received": "pending",
    "unknown": "pending",  # Added for consistency with DHL mapping

    # In transit states
    "in_transit": "in_transit",
    "transit": "in_transit",
    "in transit": "in_transit",
    "customs": "in_transit",
    "customs_clearance": "in_transit",

    # Out for delivery states
    "out_for_delivery": "out_for_delivery",
    "out for delivery": "out_for_delivery",
    "delivery_out_for_delivery": "out_for_delivery",
    "available_for_pickup": "out_for_delivery",
    "ready_for_pickup": "out_for_delivery",

    # Delivered states - multiple variations from Ship24
    "delivered": "delivered",
    "delivery": "delivered",
    "delivery_delivered": "delivered",
    "shipment_delivered": "delivered",
    "picked_up": "delivered",

    # Exception/Failure states
    "failure": "exception",  # Added for consistency with DHL mapping
    "failed_attempt": "exception",
    "delivery_failed": "exception",
    "exception": "exception",
    "expired": "exception",
    "returned": "exception",
    "return_to_sender": "exception",
}


class Ship24TrackingClient:
    """Client for Ship24 Tracking API (free alternative)."""

    def __init__(self, api_key: str = None):
        self.api_key = api_key or SHIP24_API_KEY
        self.base_url = SHIP24_API_BASE_URL
        self._last_request_time = None

    async def create_tracker(self, awb_number: str) -> Optional[str]:
        """
        Create a tracker in Ship24 and return the tracker_id.
        If tracker already exists, return the existing tracker_id.

        Returns:
            tracker_id if successful, None otherwise
        """
        if not self.api_key:
            return None

        clean_awb = awb_number.strip().replace(" ", "").replace("-", "")

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "trackingNumber": clean_awb,
            "courierCode": ["dhl"],
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    f"{self.base_url}/trackers",
                    headers=headers,
                    json=payload
                )

                if response.status_code in (200, 201):
                    data = response.json()
                    tracker = data.get("data", {}).get("tracker", {})
                    return tracker.get("trackerId")

                return None

        except Exception as e:
            logger.warning(f"Failed to create Ship24 tracker: {e}")
            return None

    async def unsubscribe_tracker(self, tracker_id: str) -> bool:
        """
        Unsubscribe from a tracker (stop tracking updates).
        Ship24 doesn't support deletion, but we can unsubscribe.

        Returns:
            True if successful, False otherwise
        """
        if not self.api_key or not tracker_id:
            return False

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "isSubscribed": False
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.patch(
                    f"{self.base_url}/trackers/{tracker_id}",
                    headers=headers,
                    json=payload
                )

                return response.status_code == 200

        except Exception as e:
            logger.warning(f"Failed to unsubscribe Ship24 tracker: {e}")
            return False

    async def get_tracker_results(self, tracker_id: str) -> Dict[str, Any]:
        """
        Get tracking results for an existing tracker by its tracker_id.
        This returns cached data without calling couriers.
        """
        if not self.api_key or not tracker_id:
            return {"found": False, "error": "No tracker_id"}

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(
                    f"{self.base_url}/trackers/{tracker_id}/results",
                    headers=headers
                )

                if response.status_code == 200:
                    data = response.json()
                    trackings = data.get("data", {}).get("trackings", [])
                    if trackings:
                        return self._parse_tracking_result(trackings[0])

                return {"found": False, "error": "No tracking data"}

        except Exception as e:
            logger.warning(f"Failed to get Ship24 tracker results: {e}")
            return {"found": False, "error": str(e)}

    def _parse_tracking_result(self, tracking: Dict) -> Dict[str, Any]:
        """Parse a single tracking result from Ship24."""
        shipment = tracking.get("shipment", {})
        events = tracking.get("events", [])
        tracker = tracking.get("tracker", {})

        # Build result
        result = {
            "found": True,
            "awb_number": tracker.get("trackingNumber", ""),
            "tracker_id": tracker.get("trackerId"),
        }

        # Service type
        result["service"] = shipment.get("delivery", {}).get("service", "DHL Express")

        # Origin/Destination
        result["origin"] = {
            "code": shipment.get("originCountryCode", ""),
            "city": "",
        }
        result["destination"] = {
            "code": shipment.get("destinationCountryCode", ""),
            "city": "",
        }

        # Current status - check both shipment level and latest event
        status_milestone = shipment.get("statusMilestone", "")
        status_code = shipment.get("statusCode", "")
        latest_event = events[0] if events else {}

        # If shipment-level statusMilestone is missing, use the latest event's milestone
        if not status_milestone or status_milestone == "in_transit":
            event_milestone = latest_event.get("statusMilestone", "")
            event_status_code = latest_event.get("statusCode", "")
            if event_milestone:
                status_milestone = event_milestone
            elif event_status_code:
                status_milestone = event_status_code

        # Get latest event status text
        latest_status_text = latest_event.get("status", "")

        # Log for debugging
        logger.info(f"Ship24 (tracker result) - shipment.statusMilestone: {shipment.get('statusMilestone')}, "
                    f"latest_event.statusMilestone: {latest_event.get('statusMilestone')}, "
                    f"latest_event.status: {latest_status_text}")

        # Map status with fallback to event text
        mapped_status = self._map_status(status_milestone)
        if mapped_status == "in_transit" and latest_status_text:
            text_based_status = self._map_status(latest_status_text)
            if text_based_status == "delivered":
                mapped_status = "delivered"
                logger.info(f"Status corrected to 'delivered' based on event text: {latest_status_text}")

        result["status"] = {
            "code": status_code or status_milestone,
            "status": mapped_status,
            "description": latest_status_text or status_milestone,
            "timestamp": latest_event.get("occurrenceDatetime") or latest_event.get("datetime"),
            "location": latest_event.get("location", ""),
        }

        # Estimated delivery
        delivery_info = shipment.get("delivery", {})
        if delivery_info.get("estimatedDeliveryDate"):
            result["estimated_delivery"] = delivery_info["estimatedDeliveryDate"]

        # Events - use Ship24's event list directly
        result["events"] = []
        for event in events:
            parsed_event = {
                "timestamp": event.get("occurrenceDatetime") or event.get("datetime"),
                "status_code": event.get("statusCode", ""),
                "status": event.get("status", ""),
                "description": event.get("statusMilestone", event.get("status", "")),
                "location": event.get("location", ""),
                "location_code": event.get("courierCode", ""),
            }
            result["events"].append(parsed_event)

        return result

    async def track_shipment(self, awb_number: str) -> Dict[str, Any]:
        """
        Track a shipment by AWB number using Ship24 API.

        Args:
            awb_number: The AWB/tracking number (10 digits for DHL)

        Returns:
            Dictionary with tracking information
        """
        if not self.api_key:
            raise DHLTrackingError(
                "SHIP24_API_KEY not configured. Please add it to your .env file. "
                "Get your free API key at https://www.ship24.com/tracking-api"
            )

        # Clean AWB number
        clean_awb = awb_number.strip().replace(" ", "").replace("-", "")

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "trackingNumber": clean_awb,
            "courierCode": ["dhl"],  # Specify DHL as the courier
        }

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                self._last_request_time = datetime.now(timezone.utc)

                response = await client.post(
                    f"{self.base_url}/trackers/track",
                    headers=headers,
                    json=payload
                )

                # Extract rate limit headers from every response
                rate_limit = _extract_rate_limit_headers(response)

                if response.status_code == 429:
                    error = DHLRateLimitError("Ship24 API rate limit exceeded. Please wait.")
                    error.rate_limit = rate_limit
                    raise error

                if response.status_code == 401:
                    raise DHLTrackingError(
                        "Ship24 API authentication failed. Please verify your SHIP24_API_KEY."
                    )

                if response.status_code == 402:
                    raise DHLTrackingError(
                        "Ship24 API quota exceeded. Free plan allows 100 requests/month."
                    )

                if response.status_code not in (200, 201):
                    error_msg = f"Ship24 API error: {response.status_code}"
                    try:
                        error_data = response.json()
                        if "message" in error_data:
                            error_msg = error_data["message"]
                    except:
                        pass
                    raise DHLTrackingError(error_msg)

                data = response.json()
                result = self._parse_tracking_response(clean_awb, data)
                if rate_limit:
                    result["rate_limit"] = rate_limit
                return result

        except httpx.TimeoutException:
            raise DHLTrackingError("Ship24 API request timed out")
        except httpx.RequestError as e:
            raise DHLTrackingError(f"Network error: {str(e)}")

    def _parse_tracking_response(self, awb_number: str, data: Dict) -> Dict[str, Any]:
        """Parse the Ship24 API response into our internal format."""
        result = {
            "found": True,
            "awb_number": awb_number,
            "shipments": [],
        }

        # Ship24 response structure
        trackings = data.get("data", {}).get("trackings", [])
        if not trackings:
            return {
                "found": False,
                "awb_number": awb_number,
                "error": "No tracking data returned from Ship24"
            }

        tracking = trackings[0]
        shipment_data = tracking.get("shipment", {})
        events = tracking.get("events", [])

        # Extract basic info
        result["tracking_id"] = tracking.get("tracker", {}).get("trackerId", awb_number)
        result["service"] = shipment_data.get("delivery", {}).get("service", "DHL Express")

        # Origin/Destination
        origin_addr = shipment_data.get("origin", {})
        dest_addr = shipment_data.get("destination", {})

        result["origin"] = {
            "code": origin_addr.get("countryCode", ""),
            "city": origin_addr.get("city", ""),
        }
        result["destination"] = {
            "code": dest_addr.get("countryCode", ""),
            "city": dest_addr.get("city", ""),
        }

        # Current status from shipment data or latest event
        # Ship24 may have statusMilestone at shipment level or in the latest event
        status_info = shipment_data.get("statusMilestone", "")
        status_text = shipment_data.get("statusCode", "")

        latest_event = events[0] if events else {}
        # Use occurrenceDatetime (new) or datetime (deprecated) for backwards compatibility
        latest_timestamp = latest_event.get("occurrenceDatetime") or latest_event.get("datetime")

        # If shipment-level statusMilestone is missing or generic, use the latest event's milestone
        # This is important because Ship24 may have the most accurate status in the events
        if not status_info or status_info == "in_transit":
            event_milestone = latest_event.get("statusMilestone", "")
            event_status_code = latest_event.get("statusCode", "")
            if event_milestone:
                status_info = event_milestone
            elif event_status_code:
                # statusCode like "delivery_delivered" contains the status info
                status_info = event_status_code

        # Also check latest event's status text for delivery indicators
        latest_status_text = latest_event.get("status", "")

        # Log for debugging
        logger.info(f"Ship24 status parsing - shipment.statusMilestone: {shipment_data.get('statusMilestone')}, "
                    f"shipment.statusCode: {shipment_data.get('statusCode')}, "
                    f"latest_event.statusMilestone: {latest_event.get('statusMilestone')}, "
                    f"latest_event.statusCode: {latest_event.get('statusCode')}, "
                    f"latest_event.status: {latest_status_text}")

        # Determine final status - check multiple sources
        mapped_status = self._map_status(status_info)

        # If still in_transit, double-check the latest event status text
        # Sometimes the status text contains "delivered" even if statusMilestone doesn't
        if mapped_status == "in_transit" and latest_status_text:
            text_based_status = self._map_status(latest_status_text)
            if text_based_status == "delivered":
                mapped_status = "delivered"
                logger.info(f"Status corrected to 'delivered' based on event status text: {latest_status_text}")

        result["status"] = {
            "code": status_text or status_info,
            "status": mapped_status,
            "description": latest_status_text or status_text or status_info,
            "timestamp": latest_timestamp,
            "location": latest_event.get("location", ""),
        }

        # Estimated delivery
        delivery_info = shipment_data.get("delivery", {})
        if delivery_info.get("estimatedDeliveryDate"):
            result["estimated_delivery"] = delivery_info["estimatedDeliveryDate"]

        # Events - map Ship24 events to match their Shipment History display
        result["events"] = []
        for event in events:
            # Ship24 event structure (updated Dec 2022):
            # - occurrenceDatetime: ISO timestamp (new, replaces datetime)
            # - datetime: ISO timestamp (DEPRECATED, kept for backwards compatibility)
            # - status: Human-readable status text (main display text in Ship24)
            # - statusCode: Codified meaning of the event (e.g., "delivery_delivered")
            # - statusCategory: Codified category (e.g., "delivery")
            # - statusMilestone: Overall status at time of event (in_transit, delivered, etc.)
            # - location: Location string
            # - country: Country code (may not be present)
            status_text = event.get("status", "")
            # Use occurrenceDatetime (new) or datetime (deprecated) for backwards compatibility
            event_timestamp = event.get("occurrenceDatetime") or event.get("datetime")
            parsed_event = {
                "timestamp": event_timestamp,
                "status_code": event.get("statusCode", event.get("statusMilestone", "")),
                "status": status_text,
                "description": status_text,  # Use same text for consistency with Ship24
                "location": event.get("location", ""),
                "location_code": event.get("country", ""),
            }
            result["events"].append(parsed_event)

        return result

    def _map_status(self, status_text: str) -> str:
        """Map Ship24 status to our internal status."""
        status_lower = status_text.lower() if status_text else ""

        if status_lower in SHIP24_STATUS_MAP:
            return SHIP24_STATUS_MAP[status_lower]

        # Partial matches
        if "deliver" in status_lower:
            return "delivered"
        if "transit" in status_lower:
            return "in_transit"
        if "exception" in status_lower or "fail" in status_lower:
            return "exception"

        return "in_transit"


def get_tracking_client():
    """
    Get the appropriate tracking client based on configuration.

    Use TRACKING_PROVIDER env var to force a specific provider:
    - "ship24": Force Ship24 API
    - "dhl": Force DHL API
    - "" (empty): Auto-detect (DHL if configured, else Ship24)
    """
    # Check if provider is forced
    if TRACKING_PROVIDER == "ship24":
        if SHIP24_API_KEY:
            logger.info("Using Ship24 Tracking API (forced by TRACKING_PROVIDER)")
            return Ship24TrackingClient()
        else:
            raise DHLTrackingError(
                "TRACKING_PROVIDER is set to 'ship24' but SHIP24_API_KEY is not configured."
            )

    if TRACKING_PROVIDER == "dhl":
        logger.info("Using DHL Tracking API (forced by TRACKING_PROVIDER)")
        return DHLTrackingClient()

    # Auto-detect: prefer DHL if fully configured
    if DHL_API_KEY and DHL_API_SECRET:
        logger.info("Using DHL Tracking API")
        return DHLTrackingClient()

    # Check if Ship24 is configured
    if SHIP24_API_KEY:
        logger.info("Using Ship24 Tracking API (DHL not configured)")
        return Ship24TrackingClient()

    # Neither configured - return DHL client which will raise appropriate error
    return DHLTrackingClient()


class TrackingService:
    """High-level service for tracking operations."""

    def __init__(self):
        self.client = get_tracking_client()

    async def refresh_tracking(self, db, tracked_shipment, send_notification: bool = True) -> Dict[str, Any]:
        """
        Refresh tracking info for a tracked shipment.

        Args:
            db: Database session
            tracked_shipment: TrackedShipment model instance
            send_notification: Whether to send push notification on status change

        Returns:
            Updated tracking data
        """
        from .models import TrackingEvent, DeliveryDateLog
        from .push_notification import push_service

        # Check daily limit BEFORE making the API call (DB is source of truth)
        current_count = get_api_call_count(db)
        if current_count >= MAX_DAILY_REQUESTS:
            raise DHLRateLimitError(
                f"Daily request limit ({MAX_DAILY_REQUESTS}) reached ({current_count} calls today). "
                f"Try again tomorrow."
            )

        # Capture old status and estimated delivery for comparison
        old_status = tracked_shipment.tracking_status
        old_estimated_delivery = tracked_shipment.estimated_delivery

        try:
            # Increment counter BEFORE the call — DHL counts it regardless of outcome
            increment_api_call_count(db)

            result = await self.client.track_shipment(tracked_shipment.awb_number)

            if not result.get("found"):
                tracked_shipment.tracking_error = result.get("error", "Not found")
                tracked_shipment.last_tracking_check = datetime.now(timezone.utc)
                db.commit()
                return result

            # Update shipment info
            tracked_shipment.tracking_error = None
            tracked_shipment.last_tracking_check = datetime.now(timezone.utc)

            # Update status
            status = result.get("status", {})
            new_status = status.get("status", "pending")
            tracked_shipment.tracking_status = new_status
            tracked_shipment.tracking_status_detail = status.get("description", "")
            tracked_shipment.tracking_location = status.get("location", "")

            # Send push notification if status changed
            if send_notification and old_status != new_status and push_service.is_configured():
                try:
                    await push_service.notify_tracking_update(
                        db=db,
                        awb_number=tracked_shipment.awb_number,
                        old_status=old_status,
                        new_status=new_status,
                        location=tracked_shipment.tracking_location,
                        shipment_type=tracked_shipment.shipment_type
                    )
                except Exception as e:
                    logger.warning(f"Failed to send push notification: {e}")

            # Update origin/destination
            origin = result.get("origin", {})
            destination = result.get("destination", {})
            if origin.get("code"):
                tracked_shipment.origin = origin.get("code")
                tracked_shipment.origin_city = origin.get("city")
            if destination.get("code"):
                tracked_shipment.destination = destination.get("code")
                tracked_shipment.destination_city = destination.get("city")

            # Update delivery dates and log changes
            if result.get("estimated_delivery"):
                try:
                    est_date = datetime.fromisoformat(
                        result["estimated_delivery"].replace("Z", "+00:00")
                    ).date()
                    # Log the change if the date is different
                    if est_date != old_estimated_delivery:
                        log_entry = DeliveryDateLog(
                            tracked_shipment_id=tracked_shipment.id,
                            previous_date=old_estimated_delivery,
                            new_date=est_date,
                            source='ship24_api' if isinstance(self.client, Ship24TrackingClient) else 'dhl_api',
                        )
                        db.add(log_entry)
                        if old_estimated_delivery:
                            logger.info(
                                f"[TRACKING] AWB {tracked_shipment.awb_number}: "
                                f"estimated delivery changed {old_estimated_delivery} -> {est_date}"
                            )
                    tracked_shipment.estimated_delivery = est_date
                except Exception:
                    pass

            # Check if delivered
            if tracked_shipment.tracking_status == "delivered":
                timestamp = status.get("timestamp")
                if timestamp:
                    try:
                        tracked_shipment.actual_delivery = datetime.fromisoformat(
                            timestamp.replace("Z", "+00:00")
                        )
                    except:
                        tracked_shipment.actual_delivery = datetime.now(timezone.utc)

            # Update package info
            if result.get("pieces"):
                tracked_shipment.pieces = result["pieces"]
            if result.get("weight_kg"):
                tracked_shipment.weight_kg = Decimal(str(result["weight_kg"]))
            if result.get("service"):
                tracked_shipment.service_type = result["service"]

            # Replace all events with fresh data from API
            # This avoids duplicates and ensures we have the exact history

            # Capture existing event timestamps so we can detect genuinely new events
            old_event_timestamps = set(
                row[0] for row in db.query(TrackingEvent.event_timestamp).filter(
                    TrackingEvent.tracked_shipment_id == tracked_shipment.id
                ).all()
            )

            # Delete existing events (safer than iterating relationship)
            db.query(TrackingEvent).filter(
                TrackingEvent.tracked_shipment_id == tracked_shipment.id
            ).delete(synchronize_session='fetch')

            # Add fresh events from API and check for watched location/delay alerts
            watch_alerts = []

            for event_data in result.get("events", []):
                timestamp_str = event_data.get("timestamp")
                if not timestamp_str:
                    continue

                try:
                    event_timestamp = datetime.fromisoformat(
                        timestamp_str.replace("Z", "+00:00")
                    )
                except:
                    continue

                # Truncate fields to fit database column limits
                status_code = (event_data.get("status_code") or "")[:100]
                status_text = (event_data.get("status") or "")[:500]
                location_text = (event_data.get("location") or "")[:200]
                location_code_text = (event_data.get("location_code") or "")[:10]
                description_text = event_data.get("description", "")

                event = TrackingEvent(
                    tracked_shipment_id=tracked_shipment.id,
                    event_timestamp=event_timestamp,
                    status_code=status_code,
                    status=status_text,
                    description=description_text,
                    location=location_text,
                    location_code=location_code_text,
                    raw_data=json.dumps(event_data),
                )
                db.add(event)

                # Only check genuinely new events for alerts
                if not send_notification or event_timestamp in old_event_timestamps:
                    continue

                search_text = f"{location_text} {description_text}".upper()
                desc_lower = description_text.lower()

                # Determine if this event is an arrival or departure
                is_arrival = any(kw in desc_lower for kw in _ARRIVAL_KEYWORDS)
                is_departure = any(kw in desc_lower for kw in _DEPARTURE_KEYWORDS)

                # Check location watch rules
                for loc_pattern, rule_type in LOCATION_WATCH_RULES:
                    if loc_pattern.upper() not in search_text:
                        continue
                    if rule_type == "arrival" and is_arrival:
                        watch_alerts.append({"location": loc_pattern, "description": description_text or status_text, "type": "arrival"})
                    elif rule_type == "departure" and is_departure:
                        watch_alerts.append({"location": loc_pattern, "description": description_text or status_text, "type": "departure"})
                    elif rule_type == "any":
                        watch_alerts.append({"location": loc_pattern, "description": description_text or status_text, "type": "arrival" if is_arrival else "departure" if is_departure else "arrival"})

                # Check for delays (any location)
                if any(kw in desc_lower for kw in _DELAY_KEYWORDS):
                    watch_alerts.append({"location": location_text, "description": description_text or status_text, "type": "delay"})

            db.commit()
            db.refresh(tracked_shipment)

            # Send notifications for watched events
            if watch_alerts and push_service.is_configured():
                for alert in watch_alerts:
                    try:
                        await push_service.notify_location_event(
                            db=db,
                            awb_number=tracked_shipment.awb_number,
                            location=alert["location"],
                            description=alert["description"],
                            event_type=alert["type"],
                            shipment_type=tracked_shipment.shipment_type,
                        )
                    except Exception as e:
                        logger.warning(f"Failed to send watch notification: {e}")

            return result

        except DHLRateLimitError as e:
            tracked_shipment.tracking_error = str(e)
            tracked_shipment.last_tracking_check = datetime.now(timezone.utc)
            db.commit()
            raise

        except DHLTrackingError as e:
            tracked_shipment.tracking_error = str(e)
            tracked_shipment.last_tracking_check = datetime.now(timezone.utc)
            db.commit()
            return {
                "found": False,
                "awb_number": tracked_shipment.awb_number,
                "error": str(e)
            }

    async def match_invoices(self, db, tracked_shipment) -> Dict[str, Any]:
        """
        Try to match tracked shipment with existing invoices.

        Args:
            db: Database session
            tracked_shipment: TrackedShipment model instance

        Returns:
            Dictionary with match results
        """
        from .models import FddqInvoice, FretInvoice, AwbEntry, Shipment
        from .push_notification import push_service

        matches = {
            "fddq_matched": False,
            "fret_matched": False,
            "shipment_linked": False,
            "price_comparison": None,
        }

        awb = tracked_shipment.awb_number

        # Match FDDQ invoice
        if not tracked_shipment.fddq_invoice_id:
            fddq = db.query(FddqInvoice).filter(
                FddqInvoice.awb_number == awb
            ).first()

            if fddq:
                tracked_shipment.fddq_invoice_id = fddq.id
                tracked_shipment.fddq_matched_at = datetime.now(timezone.utc)
                matches["fddq_matched"] = True
                matches["fddq_invoice_number"] = fddq.invoice_number
                logger.info(f"Matched FDDQ {fddq.invoice_number} to tracked AWB {awb}")

        # Match FRET invoice (via AWB entries)
        fret_just_matched = False
        actual_amount_usd = None
        fret_invoice_number = None

        if not tracked_shipment.fret_invoice_id:
            awb_entry = db.query(AwbEntry).filter(
                AwbEntry.awb_number == awb
            ).first()

            if awb_entry and awb_entry.fret_document:
                fret = awb_entry.fret_document.fret_invoice
                if fret:
                    tracked_shipment.fret_invoice_id = fret.id
                    tracked_shipment.fret_matched_at = datetime.now(timezone.utc)
                    matches["fret_matched"] = True
                    matches["fret_invoice_number"] = fret.invoice_number
                    fret_just_matched = True
                    fret_invoice_number = fret.invoice_number
                    actual_amount_usd = float(awb_entry.total_amount) if awb_entry.total_amount else None
                    logger.info(f"Matched FRET {fret.invoice_number} to tracked AWB {awb}")

        # Link to unified Shipment record
        if not tracked_shipment.shipment_id:
            shipment = db.query(Shipment).filter(
                Shipment.awb_number == awb
            ).first()

            if shipment:
                tracked_shipment.shipment_id = shipment.id
                matches["shipment_linked"] = True
                matches["shipment_id"] = shipment.id
                logger.info(f"Linked Shipment {shipment.id} to tracked AWB {awb}")

        # Price comparison for outgoing shipments when FRET is matched
        if fret_just_matched and tracked_shipment.shipment_type == "outgoing":
            quote_amount = tracked_shipment.quote_amount_usd

            # Also check the linked Shipment for quote amount
            if not quote_amount and tracked_shipment.shipment_id:
                shipment = db.query(Shipment).filter(
                    Shipment.id == tracked_shipment.shipment_id
                ).first()
                if shipment and shipment.quote_amount_usd:
                    quote_amount = shipment.quote_amount_usd

            if quote_amount and actual_amount_usd:
                quote_float = float(quote_amount)
                difference = actual_amount_usd - quote_float
                diff_percent = (difference / quote_float * 100) if quote_float else 0

                matches["price_comparison"] = {
                    "quote_amount_usd": quote_float,
                    "actual_amount_usd": actual_amount_usd,
                    "difference_usd": round(difference, 2),
                    "difference_percent": round(diff_percent, 1),
                }

                # Notify if there's a significant difference (> 1% or > $5)
                if abs(difference) > 5 or abs(diff_percent) > 1:
                    logger.info(
                        f"[PRICE-CHECK] AWB {awb}: Quote {quote_float:.2f} USD vs Actual {actual_amount_usd:.2f} USD "
                        f"(diff: {difference:+.2f} USD, {diff_percent:+.1f}%)"
                    )

                    # Send push notification
                    try:
                        await push_service.notify_price_discrepancy(
                            db=db,
                            awb_number=awb,
                            quote_amount_usd=quote_float,
                            actual_amount_usd=actual_amount_usd,
                            invoice_number=fret_invoice_number,
                            shipment_type="outgoing"
                        )
                    except Exception as e:
                        logger.warning(f"[PRICE-CHECK] Failed to send notification: {e}")

                    matches["price_discrepancy_notified"] = True
                else:
                    logger.info(
                        f"[PRICE-CHECK] AWB {awb}: Price matches within tolerance "
                        f"(Quote: {quote_float:.2f}, Actual: {actual_amount_usd:.2f})"
                    )

        # Check if fully processed
        if tracked_shipment.tracking_status == "delivered":
            if tracked_shipment.shipment_type == "incoming":
                # For incoming: fully processed when FDDQ is matched (FRET may come later)
                if tracked_shipment.fddq_invoice_id:
                    tracked_shipment.is_active = False
            else:
                # For outgoing: fully processed when FRET is matched
                if tracked_shipment.fret_invoice_id:
                    tracked_shipment.is_active = False

        db.commit()
        return matches

    async def process_webhook(self, db, webhook_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Process a Ship24 webhook notification.

        Ship24 webhooks contain tracking updates pushed automatically when
        new events are detected, eliminating the need for polling.

        Args:
            db: Database session
            webhook_data: The webhook payload from Ship24

        Returns:
            Dictionary with processing results
        """
        from .models import TrackedShipment, TrackingEvent
        from .push_notification import push_service

        results = {
            "processed": 0,
            "not_found": 0,
            "errors": [],
            "updates": []
        }

        trackings = webhook_data.get("trackings", [])
        if not trackings:
            logger.warning("Webhook received with no trackings data")
            return results

        for tracking in trackings:
            try:
                # Extract tracker info
                tracker_info = tracking.get("tracker", {})
                tracker_id = tracker_info.get("trackerId")
                tracking_number = tracker_info.get("trackingNumber", "").strip()

                if not tracking_number and not tracker_id:
                    logger.warning("Webhook tracking entry missing both trackerId and trackingNumber")
                    continue

                # Find the tracked shipment - try by tracker_id first, then by AWB
                tracked = None
                if tracker_id:
                    tracked = db.query(TrackedShipment).filter(
                        TrackedShipment.ship24_tracker_id == tracker_id
                    ).first()

                if not tracked and tracking_number:
                    # Clean the tracking number
                    clean_awb = tracking_number.replace(" ", "").replace("-", "")
                    tracked = db.query(TrackedShipment).filter(
                        TrackedShipment.awb_number == clean_awb
                    ).first()

                if not tracked:
                    logger.info(f"Webhook for unknown shipment: tracker_id={tracker_id}, tracking_number={tracking_number}")
                    results["not_found"] += 1
                    continue

                # Store tracker_id if we didn't have it
                if tracker_id and not tracked.ship24_tracker_id:
                    tracked.ship24_tracker_id = tracker_id

                # Capture old status for comparison
                old_status = tracked.tracking_status

                # Process events from webhook
                events = tracking.get("events", [])
                shipment_info = tracking.get("shipment", {})

                # Get the latest event to update status
                new_status = old_status
                new_status_detail = tracked.tracking_status_detail
                new_location = tracked.tracking_location
                latest_event_time = None

                for event_data in events:
                    # Parse event timestamp
                    timestamp_str = event_data.get("occurrenceDatetime") or event_data.get("datetime")
                    if not timestamp_str:
                        continue

                    try:
                        event_timestamp = datetime.fromisoformat(timestamp_str.replace("Z", "+00:00"))
                    except:
                        continue

                    # Check if this is a new event (not already in DB)
                    existing = db.query(TrackingEvent).filter(
                        TrackingEvent.tracked_shipment_id == tracked.id,
                        TrackingEvent.event_timestamp == event_timestamp
                    ).first()

                    if not existing:
                        # Determine status from Ship24's normalized fields
                        status_milestone = event_data.get("statusMilestone", "").lower()
                        status_code = event_data.get("statusCode", "").lower()
                        status_category = event_data.get("statusCategory", "").lower()
                        raw_status = event_data.get("status", "")

                        # Map to our internal status using Ship24's statusMilestone first
                        mapped_status = SHIP24_STATUS_MAP.get(status_milestone)
                        if not mapped_status:
                            mapped_status = SHIP24_STATUS_MAP.get(status_code)
                        if not mapped_status:
                            mapped_status = SHIP24_STATUS_MAP.get(status_category)
                        if not mapped_status:
                            mapped_status = "in_transit"  # Default

                        # Extract location
                        location_info = event_data.get("location", {})
                        if isinstance(location_info, dict):
                            location_parts = [
                                location_info.get("city", ""),
                                location_info.get("country", "")
                            ]
                            event_location = ", ".join(p for p in location_parts if p)
                            location_code = location_info.get("countryCode", "")
                        else:
                            event_location = str(location_info) if location_info else ""
                            location_code = ""

                        # Create new event
                        new_event = TrackingEvent(
                            tracked_shipment_id=tracked.id,
                            event_timestamp=event_timestamp,
                            status_code=status_code[:100] if status_code else "",
                            status=raw_status[:500] if raw_status else "",
                            description=event_data.get("description", "")[:500],
                            location=event_location[:200],
                            location_code=location_code[:10],
                            raw_data=json.dumps(event_data),
                        )
                        db.add(new_event)

                        # Track latest event for status update
                        if latest_event_time is None or event_timestamp > latest_event_time:
                            latest_event_time = event_timestamp
                            new_status = mapped_status
                            new_status_detail = raw_status[:200] if raw_status else ""
                            new_location = event_location[:200]

                        logger.info(f"Added new event for AWB {tracked.awb_number}: {raw_status}")

                # Update shipment status if we processed new events
                if latest_event_time:
                    tracked.tracking_status = new_status
                    tracked.tracking_status_detail = new_status_detail
                    tracked.tracking_location = new_location
                    tracked.last_tracking_check = datetime.now(timezone.utc)
                    tracked.tracking_error = None

                    # Update delivery info
                    if new_status == "delivered" and not tracked.actual_delivery:
                        tracked.actual_delivery = latest_event_time

                    # Send push notification if status changed
                    if old_status != new_status and push_service.is_configured():
                        try:
                            await push_service.notify_tracking_update(
                                db=db,
                                awb_number=tracked.awb_number,
                                old_status=old_status,
                                new_status=new_status,
                                location=new_location,
                                shipment_type=tracked.shipment_type
                            )
                            logger.info(f"Sent push notification for AWB {tracked.awb_number}: {old_status} -> {new_status}")
                        except Exception as e:
                            logger.warning(f"Failed to send push notification: {e}")

                    results["updates"].append({
                        "awb_number": tracked.awb_number,
                        "old_status": old_status,
                        "new_status": new_status,
                        "location": new_location
                    })

                # Update origin/destination from shipment info
                origin_info = shipment_info.get("origin", {})
                dest_info = shipment_info.get("destination", {})

                if origin_info and isinstance(origin_info, dict):
                    if origin_info.get("countryCode") and not tracked.origin:
                        tracked.origin = origin_info.get("countryCode")
                    if origin_info.get("city") and not tracked.origin_city:
                        tracked.origin_city = origin_info.get("city")

                if dest_info and isinstance(dest_info, dict):
                    if dest_info.get("countryCode") and not tracked.destination:
                        tracked.destination = dest_info.get("countryCode")
                    if dest_info.get("city") and not tracked.destination_city:
                        tracked.destination_city = dest_info.get("city")

                db.commit()
                results["processed"] += 1

                # Try to match invoices
                try:
                    await self.match_invoices(db, tracked)
                except Exception as e:
                    logger.warning(f"Failed to match invoices for {tracked.awb_number}: {e}")

            except Exception as e:
                logger.error(f"Error processing webhook tracking entry: {e}")
                results["errors"].append(str(e))

        logger.info(f"Webhook processed: {results['processed']} updated, {results['not_found']} not found")
        return results


# Global service instance
tracking_service = TrackingService()
