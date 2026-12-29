"""Ed25519 signing for Agent-to-Agent (A2A) receipts.

Every agent (plus the human UAE PASS identity) owns a unique Ed25519 keypair.
Messages exchanged between identities are wrapped in a JSON-LD receipt that
carries an ISO-8601 timestamp, a SHA-256 hash of the payload and a base64
Ed25519 signature, so the frontend can show a green "Verified" badge.

Signing scheme
--------------
1. The payload is canonicalised (sorted keys, compact separators, UTF-8) and
   hashed with SHA-256 -> ``payloadHash``.
2. The receipt document *without* its ``proof`` block is canonicalised the same
   way and signed with the sender's private key -> ``proof.proofValue``.
3. Verification recomputes both and checks the signature against the *sender's
   registered public key*. The key is never taken from the receipt itself, so a
   forger cannot simply attach their own key.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

AGENT_IDS: tuple[str, ...] = (
    "telemetry_agent",
    "forecasting_agent",
    "negotiation_agent",
    "guardrail_agent",
    "uae_pass_human",
)

A2A_CONTEXT = [
    "https://www.w3.org/ns/credentials/v2",
    {
        "a2a": "https://urban-planner.example/ns/a2a#",
        "A2AReceipt": "a2a:A2AReceipt",
        "sender": "a2a:sender",
        "receiver": "a2a:receiver",
        "payload": "a2a:payload",
        "payloadHash": "a2a:payloadHash",
        "timestamp": "a2a:timestamp",
    },
]
PROOF_TYPE = "Ed25519Signature2020"
HASH_ALGORITHM = "sha256"


def canonical_json(data: Any) -> bytes:
    """Deterministic JSON encoding used for hashing and signing."""
    return json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def hash_payload(payload: Any) -> str:
    """Hex SHA-256 of the canonical JSON form of ``payload``."""
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


class AgentSigner:
    """Holds one Ed25519 keypair per identity and signs/verifies A2A receipts.

    Keys are ephemeral (regenerated on every start) unless ``key_dir`` is given,
    in which case private keys are loaded from / saved to ``<key_dir>/<id>.pem``.
    """

    def __init__(
        self,
        agent_ids: tuple[str, ...] | list[str] = AGENT_IDS,
        key_dir: str | Path | None = None,
    ) -> None:
        self._private_keys: dict[str, Ed25519PrivateKey] = {}
        self._public_keys: dict[str, Ed25519PublicKey] = {}
        self._key_dir = Path(key_dir) if key_dir else None
        if self._key_dir:
            self._key_dir.mkdir(parents=True, exist_ok=True)

        for agent_id in agent_ids:
            key = self._load_key(agent_id) or Ed25519PrivateKey.generate()
            self._private_keys[agent_id] = key
            self._public_keys[agent_id] = key.public_key()
            self._save_key(agent_id, key)

    # ------------------------------------------------------------------ keys
    def _key_path(self, agent_id: str) -> Path | None:
        return self._key_dir / f"{agent_id}.pem" if self._key_dir else None

    def _load_key(self, agent_id: str) -> Ed25519PrivateKey | None:
        path = self._key_path(agent_id)
        if path is None or not path.exists():
            return None
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError(f"{path} is not an Ed25519 private key")
        return key

    def _save_key(self, agent_id: str, key: Ed25519PrivateKey) -> None:
        path = self._key_path(agent_id)
        if path is None or path.exists():
            return
        path.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )

    @property
    def agent_ids(self) -> list[str]:
        return list(self._private_keys)

    def public_key_b64(self, agent_id: str) -> str:
        """Raw 32-byte public key, base64 encoded."""
        raw = self._public_keys[agent_id].public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        return _b64(raw)

    def public_keys(self) -> dict[str, str]:
        """Public-key registry (safe to expose to the frontend)."""
        return {a: self.public_key_b64(a) for a in self._public_keys}

    # --------------------------------------------------------------- signing
    def sign_receipt(
        self, sender: str, receiver: str, payload: dict[str, Any] | Any
    ) -> dict[str, Any]:
        """Create a signed JSON-LD A2A receipt from ``sender`` to ``receiver``."""
        if sender not in self._private_keys:
            raise KeyError(f"Unknown sender: {sender!r}")
        if receiver not in self._public_keys:
            raise KeyError(f"Unknown receiver: {receiver!r}")

        timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        receipt: dict[str, Any] = {
            "@context": A2A_CONTEXT,
            "@type": "A2AReceipt",
            "id": f"urn:uuid:{uuid.uuid4()}",
            "sender": sender,
            "receiver": receiver,
            "timestamp": timestamp,
            "payload": payload,
            "payloadHash": {
                "algorithm": HASH_ALGORITHM,
                "value": hash_payload(payload),
            },
        }
        signature = self._private_keys[sender].sign(canonical_json(receipt))
        receipt["proof"] = {
            "type": PROOF_TYPE,
            "created": timestamp,
            "verificationMethod": f"urn:agent:{sender}#key-1",
            "proofPurpose": "assertionMethod",
            "proofValue": _b64(signature),
        }
        return receipt

    # ---------------------------------------------------------- verification
    def verify_receipt(self, receipt: dict[str, Any]) -> dict[str, Any]:
        """Verify a receipt. Never raises; returns a frontend-friendly result.

        Result: ``{"verified": bool, "reason": str, "sender": str|None,
        "receiver": str|None, "timestamp": str|None, "badge": "Verified"|"Invalid"}``
        """
        sender = receipt.get("sender") if isinstance(receipt, dict) else None
        reason = self._check(receipt)
        ok = reason is None
        return {
            "verified": ok,
            "badge": "Verified" if ok else "Invalid",
            "reason": "Signature and payload hash valid" if ok else reason,
            "sender": sender,
            "receiver": receipt.get("receiver") if isinstance(receipt, dict) else None,
            "timestamp": receipt.get("timestamp") if isinstance(receipt, dict) else None,
        }

    def is_valid(self, receipt: dict[str, Any]) -> bool:
        return self.verify_receipt(receipt)["verified"]

    def _check(self, receipt: Any) -> str | None:
        """Return None if valid, otherwise a human-readable failure reason."""
        if not isinstance(receipt, dict):
            return "Receipt is not a JSON object"
        proof = receipt.get("proof")
        if not isinstance(proof, dict) or "proofValue" not in proof:
            return "Missing proof"
        if proof.get("type") != PROOF_TYPE:
            return "Unsupported proof type"

        sender = receipt.get("sender")
        public_key = self._public_keys.get(sender) if isinstance(sender, str) else None
        if public_key is None:
            return f"Unknown sender: {sender!r}"
        if receipt.get("receiver") not in self._public_keys:
            return f"Unknown receiver: {receipt.get('receiver')!r}"

        try:
            if "payload" not in receipt or "payloadHash" not in receipt:
                return "Missing payload or payloadHash"
            expected = receipt["payloadHash"].get("value")
            if hash_payload(receipt["payload"]) != expected:
                return "Payload hash mismatch (payload was altered)"

            signature = base64.b64decode(proof["proofValue"], validate=True)
            unsigned = {k: v for k, v in receipt.items() if k != "proof"}
            public_key.verify(signature, canonical_json(unsigned))
        except InvalidSignature:
            return "Invalid signature"
        except (binascii.Error, ValueError, TypeError, AttributeError):
            return "Malformed receipt"
        return None


_signer: AgentSigner | None = None


def get_signer() -> AgentSigner:
    """Process-wide singleton so all agents/routes share the same key registry."""
    global _signer
    if _signer is None:
        _signer = AgentSigner()
    return _signer


def verify_receipt(receipt: dict[str, Any]) -> dict[str, Any]:
    """Module-level helper: verify against the shared signer's key registry."""
    return get_signer().verify_receipt(receipt)
