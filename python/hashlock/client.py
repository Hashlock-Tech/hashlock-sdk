"""Thin, typed client for the Hashlock Markets developer API (/v1).

Custody-agnostic: the settlement endpoints return UNSIGNED transactions you sign with your own key/HSM
(see ``examples/``), then hand back to :meth:`HashlockClient.broadcast`. The server never holds your keys.
"""
from __future__ import annotations

from typing import Any, Iterator, Optional

import httpx

from .errors import HashlockError

DEFAULT_BASE = "https://api.hashlock.markets/v1"
_UNSET: Any = object()  # "not given", where None is a value of its own (set_profile: handle=None removes the username)


class HashlockClient:
    def __init__(self, api_key: str, base_url: str = DEFAULT_BASE, timeout: float = 30.0) -> None:
        if not api_key:
            raise ValueError("api_key is required")
        self._base = base_url.rstrip("/")
        self._http = httpx.Client(timeout=timeout, headers={"authorization": f"Bearer {api_key}"})

    # ── context manager ────────────────────────────────────────────────────────
    def __enter__(self) -> "HashlockClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    # ── core ───────────────────────────────────────────────────────────────────
    def me(self) -> dict[str, Any]:
        """Verify the key and see its scopes, the account name (``handle``, ``handlePublic``) and ``wallets``
        (per family: ``{"login": ..., "proven": [...]}``)."""
        return self._request("GET", "/me")

    def set_profile(self, *, handle: Any = _UNSET, handle_public: Optional[bool] = None, idempotency_key: Optional[str] = None) -> dict[str, Any]:
        """Set the account's username and/or whether the accounts it trades with see it (``taker`` or ``maker`` scope).

        Keyword-only, either or both: ``handle="my_desk"`` sets the username (3 to 24 characters: a-z, digits and
        ``_``, stored in lowercase), ``handle=None`` removes it; ``handle_public=True`` makes the account public,
        ``handle_public=False`` anonymous. An account is anonymous until it goes public. While it is public, every
        account it has a thread with, past deals included, sees the username and, beside it, the account's record
        over all its swaps. Removing the username also makes the account anonymous and frees the name. A taken
        username is refused with 409; a username can be set ten times an hour, attempts refused as taken included (429).
        Returns ``{"handle": ..., "handlePublic": ...}`` as they now stand.
        """
        body: dict[str, Any] = {}
        if handle is not _UNSET:
            body["handle"] = handle
        if handle_public is not None:
            body["handlePublic"] = handle_public
        return self._request("PATCH", "/me/profile", json=body, idempotency_key=idempotency_key)

    def assets(self) -> list[dict[str, Any]]:
        """The asset registry (chain, token|native, decimals, symbol). ``logoAt`` (null = no logo) and ``logoAnimated``
        describe a fetched logo, served on the web host: ``https://hashlock.markets/api/assets/{id}/logo?v=<logoAt as epoch ms>``."""
        return self._request("GET", "/assets")["assets"]

    # ── RFQs ─────────────────────────────────────────────────────────────────────
    def list_rfqs(self, **params: Any) -> dict[str, Any]:
        """One page of the order book: ``{"items": [...], "next_cursor": str | None}``.

        Query params: base_asset_id, quote_asset_id, direction, limit, cursor.
        """
        r = self._request("GET", "/rfqs", params=_camel(params))
        return {"items": r.get("rfqs", []), "next_cursor": r.get("nextCursor")}

    def rfqs(self, **params: Any) -> Iterator[dict[str, Any]]:
        """Iterate the whole order book, following the cursor automatically."""
        yield from self._paginate(self.list_rfqs, params)

    def list_rfqs_for_me(self, **params: Any) -> dict[str, Any]:
        """One page of the open private RFQs addressed to you, newest first: ``{"items": [...], "next_cursor": str | None}``.

        Direct offers to your account (``forYou``, with the sender in ``from``) and orders to a wallet on your account;
        they are never on :meth:`list_rfqs`. Turn a direct offer down with :meth:`decline_offer`. Query params: limit, cursor.
        """
        r = self._request("GET", "/rfqs/for-me", params=_camel(params))
        return {"items": r.get("rfqs", []), "next_cursor": r.get("nextCursor")}

    def get_rfq(self, rfq_id: str) -> dict[str, Any]:
        return self._request("GET", f"/rfqs/{rfq_id}")["rfq"]

    def decline_offer(self, rfq_id: str) -> dict[str, Any]:
        """Decline a direct offer to you (``forYou``), answered or not, for good: the RFQ becomes ``declined``, any
        negotiation on it closes, and its sender gets ``rfq.declined``. Declining it again returns the same RFQ.
        Requires the ``maker`` scope (403 without it). Refused (400) when the offer is not for you, has expired, or is
        no longer open (its sender cancelled it, or it became a deal). Returns the RFQ."""
        return self._request("POST", f"/rfqs/{rfq_id}/decline")["rfq"]

    def create_rfq(
        self,
        direction: str,
        base_asset_id: str,
        base_amount: str,
        quote_asset_id: str,
        ttl_seconds: int,
        ask_amount: Optional[str] = None,
        visibility: Optional[str] = None,
        target_address: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> dict[str, Any]:
        """Create an RFQ (requires the ``taker`` scope)."""
        body = {
            "direction": direction,
            "baseAssetId": base_asset_id,
            "baseAmount": base_amount,
            "quoteAssetId": quote_asset_id,
            "ttlSeconds": ttl_seconds,
            "askAmount": ask_amount,
            "visibility": visibility,
            "targetAddress": target_address,
        }
        return self._request("POST", "/rfqs", json={k: v for k, v in body.items() if v is not None}, idempotency_key=idempotency_key)["rfq"]

    def quote_rfq(self, rfq_id: str, quote_amount: str, idempotency_key: Optional[str] = None) -> dict[str, Any]:
        """Quote an RFQ (requires the ``maker`` scope) — opens a settlement thread. ``quote_amount`` keeps at most 8
        decimals of its asset (fewer if it has fewer). The quote is the maker's acceptance of that price; if the
        returned thread shows ``makerAccepted: False`` the maker is the initiator and accepts right away with
        :meth:`accept_terms` and its hashlock."""
        return self._request("POST", f"/rfqs/{rfq_id}/quotes", json={"quoteAmount": quote_amount}, idempotency_key=idempotency_key)

    # ── negotiation thread ───────────────────────────────────────────────────────
    def get_thread(self, thread_id: str) -> dict[str, Any]:
        """``{"thread", "rfq", "messages", "swap"}``; the thread carries ``counterpartyName`` (null unless they show it)
        and, like the swap, ``dealUrl`` — the deal's page on the web app, where a person accepts as the initiator, funds,
        claims and refunds."""
        return self._request("GET", f"/threads/{thread_id}")

    def propose_terms(self, thread_id: str, quote_amount: str, hashlock: Optional[str] = None) -> dict[str, Any]:
        """Counter with a new price (at most 8 decimals of its asset) — proposing it is agreeing to it, so it is
        refused when you cannot fund your own leg at that price (see :meth:`accept_terms`). The initiator agrees only
        with its ``hashlock`` (the same one it uses on every accept in this thread); the API ignores it from the other
        side."""
        body: dict[str, Any] = {"quoteAmount": quote_amount}
        if hashlock:
            body["hashlock"] = hashlock
        return self._request("POST", f"/threads/{thread_id}/propose", json=body)

    def accept_proposal(
        self, thread_id: str, quote_amount: str, accept: bool = False, hashlock: Optional[str] = None
    ) -> dict[str, Any]:
        """Accept the counterparty's pending price. ``quote_amount`` is the ``pendingAmount`` you read from
        :meth:`get_thread`; the server refuses if a newer counter has replaced it, or if you cannot fund your own leg
        at that price (see :meth:`accept_terms`). With ``accept=True`` it also
        accepts the deal at that price in the same server transaction, so only the counterparty's
        :meth:`accept_terms` is left; the initiator then passes ``hashlock`` here (refused without ``accept``)."""
        if hashlock and not accept:
            raise ValueError("hashlock is only taken with accept=True")
        body: dict[str, Any] = {"quoteAmount": quote_amount}
        if accept:
            body["accept"] = True
            if hashlock:
                body["hashlock"] = hashlock
        res = self._request("POST", f"/threads/{thread_id}/accept-proposal", json=body)
        # An API older than the one-step take ignores ``accept``: it took the price and nobody has accepted. Accept
        # it now — the same price, the same hashlock — so the result is the same either way.
        thread = res.get("thread") or {}
        if accept and not res.get("swap") and not thread.get("takerAccepted") and not thread.get("makerAccepted"):
            return self.accept_terms(thread_id, quote_amount, hashlock)
        return res

    def accept_terms(self, thread_id: str, quote_amount: str, hashlock: Optional[str] = None) -> dict[str, Any]:
        """Accept the current terms. When BOTH sides accept, the swap is created. ``quote_amount`` is the
        ``currentQuoteAmount`` you read from :meth:`get_thread` — refused if the price moved since. The
        initiator (funds the long leg) MUST also pass ``hashlock`` = sha256(secret) — see
        :func:`hashlock.secret.new_secret`. Refused ("Not enough X to fund this: … Top up first.") when your wallet
        cannot fund your own leg at that price: the amount, the protocol fee if you are the taker, and the chain's
        coin reserve when the leg is that coin."""
        body: dict[str, Any] = {"quoteAmount": quote_amount}
        if hashlock:
            body["hashlock"] = hashlock
        return self._request("POST", f"/threads/{thread_id}/accept", json=body)

    def reject_thread(self, thread_id: str) -> dict[str, Any]:
        """End a negotiation before agreement: the requester declines the maker's quote, or the maker withdraws its
        own. The thread, its messages and the quote are deleted, the RFQ reopens when no other negotiation on it
        remains, and the other side gets ``thread.closed``. On a direct offer (``forYou``), its recipient calling this
        declines the offer itself, for good: the RFQ becomes ``declined``, the thread is closed, not deleted, and
        nothing reopens — to change your price there, quote again instead. Refused (400) once agreed or closed, or
        when you are not a party. Returns ``{"rfqId": ...}``."""
        return self._request("POST", f"/threads/{thread_id}/reject")

    # ── swaps ─────────────────────────────────────────────────────────────────────
    def list_swaps(self, **params: Any) -> dict[str, Any]:
        r = self._request("GET", "/swaps", params=_camel(params))
        return {"items": r.get("swaps", []), "next_cursor": r.get("nextCursor")}

    def swaps(self, **params: Any) -> Iterator[dict[str, Any]]:
        yield from self._paginate(self.list_swaps, params)

    def get_swap(self, swap_id: str) -> dict[str, Any]:
        """The swap. Bitcoin legs carry ``aClaimTo``/``bClaimTo`` and ``aFundOutpoints``/``bFundOutpoints``
        (``[{"txid", "vout", "value"}]``, the outputs a claim or refund spends)."""
        return self._request("GET", f"/swaps/{swap_id}")["swap"]

    def set_swap_address(self, swap_id: str, chain: str, address: str, leg: Optional[str] = None) -> dict[str, Any]:
        """Set your receive (payout) / refund address for a leg. Bitcoin: the compressed pubkey (hex) — or, as
        the leg's receiver, a Bitcoin ADDRESS, which sets where your claim pays (``aClaimTo`` / ``bClaimTo``; the
        escrow stays on your key) and is accepted only while no leg is funded. Over an API key, an address that
        receives money must be a wallet this account signed in with, or one proven with the login wallet's
        authorisation or from a web wallet session — a key-only proof does not count. A payout change is refused
        (409) while the other side's funding of the leg that pays you is on its way.

        When both legs are on the same chain, pass ``leg`` ("a" or "b") — the maker funds leg a and
        receives on leg b, the taker the reverse; the API refuses the call without it then.
        """
        body: dict[str, Any] = {"chain": chain, "address": address}
        if leg is not None:
            body["leg"] = leg
        return self._request("POST", f"/swaps/{swap_id}/address", json=body)["swap"]

    # ── settlement builders (UNSIGNED — sign with your own key/HSM, then broadcast) ─
    # Each answer names its shape in ``sign``, and that is what to branch on:
    #   evm-tx       EVM      txs: [{to, data, value?}] — sign and send raw
    #   tron-txid    TRON     transactions: [{transaction, txID}] — sign each txID
    #   btc-payment  Bitcoin  payTo + amountSats, and feePayTo/feeAmountSats when the protocol fee is
    #                         on this leg: both must be paid or the leg does not count as funded
    #   btc-sighash  Bitcoin  psbtBase64 + sighashHexes — sign each, then broadcast
    #                         {"psbtBase64": ..., "signaturesHex": [...], "preimageHex": ...}; leaving
    #                         out the preimage takes the refund branch
    #   solana-tx    Solana   transactionBase64 — sign with the funder key (the recipient's on a
    #                         claim); the blockhash lasts about a minute
    def build_fund(self, swap_id: str, leg: str) -> dict[str, Any]:
        """A Solana funding the wallet cannot cover (amount, fee, rent) is refused (400) with the reason, before anyone signs."""
        return self._request("POST", f"/swaps/{swap_id}/legs/{leg}/fund")

    def build_claim(self, swap_id: str, leg: str, secret: str, to: Optional[str] = None) -> dict[str, Any]:
        """Sends the secret. On every chain but Bitcoin a claim closes at the leg's timelock, and the initiator's is
        refused (409) from 10 minutes before it — unless the secret is already out, when it is still built. Bitcoin: ``to`` is where the claim
        pays — default the leg's ``claimTo``, and any other address is refused (409) while one is set."""
        body: dict[str, Any] = {"secret": secret}
        if to:
            body["to"] = to
        return self._request("POST", f"/swaps/{swap_id}/legs/{leg}/claim", json=body)

    def build_refund(self, swap_id: str, leg: str, to: Optional[str] = None, escrow: Optional[str] = None) -> dict[str, Any]:
        """Only after the leg's timelock. Bitcoin: ``to`` is where the refund pays — default the refund key's P2WPKH;
        ``escrow`` refunds an escrow this leg moved off (after a pubkey correction) instead of its current one."""
        params = {"escrow": escrow} if escrow else None
        return self._request("POST", f"/swaps/{swap_id}/legs/{leg}/refund", params=params, json={"to": to} if to else None)

    def build_presign(self, swap_id: str, leg: str, kind: Optional[str] = None, to: Optional[str] = None) -> dict[str, Any]:
        """Bitcoin leg: its claim (``kind="claim"``, the default — the leg's receiver, once the escrow is recorded) or
        the initiator's refund (``kind="refund"``, its funder) to PRE-SIGN, at up to three fee levels.

        Answers ``{kind, toAddress, signerPubkeyHex, inputs, levels: [{feeSats, psbtBase64, sighashHexes}]}``. A
        sighash does not cover the witness, so a claim is signed without the secret: sign every ``sighashHexes``
        entry of each level with ``signerPubkeyHex``'s key and pass them to :meth:`store_presign`. The keeper
        broadcasts the level the fee market needs — a claim once the secret is revealed, a refund once the deal
        cannot complete and the median time past is beyond the timelock. ``to`` as in :meth:`build_claim` /
        :meth:`build_refund`.
        """
        return self._request("GET", f"/swaps/{swap_id}/legs/{leg}/presign", params=_camel({"kind": kind, "to": to}))

    def store_presign(self, swap_id: str, leg: str, kind: str, to_address: str, levels: list[dict[str, Any]]) -> dict[str, Any]:
        """Store the signed levels from :meth:`build_presign` — ``[{"feeSats", "psbtBase64", "signaturesHex": [...]}]``,
        one signature per input, in order. Each is verified against the escrow and the script's key; returns the swap."""
        body = {"kind": kind, "toAddress": to_address, "levels": levels}
        return self._request("POST", f"/swaps/{swap_id}/legs/{leg}/presign", json=body)["swap"]

    def broadcast(self, chain: str, signed: Any, idempotency_key: Optional[str] = None) -> dict[str, Any]:
        """Relay a transaction you signed yourself.

        ``chain``: 'evm' (a raw 0x transaction) | 'tron' (the signed transaction object) | 'solana'
        (the base64 transaction with your signature in it) | 'bitcoin' (a raw hex transaction, or
        ``{"psbtBase64": ..., "signaturesHex": [...], "preimageHex": ...}`` from a btc-sighash build —
        the witness is assembled server-side, and omitting the preimage takes the refund branch).
        """
        return self._request("POST", "/tx/broadcast", json={"chain": chain, "signed": signed}, idempotency_key=idempotency_key)

    # ── webhooks ─────────────────────────────────────────────────────────────────
    def list_webhooks(self) -> list[dict[str, Any]]:
        return self._request("GET", "/webhooks")["webhooks"]

    def create_webhook(self, url: str, events: Optional[list[str]] = None) -> dict[str, Any]:
        """Register a webhook. The returned ``secret`` is shown ONCE — store it to verify deliveries."""
        body: dict[str, Any] = {"url": url}
        if events:
            body["events"] = events
        return self._request("POST", "/webhooks", json=body)

    def delete_webhook(self, webhook_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/webhooks/{webhook_id}")

    def ping_webhook(self, webhook_id: str) -> dict[str, Any]:
        return self._request("POST", f"/webhooks/{webhook_id}/ping")

    # ── internals ────────────────────────────────────────────────────────────────
    def _paginate(self, page_fn: Any, params: dict[str, Any]) -> Iterator[dict[str, Any]]:
        cursor: Optional[str] = None
        while True:
            page = page_fn(**{**params, **({"cursor": cursor} if cursor else {})})
            yield from page["items"]
            cursor = page["next_cursor"]
            if not cursor:
                break

    def _request(self, method: str, path: str, *, params: Any = None, json: Any = None, idempotency_key: Optional[str] = None) -> Any:
        headers = {}
        if idempotency_key:
            headers["idempotency-key"] = idempotency_key
        resp = self._http.request(method, self._base + path, params=params, json=json, headers=headers or None)
        try:
            data = resp.json()
        except Exception:
            data = None
        if resp.status_code >= 400:
            msg = (data or {}).get("error") if isinstance(data, dict) else None
            retry_after = resp.headers.get("retry-after")
            raise HashlockError(resp.status_code, msg or f"HTTP {resp.status_code}", data, int(retry_after) if retry_after else None)
        return data


def _camel(params: dict[str, Any]) -> dict[str, Any]:
    """snake_case query params → the API's camelCase; drop Nones."""
    out: dict[str, Any] = {}
    for k, v in params.items():
        if v is None:
            continue
        parts = k.split("_")
        out[parts[0] + "".join(p.title() for p in parts[1:])] = v
    return out
