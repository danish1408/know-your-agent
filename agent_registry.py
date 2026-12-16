"""
agent_registry.py  -  Deep-dive 4: KNOW YOUR AGENT, the REGISTRY
                      (universal ID, governance/revocation, behavioural profile)

Builds ON TOP of agent_identity.py (it imports from it). The split:

  agent_identity.py  ->  "does this agent HOLD the key?"      (hard identity)
  agent_registry.py  ->  "is this a KNOWN, ACTIVE, IN-PATTERN agent?"  (this file)

WHAT THE REGISTRY ADDS over proof-of-possession:
  1. UNIVERSAL ID  - derived from the agent's public key (a key fingerprint), so the
     id is unique AND cryptographically bound - you can't claim an id you don't own.
  2. GOVERNANCE    - status (active / suspended / revoked) and allowed_functions.
     This is the big win: proof-of-possession trusts the key forever; a registry lets
     you REVOKE a compromised agent even though its key still signs perfectly.
  3. BEHAVIOURAL PROFILE - a per-agent baseline the guard scores context against.

THE HARD/SOFT SPLIT (why this design, given agents run in the cloud):
  - the KEY proves WHO the agent is (hard). IP/geo can't - cloud, spoofable.
  - TRANSACTION behaviour (payees, amounts, velocity, functions) is the STRONG risk
    signal: a hijacked agent's behaviour changes even if its network footprint doesn't.
  - NETWORK/GEO (ASN, residential-vs-datacenter, region, impossible-travel) is a
    LOW-WEIGHT soft flag - its real job is to catch a STOLEN key run from the wrong
    place, which crypto is blind to (the thief holds the real key).

Needs: pip install cryptography; keep agent_identity.py next to this file.
Run: python3 agent_registry.py
"""
import hashlib
import time
from dataclasses import dataclass, field

from agent_identity import Agent, User, Mandate, Guard, pub_from_hex, pub_to_hex


# --- the universal id: a fingerprint of the public key -----------------------
def uid_from_pubkey(pub) -> str:
    # sha256 of the raw key -> a short, unique, cryptographically-bound id.
    return "agt_" + hashlib.sha256(pub.public_bytes_raw()).hexdigest()[:16]


# illustrative only - a real list comes from sanctions/compliance data
SANCTIONED_COUNTRIES = {"KP", "IR", "SY", "RU"}


# ===========================================================================
#  THE AGENT RECORD  -  what the registry knows about one agent
# ===========================================================================
@dataclass
class AgentRecord:
    # --- identity & governance (the HARD core) ---
    agent_uid: str
    public_key_hex: str
    owner: str
    status: str = "active"                       # active / suspended / revoked
    allowed_functions: set = field(default_factory=set)
    # --- behavioural baseline (the STRONG risk signal: transactions) ---
    known_payees: set = field(default_factory=set)
    typical_amount: float = 0.0
    # --- network baseline (the SOFT, low-weight flag) ---
    home_region: str = ""
    home_ip_type: str = "datacenter"             # a real agent lives in a datacenter


class Registry:
    def __init__(self):
        self._by_uid = {}

    def register(self, record: AgentRecord):
        self._by_uid[record.agent_uid] = record
        return record.agent_uid

    def lookup(self, agent_uid: str):
        return self._by_uid.get(agent_uid)

    def revoke(self, agent_uid: str):
        if agent_uid in self._by_uid:
            self._by_uid[agent_uid].status = "revoked"


# ===========================================================================
#  CONTEXT RISK  -  transactions weigh heavy, network weighs light
#  Returns (score 0..1, reasons). We take the DOMINANT signal (like slice 3).
# ===========================================================================
def context_risk(rec: AgentRecord, ctx: dict):
    signals = []

    # --- STRONG: transaction behaviour ---
    if ctx["payee"] not in rec.known_payees:
        signals.append((0.50, "new payee (not in this agent's history)"))
    if rec.typical_amount and ctx["amount"] > 2 * rec.typical_amount:
        signals.append((0.60, f"amount GBP {ctx['amount']:.0f} is >2x usual GBP {rec.typical_amount:.0f}"))

    # --- HARD-ish: compliance / cloning ---
    if ctx.get("country") in SANCTIONED_COUNTRIES:
        signals.append((0.60, f"request from sanctioned region ({ctx['country']})"))
    if ctx.get("impossible_travel"):
        signals.append((0.80, "impossible travel - the key is in use in two places at once (cloned)"))

    # --- SOFT / low weight: network footprint (cloud makes this noisy) ---
    if ctx.get("ip_type") == "residential":
        signals.append((0.30, "running from a residential IP (agents normally run in datacenters)"))
    if ctx.get("region") and ctx["region"] != rec.home_region:
        signals.append((0.15, f"region {ctx['region']} differs from home {rec.home_region} (often a benign migration)"))

    if not signals:
        return 0.0, ["in pattern"]
    dominant = max(s[0] for s in signals)
    return dominant, [r for _, r in signals]


# ===========================================================================
#  THE KYA DECISION  -  identity FIRST, then registry governance, then context
# ===========================================================================
BLOCK_AT, STEPUP_AT = 0.70, 0.40

def kya_authorize(guard, registry, signed_mandate, challenge, proof, ctx):
    # 1) HARD IDENTITY (agent_identity.py): genuine mandate + proof of possession + anti-replay
    verdict, reason = guard.authorize(signed_mandate, challenge, proof)
    if verdict != "APPROVE":
        return "BLOCK", f"identity: {reason}"

    # identity is proven -> resolve the universal id from the key the mandate names
    agent_pub = pub_from_hex(signed_mandate[0].subject_pubkey)
    uid = uid_from_pubkey(agent_pub)

    # 2) GOVERNANCE
    rec = registry.lookup(uid)
    if rec is None:
        return "BLOCK", "registry: agent is not registered (unknown agent)"
    if rec.status != "active":
        return "BLOCK", f"registry: agent status is '{rec.status}' (e.g. revoked)"
    if ctx["function"] not in rec.allowed_functions:
        return "BLOCK", f"registry: function '{ctx['function']}' not permitted for this agent"

    # 3) BEHAVIOURAL / CONTEXT RISK
    score, reasons = context_risk(rec, ctx)
    tag = f"risk {score:.2f}: {'; '.join(reasons)}"
    if score >= BLOCK_AT:
        return "BLOCK", tag
    if score >= STEPUP_AT:
        return "STEP_UP", tag
    return "APPROVE", f"agent {uid} known, active, in pattern ({tag})"


# ===========================================================================
#  DEMO  -  ties identity + registry + behaviour together
# ===========================================================================
if __name__ == "__main__":
    print("=" * 80)
    print("KNOW YOUR AGENT - registry (universal id, revocation, behaviour)")
    print("=" * 80)

    user = User("Danish (account holder)")
    agent = Agent("travel-agent-007")
    guard = Guard(trusted_user_pubkey=user.public_key)
    registry = Registry()

    # --- enrol the agent: universal id comes from its public key ---
    uid = uid_from_pubkey(agent.public_key)
    registry.register(AgentRecord(
        agent_uid=uid,
        public_key_hex=pub_to_hex(agent.public_key),
        owner="Danish (account holder)",
        allowed_functions={"pay", "search"},
        known_payees={"Lisbon Marriott", "TAP Air Portugal"},
        typical_amount=360.0,
        home_region="aws-eu-west-2",
    ))
    # the mandate binds the same key
    mandate = Mandate(issuer=user.name, subject_id=agent.agent_id,
                      subject_pubkey=pub_to_hex(agent.public_key),
                      per_txn_cap=500.0, not_after=time.time() + 3600)
    signed = user.issue(mandate)
    print(f"\nEnrolled agent '{agent.agent_id}' with universal id: {uid}")

    def attempt(label, ctx):
        ch = guard.new_challenge()
        proof = agent.prove(ch)              # the REAL agent key signs (even a stolen-key run uses it)
        v, r = kya_authorize(guard, registry, signed, ch, proof, ctx)
        print(f"\n{label}\n    -> {v}\n       {r}")

    # [A] genuine: known payee, normal amount, home region, datacenter
    attempt("[A] genuine request (AWS eu-west-2, known payee, normal amount)",
            {"function": "pay", "payee": "Lisbon Marriott", "amount": 360,
             "region": "aws-eu-west-2", "ip_type": "datacenter", "country": "GB"})

    # [B] REVOCATION: admin kills the agent; crypto still passes, registry refuses
    registry.revoke(uid)
    attempt("[B] after the agent is REVOKED (key still signs, but registry says no)",
            {"function": "pay", "payee": "Lisbon Marriott", "amount": 360,
             "region": "aws-eu-west-2", "ip_type": "datacenter", "country": "GB"})
    registry.lookup(uid).status = "active"      # restore for the next cases

    # [C] STOLEN KEY run from a residential IP abroad, while the real agent is still live
    attempt("[C] stolen key: residential IP, another country, key seen in two places",
            {"function": "pay", "payee": "Lisbon Marriott", "amount": 360,
             "region": "home-broadband", "ip_type": "residential", "country": "RU",
             "impossible_travel": True})

    # [D] BENIGN migration: new datacenter region only -> should NOT over-block
    attempt("[D] benign migration (new datacenter region, everything else normal)",
            {"function": "pay", "payee": "Lisbon Marriott", "amount": 360,
             "region": "aws-eu-west-1", "ip_type": "datacenter", "country": "IE"})

    # [E] FUNCTION not allowed for this agent
    attempt("[E] agent tries a function outside its allowed set",
            {"function": "transfer_crypto", "payee": "Lisbon Marriott", "amount": 360,
             "region": "aws-eu-west-2", "ip_type": "datacenter", "country": "GB"})

    print("\n" + "=" * 80)
    print("THE POINT: identity (the key) says WHO; the registry says KNOWN/ACTIVE/ALLOWED;")
    print("behaviour says IN-PATTERN. Revocation [B] and the stolen-key catch [C] are the")
    print("two things crypto alone cannot do - and [D] shows we don't over-block a benign")
    print("cloud migration, because network signals are low-weight by design.")
    print("=" * 80)
