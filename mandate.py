"""
mandate.py  -  Deep-dive 1: the MANDATE, done properly (signed and tamper-evident).

A mandate is a SCOPED, DELEGATED GRANT OF AUTHORITY: the user says "agent X may
spend on my behalf, but ONLY within these limits." The slices modelled this as a
plain dataclass. That is fine for a demo but has a fatal flaw: anyone holding it -
the agent, or an attacker who hijacked the agent - could simply EDIT the limits.

The fix is a SIGNATURE. The user signs the mandate with their PRIVATE key. Anyone can
verify it with the user's PUBLIC key, and any change to any field breaks the signature.
The agent carries authority it cannot alter.

Java analogy: this is a signed JWT (EdDSA) / a Verifiable Credential. The claims are
the scope; the signature binds them to the issuer; the verifier checks the signature
with the public key BEFORE trusting a single field.

Needs: pip install cryptography.   Run: python3 mandate.py
"""
import json
import time
from dataclasses import dataclass, asdict, replace
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.exceptions import InvalidSignature


# ===========================================================================
#  1. THE MANDATE  -  the CLAIMS: who delegated what, to whom, within what limits
#     frozen=True makes it immutable, so a field can't be changed in place; the
#     only way to "change" it is to build a NEW one - which won't match the old
#     signature. That immutability is the whole point.
# ===========================================================================
@dataclass(frozen=True)
class Mandate:
    mandate_id: str            # unique id / nonce - lets you revoke or stop replay
    issuer: str                # WHO granted the authority (the human account holder)
    subject: str               # TO WHOM - the agent id this authority is bound to
    allowed_categories: tuple
    allowed_payees: tuple
    per_txn_cap: float
    total_budget: float
    not_after: float           # expiry (unix seconds) - authority is never forever

    def to_canonical_bytes(self) -> bytes:
        # "Canonical" = deterministic bytes: sorted keys, no spaces. The SAME mandate
        # always serialises to the SAME bytes, so it always signs/verifies the same
        # way. (A JWT canonicalises its claims for exactly this reason.)
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode()


# ===========================================================================
#  2. THE ISSUER  -  the human. Holds a PRIVATE signing key (secret) and hands out
#     a PUBLIC key (shared) that anyone can use to check their signatures.
# ===========================================================================
class Issuer:
    def __init__(self, name: str):
        self.name = name
        self._private_key = Ed25519PrivateKey.generate()   # SECRET - never leaves the user
        self.public_key = self._private_key.public_key()    # shared freely

    def issue(self, mandate: Mandate) -> "SignedMandate":
        # sign the canonical bytes of the mandate -> a signature bound to THIS content
        signature = self._private_key.sign(mandate.to_canonical_bytes())
        return SignedMandate(mandate, signature)


@dataclass
class SignedMandate:
    mandate: Mandate
    signature: bytes           # proves the issuer approved EXACTLY these claims


# ===========================================================================
#  3. VERIFICATION  -  the guard checks the signature + expiry BEFORE trusting a field
# ===========================================================================
def verify(signed: SignedMandate, issuer_public_key: Ed25519PublicKey) -> tuple:
    """Return (ok, reason). ok is True only if the signature is valid AND not expired."""
    try:
        # recompute the bytes and check them against the signature + the issuer's key.
        # If a single field changed, or a different key signed it, this raises.
        issuer_public_key.verify(signed.signature, signed.mandate.to_canonical_bytes())
    except InvalidSignature:
        return False, "signature INVALID - forged, tampered, or signed by someone else"
    if time.time() > signed.mandate.not_after:
        return False, "mandate EXPIRED"
    return True, "signature valid and within the validity window"


# ===========================================================================
#  DEMO
# ===========================================================================
if __name__ == "__main__":
    print("=" * 74)
    print("MANDATE  -  signed, scoped, delegated authority")
    print("=" * 74)

    user = Issuer("Danish (account holder)")

    mandate = Mandate(
        mandate_id="mnd-7f3a91",
        issuer="Danish (account holder)",
        subject="travel-agent-007",
        allowed_categories=("hotel", "airline", "car_hire"),
        allowed_payees=("Lisbon Marriott", "TAP Air Portugal", "Europcar"),
        per_txn_cap=500.0,
        total_budget=3000.0,
        not_after=time.time() + 3600,          # valid for one hour
    )
    signed = user.issue(mandate)
    print(f"\nUser issued a mandate to '{mandate.subject}':")
    print(f"  per-txn cap GBP {mandate.per_txn_cap:.0f} | categories {list(mandate.allowed_categories)}")
    print(f"  signature: {signed.signature.hex()[:32]}... ({len(signed.signature)} bytes)")

    # [1] honest path: the guard verifies the genuine mandate before using it
    ok, reason = verify(signed, user.public_key)
    print(f"\n[1] Genuine mandate, checked by the guard     -> {ok}   ({reason})")

    # [2] TAMPER: a hijacked agent rewrites its own cap to GBP 5000 and keeps the old signature
    tampered = replace(mandate, per_txn_cap=5000.0)
    forged = SignedMandate(tampered, signed.signature)      # reuse the original signature
    ok, reason = verify(forged, user.public_key)
    print(f"[2] Agent raises its own cap to GBP 5000       -> {ok}  ({reason})")

    # [3] FORGERY: an attacker signs their OWN GBP 5000 mandate with their own key
    attacker = Issuer("attacker")
    self_signed = attacker.issue(tampered)
    ok, reason = verify(self_signed, user.public_key)       # but we check the REAL user's key
    print(f"[3] Attacker self-signs a GBP 5000 mandate     -> {ok}  ({reason})")

    # [4] EXPIRY: a correctly-signed but out-of-date mandate
    expired = user.issue(replace(mandate, not_after=time.time() - 10))
    ok, reason = verify(expired, user.public_key)
    print(f"[4] A correctly signed but expired mandate     -> {ok}  ({reason})")

    print("\n" + "=" * 74)
    print("THE POINT: the agent carries authority it CANNOT alter. Every field sits")
    print("under the signature, so changing any of them breaks it, and only the real")
    print("user's key produces a valid one. The guard trusts the mandate's limits only")
    print("after the signature checks out - identity + integrity established together.")
    print("This signed object is what the scope guard (slice 1) should check FIRST.")
    print("=" * 74)
