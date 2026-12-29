"""Payment gateway abstraction: Razorpay (via stdlib HTTPS + HMAC) and Sandbox fallback."""
import base64
import hashlib
import hmac
import json
import urllib.error
import urllib.request
import uuid
from decimal import Decimal

from django.conf import settings

from payments.models import PaymentGateway


class GatewayError(Exception):
    """Raised when a payment gateway API call or verification fails."""


class SandboxGateway:
    """Deterministic local/DEBUG payment gateway supporting full initiate/verify/webhook/refund."""

    name = PaymentGateway.SANDBOX

    def __init__(self):
        self.webhook_secret = getattr(settings, "RAZORPAY_WEBHOOK_SECRET", "sandbox-webhook-secret-dev")

    def create_order(self, *, amount: Decimal, currency: str, receipt: str, notes: dict | None = None) -> dict:
        gw_order_id = f"sbx_order_{uuid.uuid4().hex[:14]}"
        return {
            "id": gw_order_id,
            "amount": int((amount * 100).to_integral_value()),
            "currency": currency,
            "receipt": receipt,
            "status": "created",
            "sandbox": True,
        }

    def expected_signature(self, gateway_order_id: str, gateway_payment_id: str) -> str:
        msg = f"{gateway_order_id}|{gateway_payment_id}".encode("utf-8")
        return hmac.new(self.webhook_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()

    def verify_signature(self, *, gateway_order_id: str, gateway_payment_id: str, signature: str) -> bool:
        if not gateway_order_id or not gateway_payment_id or not signature:
            return False
        expected = self.expected_signature(gateway_order_id, gateway_payment_id)
        return hmac.compare_digest(expected, signature)

    def verify_webhook_signature(self, *, raw_body: bytes, signature: str) -> bool:
        if not signature:
            return False
        expected = hmac.new(self.webhook_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)

    def refund(self, *, gateway_payment_id: str, amount: Decimal) -> dict:
        return {
            "id": f"sbx_rfnd_{uuid.uuid4().hex[:12]}",
            "payment_id": gateway_payment_id,
            "amount": int((amount * 100).to_integral_value()),
            "status": "processed",
            "sandbox": True,
        }


class RazorpayGateway:
    """Real Razorpay REST integration using Python stdlib (no external SDK required)."""

    name = PaymentGateway.RAZORPAY
    API_BASE = "https://api.razorpay.com/v1"

    def __init__(self):
        self.key_id = getattr(settings, "RAZORPAY_KEY_ID", "")
        self.key_secret = getattr(settings, "RAZORPAY_KEY_SECRET", "")
        self.webhook_secret = getattr(settings, "RAZORPAY_WEBHOOK_SECRET", "")
        if not (self.key_id and self.key_secret):
            raise GatewayError("Razorpay keys (RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET) are not configured.")

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        url = f"{self.API_BASE}{path}"
        auth = base64.b64encode(f"{self.key_id}:{self.key_secret}".encode("utf-8")).decode("ascii")
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": f"Basic {auth}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="ignore")
            raise GatewayError(f"Razorpay API error {exc.code}: {body[:200]}") from exc
        except Exception as exc:
            raise GatewayError(f"Razorpay connection error: {exc}") from exc

    def create_order(self, *, amount: Decimal, currency: str, receipt: str, notes: dict | None = None) -> dict:
        return self._request(
            "POST",
            "/orders",
            {
                "amount": int((amount * 100).to_integral_value()),
                "currency": currency,
                "receipt": receipt[:40],
                "notes": notes or {},
            },
        )

    def verify_signature(self, *, gateway_order_id: str, gateway_payment_id: str, signature: str) -> bool:
        if not gateway_order_id or not gateway_payment_id or not signature:
            return False
        msg = f"{gateway_order_id}|{gateway_payment_id}".encode("utf-8")
        expected = hmac.new(self.key_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)

    def verify_webhook_signature(self, *, raw_body: bytes, signature: str) -> bool:
        if not signature or not self.webhook_secret:
            return False
        expected = hmac.new(self.webhook_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)

    def refund(self, *, gateway_payment_id: str, amount: Decimal) -> dict:
        return self._request(
            "POST",
            f"/payments/{gateway_payment_id}/refund",
            {"amount": int((amount * 100).to_integral_value())},
        )


def get_gateway(name: str | None = None):
    """Return configured gateway instance (falls back to Sandbox when keys absent)."""
    selected = (name or getattr(settings, "PAYMENT_GATEWAY", "sandbox")).lower()
    if selected == PaymentGateway.RAZORPAY and getattr(settings, "RAZORPAY_KEY_ID", "") and getattr(settings, "RAZORPAY_KEY_SECRET", ""):
        return RazorpayGateway()
    return SandboxGateway()
