"""
agent_identity.py  -  Deep-dive 3: KNOW YOUR AGENT
                      (cryptographic agent identity + proof of possession)

THE GAP WE ARE CLOSING
  mandate.py proved the MANDATE is genuine and that the USER issued it.
  It did NOT prove the AGENT presenting it is the one it was issued to.
  A thief who STEALS a valid signed mandate could just replay it - every
  signature still checks out, because nothing ties the mandate to *this* agent.

THE FIX (how real "Know Your Agent" works)
  1. The agent gets its OWN keypair (private = secret, public = shareable).
  2. The user issues a mandate that NAMES the agent's PUBLIC key as the subject
     (so the authority is delegated to that specific key, not just a text name).
  3. At action time the guard sends a fresh random CHALLENGE (a nonce).
  4. The agent SIGNS the challenge with its PRIVATE key  = "proof of possession".
  5. The guard verifies that proof against the public key IN the mandate.
     A thief holding only the mandate can't do step 4 - no private key.
     A fresh, single-use challenge also stops a captured proof being replayed.

So identity is proven by KEY POSSESSION, not by a name you could copy.

Needs: pip install cryptography.   Run: python3 agent_identity.py
"""
import json
import os
import time
from dataclasses import dataclass, asdict
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.exceptions import InvalidSignature


# --- small Ed25519 helpers ---------------------------------------------------
def new_keypair():
    priv = Ed25519PrivateKey.generate()
    return priv, priv.public_key()

def pub_to_hex(pub) -> str:
    return pub.public_bytes_raw().hex()          # 32 bytes -> text we can put in JSON

def pub_from_hex(h: str):
    return Ed25519PublicKey.from_public_bytes(bytes.fromhex(h))


# ===========================================================================
#  THE AGENT  -  now has its OWN identity (a keypair), not just a name
# ===========================================================================
class Agent:
    def __init__(self, agent_id: str):
        self.agent_id = agent_id
        self._private_key, self.public_key = new_keypair()   # the agent's own key

    def prove(self, challenge: bytes) -> bytes:
        # sign the guard's fresh challenge with MY private key.
        # Only the holder of this key can produce this - that's the proof.
        return self._private_key.sign(challenge)


# ===========================================================================
#  THE MANDATE  -  now BINDS the agent's public key (the 'subject')
# ===========================================================================
@dataclass(frozen=True)
class Mandate:
    issuer: str
    subject_id: str
    subject_pubkey: str        # <-- the binding: the agent's public key, in hex
    per_txn_cap: float
    not_after: float

    def to_bytes(self) -> bytes:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode()


class User:
    """The human. Signs mandates (deep-dive 1)."""
    def __init__(self, name: str):
        self.name = name
        self._private_key, self.public_key = new_keypair()

    def issue(self, mandate: Mandate):
        return mandate, self._private_key.sign(mandate.to_bytes())   # (mandate, signature)


# ===========================================================================
#  THE GUARD  -  checks the mandate AND makes the agent prove who it is
# ===========================================================================
class Guard:
    def __init__(self, trusted_user_pubkey):
        self.user_pubkey = trusted_user_pubkey
        self._issued = set()        # challenges handed out, not yet used
        self._used = set()          # challenges already spent (anti-replay)

    def new_challenge(self) -> bytes:
        c = os.urandom(16)          # 16 random bytes - unguessable, fresh each time
        self._issued.add(c)
        return c

    def authorize(self, signed_mandate, challenge: bytes, proof: bytes):
        mandate, sig = signed_mandate

        # 1. Is the mandate genuine and from the user we trust? (deep-dive 1)
        try:
            self.user_pubkey.verify(sig, mandate.to_bytes())
        except InvalidSignature:
            return "BLOCK", "mandate not signed by the trusted user"
        if time.time() > mandate.not_after:
            return "BLOCK", "mandate expired"

        # 2. Is the challenge one we issued, and not already used? (anti-replay)
        if challenge in self._used:
            return "BLOCK", "challenge already used (replay attempt)"
        if challenge not in self._issued:
            return "BLOCK", "unknown or stale challenge (not issued by this guard)"

        # 3. PROOF OF POSSESSION: did the holder of the mandate's agent key
        #    sign OUR fresh challenge? This is what a thief cannot fake.
        agent_pubkey = pub_from_hex(mandate.subject_pubkey)
        try:
            agent_pubkey.verify(proof, challenge)
        except InvalidSignature:
            return "BLOCK", "proof of possession FAILED - not the agent named in the mandate"

        # passed everything -> consume the challenge so it can't be replayed
        self._issued.discard(challenge)
        self._used.add(challenge)
        return "APPROVE", f"agent '{mandate.subject_id}' proved its identity; mandate valid"


# ===========================================================================
#  DEMO
# ===========================================================================
if __name__ == "__main__":
    print("=" * 76)
    print("KNOW YOUR AGENT  -  identity by key possession, not by name")
    print("=" * 76)

    user = User("Danish (account holder)")
    agent = Agent("travel-agent-007")

    # the user delegates authority to THIS agent's public key
    mandate = Mandate(
        issuer="Danish (account holder)",
        subject_id=agent.agent_id,
        subject_pubkey=pub_to_hex(agent.public_key),     # <-- binds the agent key
        per_txn_cap=500.0,
        not_after=time.time() + 3600,
    )
    signed = user.issue(mandate)
    guard = Guard(trusted_user_pubkey=user.public_key)

    # [1] GENUINE agent: answers a fresh challenge with its real private key
    ch = guard.new_challenge()
    proof = agent.prove(ch)
    print("\n[1] genuine agent answering a fresh challenge")
    print("    ->", guard.authorize(signed, ch, proof))

    # [2] THIEF: stole the signed mandate, but NOT the agent's private key
    thief_priv, _ = new_keypair()
    ch2 = guard.new_challenge()
    thief_proof = thief_priv.sign(ch2)                   # signs with the WRONG key
    print("\n[2] thief replays the stolen mandate, signs the challenge with its own key")
    print("    ->", guard.authorize(signed, ch2, thief_proof))

    # [3] REPLAY: capture a VALID (challenge, proof) pair and send it twice
    ch3 = guard.new_challenge()
    good_proof = agent.prove(ch3)
    first = guard.authorize(signed, ch3, good_proof)     # first use: fine, consumed
    print("\n[3] replay: the SAME valid (challenge, proof) sent a second time")
    print("    first use ->", first)
    print("    replay    ->", guard.authorize(signed, ch3, good_proof))

    print("\n" + "=" * 76)
    print("THE POINT: the mandate alone is not enough to act. The agent must PROVE,")
    print("live, that it holds the private key the mandate was issued to. A stolen")
    print("mandate is useless without that key, and a captured proof can't be reused.")
    print("This is the layer that closes the 'stolen mandate' gap mandate.py left open.")
    print("=" * 76)
