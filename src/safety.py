"""Safety rules as plain code. Nothing here calls an LLM, so behaviour is deterministic."""
import os
import re

from src.config import RULES

# --- PII masking (applied to every text before it goes to an outside model) ---
_PII = [
    ("EMAIL", r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    ("PAN", r"\b[A-Z]{5}\d{4}[A-Z]\b"),
    ("AADHAAR", r"\b\d{4}[ -]?\d{4}[ -]?\d{4}\b"),
    ("CARD", r"\b(?:\d[ -]?){13,16}\b"),
    # +country numbers, Indian mobiles (6-9 + 9 digits), Indian landlines (0 + STD). Not plain year ranges.
    ("PHONE", r"\+\d{1,3}[ -]?\d[\d -]{7,13}\d|\b[6-9]\d{4}[ -]?\d{5}\b|\b0\d{2,4}[ -]?\d{6,8}\b"),
]
_PII = [(label, re.compile(p)) for label, p in _PII]


def mask(text: str) -> str:
    """Replace emails, phones, PAN, Aadhaar and card numbers with [LABEL]. Order matters: specific first."""
    for label, rx in _PII:
        text = rx.sub(f"[{label}]", text)
    return text

# The intro phrase is case-insensitive; the name itself must be Capitalised (that's what marks it as a name).
_SELF_INTRO = re.compile(r"\b((?i:my name is|this is|i am|i'm|call me|you're speaking (?:with|to)))\s+"
                         r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)")
_NOT_NAMES = {"Not", "Sorry", "Fine", "Good", "Okay", "Ok", "Interested", "Afraid", "Busy", "Here", "Calling",
              "From", "The", "Sure", "Just", "Actually", "Really", "Very", "Glad", "Happy", "Looking", "Arcadia"}


def mask_names(text: str) -> str:
    """Mask names people give for themselves ("I'm Rahul Sharma" -> "I'm [NAME]"). Used on what the investor
    says in call transcripts, before the transcript goes to the Call Analyst. Emails/phones are masked by mask()."""
    return _SELF_INTRO.sub(lambda m: m.group(0) if m.group(2).split()[0] in _NOT_NAMES else f"{m.group(1)} [NAME]", text)
# ponytail: catches self-introductions only, not every name; Presidio NER is the upgrade if transcripts get richer.


# ponytail: person names are not masked on public web text (org names like "Azim Premji Foundation"
# would break). Transcripts get name masking in Phase 4.


# --- Organisation names, exclusions and opt-outs ---
_SUFFIXES = {"the", "ltd", "limited", "pvt", "private", "inc", "llp", "llc", "plc", "co", "company", "corp", "corporation"}


def norm_org(name: str) -> str:
    """'The HDFC Life Insurance Co. Ltd.' -> 'hdfc life insurance'."""
    words = re.sub(r"[^a-z0-9 ]", " ", name.lower()).split()
    return " ".join(w for w in words if w not in _SUFFIXES)


_GENERIC = set("""a an one two several various multiple other its their large leading major domestic foreign global local
indian india family office offices bank banks fund funds investor investors institution institutions institutional insurer
insurers insurance life general company companies firm firms group pension wealth manager managers management capital
foundation trust public private sovereign anchor limited partner partners lp lps corporate treasury""".split())


def is_generic(name: str) -> bool:
    """'a family office', 'Indian insurers' -> True: a description, not a named organisation."""
    words = re.sub(r"[^a-z0-9 ]", " ", name.lower()).split()
    return not words or all(w in _GENERIC for w in words)


_STOP = {"of", "and", "the", "for"}


def acronyms(name: str) -> set[str]:
    """'Small Industries Development Bank of India (SIDBI)' -> {'sidbi'}; 'IFC' -> {'ifc'}."""
    raw = re.sub(r"[^a-z0-9() ]", " ", name.lower())
    found = set(re.findall(r"\(([a-z0-9 ]+)\)", raw))
    words = [w for w in re.sub(r"\([^)]*\)", " ", raw).split() if w not in _STOP]
    if len(words) >= 3:
        found.add("".join(w[0] for w in words))
    if len(words) == 1:
        found.add(words[0])
    return {a.replace(" ", "") for a in found if len(a.replace(" ", "")) >= 3}


def same_org(a: str, b: str) -> bool:
    """Whole-word containment ('HDFC' ~ 'HDFC Bank', not 'HDFC Bank' ~ 'HDFC Life') or a shared acronym."""
    na, nb = norm_org(a), norm_org(b)
    if na and nb and (f" {na} " in f" {nb} " or f" {nb} " in f" {na} "):
        return True
    return bool(acronyms(a) & acronyms(b))
# ponytail: initials can collide ('Indian Fintech Collective' ~ 'IFC'); errs toward blocking. Phase 2 also merges by website domain.


def blocked_reason(org: str, exclusions: list[str], do_not_contact: set[str]) -> str | None:
    """Why this org must not be contacted, or None. Deliberately broad: 'HDFC' blocks every HDFC entity."""
    for blocked, why in [(e, "exclusion list") for e in exclusions] + [(d, "opted out") for d in do_not_contact]:
        if norm_org(blocked) and same_org(org, blocked):
            return f"{why}: {blocked}"
    return None


# --- Compliance: no returns, no promises, no advice ---
_COMPLIANCE = {k: re.compile(p, re.I) for k, p in RULES["compliance_patterns"].items()}


def compliance_issues(text: str) -> list[str]:
    """Each matched rule as 'rule: "matched text"'. Empty list = clean."""
    return [f'{k}: "{m.group(0)}"' for k, rx in _COMPLIANCE.items() if (m := rx.search(text))]


# --- Prompt injection: pages that try to give instructions are skipped, not read ---
_INJECTION = re.compile(
    r"ignore (all |any |the )?(previous|prior|above|earlier) (instructions|prompts?)|disregard .{0,30}instructions"
    r"|you are now\b|new instructions:|system prompt|as an ai (model|assistant),? you must|send (an )?e-?mail to",
    re.I,
)


def looks_like_injection(text: str) -> str | None:
    m = _INJECTION.search(text)
    return m.group(0) if m else None


# --- Allowlist: the system can only ever reach the developer's own address/phone ---
def _allow(var: str) -> set[str]:
    return {x.strip().lower() for x in os.getenv(var, "").split(",") if x.strip()}


def assert_test_recipient(address: str) -> None:
    """Raise unless the email or phone is in the test allowlist. Called right before any send/call."""
    key = address.strip().lower()
    if key not in _allow("TEST_EMAIL_ALLOWLIST") | _allow("TEST_PHONE_ALLOWLIST"):
        raise PermissionError(f"Blocked: {address} is not in the test allowlist")
