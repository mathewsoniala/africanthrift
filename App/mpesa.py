"""Small client for Safaricom Daraja (M-Pesa Express / STK Push).

Settings come from settings.MPESA, which reads them from your .env file.
"""
import base64
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

import requests
from django.conf import settings
from django.core.cache import cache

from .utils import normalize_kenyan_phone

logger = logging.getLogger(__name__)

TOKEN_CACHE_KEY = 'mpesa_access_token'
TOKEN_CACHE_SECONDS = 55 * 60       # Daraja tokens last about an hour
TIMEOUT = 20                        # seconds to wait for Safaricom
EAT = timezone(timedelta(hours=3))  # Daraja timestamps use East Africa Time


class MpesaError(Exception):
    """Raised when Daraja can't be reached or rejects a request."""


def _config():
    cfg = settings.MPESA
    missing = [k for k in ('CONSUMER_KEY', 'CONSUMER_SECRET', 'SHORTCODE', 'PASSKEY') if not cfg.get(k)]
    if missing:
        raise MpesaError("M-Pesa settings missing in .env: " + ", ".join(missing))
    return cfg


def _base_url():
    if settings.MPESA.get('ENV') == 'production':
        return 'https://api.safaricom.co.ke'
    return 'https://sandbox.safaricom.co.ke'


def get_access_token():
    """Return a Daraja access token, reusing a cached one while it is still valid."""
    token = cache.get(TOKEN_CACHE_KEY)
    if token:
        return token

    cfg = _config()
    try:
        response = requests.get(
            f"{_base_url()}/oauth/v1/generate",
            params={'grant_type': 'client_credentials'},
            auth=(cfg['CONSUMER_KEY'], cfg['CONSUMER_SECRET']),
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        token = response.json()['access_token']
    except (requests.RequestException, ValueError, KeyError) as exc:
        raise MpesaError("Could not get an M-Pesa access token. Check your consumer key and secret.") from exc

    cache.set(TOKEN_CACHE_KEY, token, TOKEN_CACHE_SECONDS)
    return token


def stk_push(phone, amount, account_reference, description='Shoe order', callback_url=None):
    """Send an STK Push prompt to the customer's phone.

    phone              any Kenyan format, e.g. 0712345678 (normalised to 254712345678)
    amount             whole shillings, e.g. 2500 (decimals are rounded)
    account_reference  shown to the customer, 12 characters max (an order reference fits)
    Returns a dict with checkout_request_id, merchant_request_id and customer_message.
    """
    cfg = _config()

    callback_url = callback_url or cfg.get('CALLBACK_URL')
    if not callback_url:
        raise MpesaError("MPESA_CALLBACK_URL is not set in .env.")

    msisdn = normalize_kenyan_phone(phone)
    if not msisdn:
        raise MpesaError("That is not a valid Kenyan mobile number.")

    amount = int(Decimal(amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    if amount < 1:
        raise MpesaError("The amount must be at least KES 1.")

    timestamp = datetime.now(EAT).strftime('%Y%m%d%H%M%S')
    password = base64.b64encode(
        f"{cfg['SHORTCODE']}{cfg['PASSKEY']}{timestamp}".encode()
    ).decode()

    payload = {
        'BusinessShortCode': cfg['SHORTCODE'],
        'Password': password,
        'Timestamp': timestamp,
        'TransactionType': 'CustomerPayBillOnline',
        'Amount': amount,
        'PartyA': msisdn,
        'PartyB': cfg['SHORTCODE'],
        'PhoneNumber': msisdn,
        'CallBackURL': callback_url,
        'AccountReference': str(account_reference)[:12],
        'TransactionDesc': str(description)[:13],
    }

    response = None
    for attempt in (1, 2):
        try:
            response = requests.post(
                f"{_base_url()}/mpesa/stkpush/v1/processrequest",
                json=payload,
                headers={'Authorization': f"Bearer {get_access_token()}"},
                timeout=TIMEOUT,
            )
        except requests.RequestException as exc:
            raise MpesaError("Could not reach M-Pesa. Please try again.") from exc

        # A cached token can expire early; fetch a fresh one and retry once
        if response.status_code == 401 and attempt == 1:
            cache.delete(TOKEN_CACHE_KEY)
            continue
        break

    try:
        data = response.json()
    except ValueError:
        data = {}

    if response.status_code != 200 or str(data.get('ResponseCode')) != '0':
        logger.warning("STK push rejected (%s): %s", response.status_code, data)
        raise MpesaError(
            data.get('errorMessage') or data.get('ResponseDescription')
            or "M-Pesa did not accept the payment request."
        )

    return {
        'checkout_request_id': data.get('CheckoutRequestID', ''),
        'merchant_request_id': data.get('MerchantRequestID', ''),
        'customer_message': data.get('CustomerMessage', ''),
    }