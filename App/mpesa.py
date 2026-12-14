"""Small client for Safaricom Daraja (M-Pesa Express / STK Push).

Settings come from settings.MPESA, which reads them from your .env file:
    ENV                 'sandbox' or 'production'
    CONSUMER_KEY, CONSUMER_SECRET, SHORTCODE, PASSKEY, CALLBACK_URL, CALLBACK_SECRET
    TRANSACTION_TYPE    optional. 'CustomerPayBillOnline' (default, Paybill) or 'CustomerBuyGoodsOnline' (Till)
    PARTYB              optional. The Till number when using Buy Goods. Defaults to SHORTCODE.

Every MpesaError message is safe to show to a customer. Technical details go to the log instead.
"""
import base64
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import requests
from django.conf import settings
from django.core.cache import cache

from .utils import normalize_kenyan_phone

logger = logging.getLogger(__name__)

TOKEN_CACHE_SECONDS = 55 * 60       # used if Daraja does not say how long the token lasts
TIMEOUT = 20                        # seconds to wait for Safaricom
EAT = timezone(timedelta(hours=3))  # Daraja timestamps use East Africa Time

UNAVAILABLE = "Payments are temporarily unavailable. Please try again later."

INVALID_TOKEN_CODE = '404.001.03'   # Daraja can report a dead token this way instead of HTTP 401
STILL_PROCESSING_CODE = '4999'      # the PIN prompt is still open: not a final result


class MpesaError(Exception):
    """Raised when Daraja can't be reached or rejects a request. The message can be shown to customers."""


def _is_production():
    return str(settings.MPESA.get('ENV', '')).strip().lower() == 'production'


def _base_url():
    return 'https://api.safaricom.co.ke' if _is_production() else 'https://sandbox.safaricom.co.ke'


def _token_key():
    # Sandbox and production tokens must never be mixed up
    return f"mpesa_access_token_{'live' if _is_production() else 'sandbox'}"


def _config():
    cfg = settings.MPESA
    missing = [k for k in ('CONSUMER_KEY', 'CONSUMER_SECRET', 'SHORTCODE', 'PASSKEY') if not cfg.get(k)]
    if missing:
        # Details for you in the log, a neutral message for the customer
        logger.error("M-Pesa settings missing in .env: %s", ", ".join(missing))
        raise MpesaError(UNAVAILABLE)
    return cfg


def get_access_token():
    """Return a Daraja access token, reusing a cached one while it is still valid."""
    token = cache.get(_token_key())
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
    except requests.RequestException as exc:
        logger.error("Could not reach Daraja for a token: %s", exc)
        raise MpesaError("Could not reach M-Pesa. Please try again.") from exc

    if response.status_code != 200:
        logger.error("Daraja token request failed (HTTP %s): %s", response.status_code, response.text[:300])
        if response.status_code in (400, 401):
            logger.error("Check MPESA consumer key/secret, and that ENV (%s) matches the app they belong to.",
                         'production' if _is_production() else 'sandbox')
        raise MpesaError(UNAVAILABLE)

    try:
        body = response.json()
        token = body['access_token']
        lifetime = int(body.get('expires_in', TOKEN_CACHE_SECONDS + 60)) - 60
    except (ValueError, KeyError, TypeError):
        logger.error("Daraja token reply was not usable (HTTP %s).", response.status_code)
        raise MpesaError(UNAVAILABLE)

    cache.set(_token_key(), token, max(60, lifetime))
    return token


def _json_object(response):
    """The reply as a dict, or {} for an empty body, an HTML error page or other JSON."""
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _post(path, payload):
    """POST to Daraja with a Bearer token, retrying once if the cached token had expired.
    Returns (response, data) where data is the parsed JSON object, or {}."""
    for attempt in (1, 2):
        token = get_access_token()
        try:
            response = requests.post(
                f"{_base_url()}{path}",
                json=payload,
                headers={'Authorization': f"Bearer {token}"},
                timeout=TIMEOUT,
            )
        except requests.ReadTimeout as exc:
            # The request was sent, so Daraja may have acted on it. Do not invite a blind retry.
            logger.error("Daraja did not reply in time (%s): %s", path, exc)
            raise MpesaError("M-Pesa is taking too long to reply. Check your phone and your "
                             "M-Pesa messages before trying again.") from exc
        except requests.RequestException as exc:
            logger.error("Could not reach Daraja (%s): %s", path, exc)
            raise MpesaError("Could not reach M-Pesa. Please try again.") from exc

        data = _json_object(response)
        token_rejected = (response.status_code == 401
                          or data.get('errorCode') == INVALID_TOKEN_CODE)
        if token_rejected and attempt == 1:
            cache.delete(_token_key())
            continue
        return response, data


def _timestamp_and_password(cfg):
    timestamp = datetime.now(EAT).strftime('%Y%m%d%H%M%S')
    password = base64.b64encode(
        f"{cfg['SHORTCODE']}{cfg['PASSKEY']}{timestamp}".encode()
    ).decode()
    return timestamp, password


def _whole_shillings(amount):
    try:
        value = int(Decimal(str(amount)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError, OverflowError) as exc:
        logger.error("Invalid M-Pesa amount: %r", amount)
        raise MpesaError("The payment amount is not valid.") from exc
    if value < 1:
        raise MpesaError("The amount must be at least KES 1.")
    return value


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
        logger.error("MPESA CALLBACK_URL is not set in .env.")
        raise MpesaError(UNAVAILABLE)

    msisdn = normalize_kenyan_phone(phone)
    if not msisdn:
        raise MpesaError("That is not a valid Kenyan mobile number.")

    amount = _whole_shillings(amount)
    timestamp, password = _timestamp_and_password(cfg)

    payload = {
        'BusinessShortCode': cfg['SHORTCODE'],
        'Password': password,
        'Timestamp': timestamp,
        # Paybill by default. For a Till number use CustomerBuyGoodsOnline and set PARTYB to the Till
        'TransactionType': cfg.get('TRANSACTION_TYPE') or 'CustomerPayBillOnline',
        'Amount': amount,
        'PartyA': msisdn,
        'PartyB': cfg.get('PARTYB') or cfg['SHORTCODE'],
        'PhoneNumber': msisdn,
        'CallBackURL': callback_url,
        'AccountReference': str(account_reference)[:12],
        'TransactionDesc': str(description)[:13],
    }

    response, data = _post('/mpesa/stkpush/v1/processrequest', payload)

    if response.status_code != 200 or str(data.get('ResponseCode')) != '0':
        # Never log the payload: the Password in it can be decoded to reveal your passkey
        logger.warning("STK push rejected (HTTP %s): %s | raw: %s",
                       response.status_code, data, response.text[:300])

        # Daraja sends "a transaction is already in process" with an HTTP 500, so look at
        # the message first, before treating every 5xx as "M-Pesa is down"
        detail = str(data.get('errorMessage') or data.get('ResponseDescription') or '').lower()
        if 'already in process' in detail or 'being processed' in detail:
            raise MpesaError("A payment prompt is already open on that phone. "
                             "Please answer it, or wait a minute and try again.")

        if response.status_code >= 500 or not data:
            raise MpesaError("M-Pesa is not responding right now. Please try again in a moment.")

        raise MpesaError("M-Pesa could not send the payment prompt. "
                         "Check the phone number and try again.")

    checkout_request_id = data.get('CheckoutRequestID')
    if not checkout_request_id:
        # Without this ID the payment cannot be matched to the order
        logger.error("STK push accepted without a CheckoutRequestID: %s", data)
        raise MpesaError("We could not confirm the payment request. "
                         "Check your M-Pesa messages before trying again.")

    return {
        'checkout_request_id': checkout_request_id,
        'merchant_request_id': data.get('MerchantRequestID', ''),
        'customer_message': data.get('CustomerMessage', ''),
    }


def stk_query(checkout_request_id):
    """Ask Daraja what happened to a prompt. A backup for when the callback never arrives.

    Returns {'result_code': int, 'result_desc': str}, or None while there is no final answer.
    None can last forever (bad ID, bad settings), so the caller needs its own deadline.
    The reply has no amount, so use it only to show cancelled or failed prompts.
    Confirm real payments from the callback, which carries the receipt and the amount.
    """
    cfg = _config()
    timestamp, password = _timestamp_and_password(cfg)
    payload = {
        'BusinessShortCode': cfg['SHORTCODE'],
        'Password': password,
        'Timestamp': timestamp,
        'CheckoutRequestID': checkout_request_id,
    }

    response, data = _post('/mpesa/stkpushquery/v1/query', payload)

    if 'ResultCode' not in data:            # still being processed, or an error
        logger.info("STK query has no result yet (HTTP %s): %s", response.status_code, data)
        return None
    if str(data['ResultCode']) == STILL_PROCESSING_CODE:
        return None
    try:
        return {'result_code': int(data['ResultCode']), 'result_desc': str(data.get('ResultDesc', ''))}
    except (TypeError, ValueError):
        logger.warning("STK query returned an unreadable ResultCode: %s", data)
        return None