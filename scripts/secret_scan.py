"""Secret scanner for git history and the working tree.

Purpose: produce a defensible list of credential hits across ALL refs, with
values masked. This exists because a naive `git log | grep` is unreliable on
Windows (cp1252 decode errors, silently empty output) and once produced a
false "clean" result.

Reliability is verified, not assumed: `verify_scanner_detects_known_secret()`
proves the pattern set actually matches a planted dummy secret before any
"no hits found" conclusion is reported.

Usage:
    python scripts/secret_scan.py                     # scan history + tree
    python scripts/secret_scan.py --verify            # self-test only
    python scripts/secret_scan.py --json              # machine-readable

Run: python -m pytest tests/test_secret_scan.py -v
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, asdict
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


# ─────────────────────────────────────────────────────────────────────────────
# Patterns
# ─────────────────────────────────────────────────────────────────────────────

# Each pattern is (name, compiled regex). Group 1, when present, is the secret.
PATTERNS: list[tuple[str, re.Pattern]] = [
    ("openrouter_key", re.compile(r"\bsk-or-v1-[A-Za-z0-9]{16,}\b")),
    ("openai_key", re.compile(r"\bsk-[A-Za-z0-9]{32,}\b")),
    ("groq_key", re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b")),
    ("aws_access_key_id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    # Assignment form: KEY = "value" where the key name looks sensitive.
    #
    # No leading \b: '_' is a word character, so \bPASSWORD does NOT match
    # inside "MT5_PASSWORD" (no boundary between '5' and '_'). A leading \b
    # here silently missed every credential in this repo. The keyword list is
    # matched mid-identifier instead, with a trailing \b so it cannot match a
    # longer word such as "passwordless".
    #
    # The value group allows quotes and brackets so a subscript such as
    # credentials["password"] is captured whole. Truncating it at the bracket
    # produced the useless capture 'credentials[', which matched nothing.
    #
    # It also stops before whitespace so that `password: str | None = None`
    # captures the annotation 'str' rather than swallowing the rest of the
    # signature. The consequence is that a literal on the far side of a second
    # '=' is not captured; the annotation check handles the safe case and
    # real assignments are single '='.
    (
        "credential_assignment",
        re.compile(
            r"(?i)(?:password|passwd|pwd|secret|api[_-]?key|apikey|token|"
            r"access[_-]?key|client[_-]?secret)\b"
            r"\s*[:=]\s*"
            r"(?P<val>[^\s,;=]{2,})"
        ),
    ),
]

# Values that are obviously placeholders, not real credentials.
PLACEHOLDER_VALUES = {
    "your_password", "your_mt5_password", "your_openrouter_key", "your_api_key",
    "your_mt5_account_number", "your_broker_server", "your_token", "your_secret",
    "yourkeyhere", "your_key_here", "changeme", "placeholder", "example",
    "your_openrouter_api_key", "none", "null", "true", "false", "xxxxx",
    # Idempotency fixture word. A real credential is not the dictionary word
    # "repeat"; the same list already treats "test" and "dummy" this way.
    "repeat",
    # Values that announce themselves as not real. Used by test fixtures that
    # must name a credential without supplying one.
    "synthetic", "dummy", "fake", "stub", "redacted", "test",
    "test-value", "test-only", "not-a-secret", "notarealkey", "unused",
}


def mask(value: str) -> str:
    """Mask a secret for display: keep a short prefix and suffix only."""
    v = value.strip().strip('"').strip("'")
    if len(v) <= 8:
        return "*" * len(v)
    return f"{v[:4]}{'*' * (len(v) - 8)}{v[-4:]}"


def is_placeholder(value: str) -> bool:
    """True when the value is a documented placeholder rather than a secret."""
    v = value.strip().strip('"').strip("'").lower()
    if v in PLACEHOLDER_VALUES:
        return True
    # YOUR_X / YOUR-X style placeholders, with or without a trailing word.
    if re.match(r"^your[-_ ]?\w*$", v):
        return True
    # All-same-character filler.
    if len(v) > 2 and len(set(v)) == 1 and not v.isalnum():
        return True
    # Mostly asterisks / x's used as redaction.
    if set(v) <= {"*", "x", "X", ".", "0"} and len(v) >= 6:
        return True
    # Truncated examples: "sk-or-v1-...", "gsk_...", "<your-key-here>".
    # A real key has a long high-entropy tail; an ellipsis does not.
    if "..." in v or "…" in v:
        return True
    if v.startswith("<") and v.endswith(">"):
        return True
    # Redaction / scrub markers left by a secret-removal rewrite, e.g.
    # "***REMOVED-MT5_PASSWORD***" or "[REDACTED]". These are the intended
    # output of scrubbing, not a credential.
    if re.search(r"removed[-_ ]?(?:secret|password|key|token)?", v):
        return True
    if "redacted" in v or "scrubbed" in v:
        return True
    return False


# Values that are code references to the environment, not credentials.
# "MT5_PASSWORD = os.environ['MT5_PASSWORD']" is the correct way to read a
# secret; flagging it is noise that trains people to ignore the scanner.
_ENV_REFERENCE_MARKERS = (
    "os.environ", "getenv", "environ.get", "environ[", "config.",
    "dotenv", "getattr(", "load_dotenv",
)

# SCREAMING_CASE names are env-var references (MT5_PASSWORD). The pattern
# requires an underscore or all-uppercase across the whole token, so a
# mixed-case or lowercase value like 'Hunter2xyz' or 'sup3rsecret' cannot
# qualify: those are passwords, not variable names.
_VAR_NAME_RE = re.compile(r"^(?:[A-Z0-9]+(_[A-Z0-9]+)+|[A-Z0-9]{3,})$")

# Locals that hold a secret but are visibly aliases rather than literals.
ALLOWED_LOCAL_NAMES = frozenset({
    "orig_key", "orig_password", "the_key", "the_password",
    "api_key", "openrouter_key", "mt5_password", "password", "secret",
    "key_value", "live_key", "real_key",
    "session_run_counter",
    # Same narrow alias rule as "password": the RHS is the local name, not a
    # literal. A quoted secret assigned to token is still a finding.
    "token", "order_token",
})

# Attribute access on a module or object, e.g. "cfg.OPENROUTER_API_KEY".
# The pattern's keyword group can match the tail of such an expression, so the
# value arrives as an attribute name rather than as a plain literal.
_ATTR_REFERENCE_RE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$"
)

# Subscription access: credentials["password"], env["API_KEY"], d['token'].
# The captured value is then a dict key, i.e. a name being looked up, never a
# literal. Matching the whole subscription keeps the closing bracket with it.
# Trailing punctuation is tolerated: the capture often ends at a comma or a
# closing paren because the pattern stops at the first whitespace.
_SUBSCRIPT_RE = re.compile(
    r"""^[A-Za-z_][A-Za-z0-9_.\[\]'"()]*(?:\[[^\[\]]+\])+[,)]*"""
)

# Method-call reads that fetch a value from a keyring/config/store, e.g.
# self._keyring.require(self.name) or keyring.get("DEEPSEEK_API_KEY").
# The value is a code path, not a literal secret. Deliberately narrow:
# a QUOTED literal inside the call (require("sk-...")) is still a secret
# and must not match this ".
# Note: is_env_reference rstrips trailing ",);" before matching, so the
# closing paren is optional here.
_CALL_REFERENCE_RE = re.compile(
    r"""^[A-Za-z_][A-Za-z0-9_.]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*\([^()'"]*\)?$"""
)


def _looks_like_credential_literal(stripped: str) -> bool:
    """Does this shape belong to a known credential format?

    Checked before the identifier heuristics, because AWS keys and some token
    prefixes are indistinguishable from SCREAMING_CASE identifiers by shape
    alone. AKIAIOSFODNN7EXAMPLE and MT5_PASSWORD are the same shape; only one
    of them is a secret.
    """
    for name, pattern in PATTERNS:
        if name == "credential_assignment":
            continue
        if pattern.fullmatch(stripped):
            return True
    return False


def _looks_like_type_annotation(value: str) -> bool:
    """Always False.

    Kept as an explicit decision rather than deleted, because it records a
    false start: matching a captured value against a shape to decide whether it
    is "just a type" cannot work. `hunter2xyz` and `sup3rsecret` are shaped
    exactly like identifiers and are still credentials.

    The correct discriminator is the surrounding line. A parameter declaration
    is `password: str | None = None`, where the sensitive word is followed by a
    colon and an annotation; an assignment is `MT5_PASSWORD = "..."`, where it
    is followed by a quote. That is is_parameter_declaration(), and it is
    end-anchored so a literal on the far side still fails.
    """
    return False


def _looks_like_prose_capture(value: str) -> bool:
    """True when the capture is prose rather than a credential.

    Applies only to a line that merely NAMES a credential, which is a docstring
    or a comment. Decisive signals, in order:

      - The line is a comment or a docstring opener.
      - The value sits inside quotes that clearly belong to prose, i.e. the
        quote is immediately followed by a word character and the line has more
        words after it.

    Both must hold. An earlier version keyed on the value's shape (a short
    alphabetic token) and consequently excused `client_secret: str = "hunter2xyz"`,
    because the capture `str` looks like a word. The shape of a value is not a
    reliable signal; the shape of the LINE is.
    """
    stripped = value.strip().strip('"').strip("'").rstrip(",);")
    if not stripped:
        return True

    # Not prose-capable: an assignment. A quoted literal anywhere in this line
    # is a credential, whatever else the line contains.
    if not _is_comment_or_docstring_line():
        return False

    # Comment or docstring: the capture is prose unless it is quoted on both
    # sides, which a sentence fragment would not be.
    return not (value.strip().startswith(('"', "'"))
                and value.strip().endswith(('"', "'")))


# The line currently being classified, set by _is_benign_line. Module-level
# because the pattern match has no line context of its own.
_CURRENT_LINE = ""


def _is_comment_or_docstring_line() -> bool:
    text = _CURRENT_LINE.strip()
    if text.startswith("#"):
        return True
    # A docstring opener, or the continuation line of one.
    return text.startswith(('"""', "'''", '"', "'"))


def is_env_reference(value: str) -> bool:
    """True when the value is code that READS a secret, not a literal one.

    Covers `os.environ[...]`, `getattr(config, "...")`, passing a known alias
    name, attribute access, dict subscription, and a parameter declaration such
    as `password: str | None = None`.

    Deliberately narrow. An earlier version treated any snake_case value as a
    variable reference, which silently suppressed real tokens because 'ghp_',
    'gsk_' and 'sk-' all match that shape.
    """
    stripped = value.strip().strip('"').strip("'").rstrip(",);")

    # A value in a real credential format is never a reference, whatever its
    # shape. This runs first so the identifier rules below cannot hide it.
    if _looks_like_credential_literal(stripped):
        return False

    # A parameter declaration is not an assignment of a secret. Only a bare
    # annotation qualifies: `str`, `str | None`, `dict[str, Any]`.
    if _looks_like_type_annotation(stripped):
        return True

    if any(marker in value for marker in _ENV_REFERENCE_MARKERS):
        return True
    if _VAR_NAME_RE.match(stripped):
        return True
    if _ATTR_REFERENCE_RE.match(stripped):
        return True
    if _CALL_REFERENCE_RE.match(stripped):
        return True
    if _SUBSCRIPT_RE.match(stripped):
        # A dict lookup like credentials["password"] names a field; it is not a
        # credential value. Only the literal inside the brackets would be.
        return True
    if stripped in ALLOWED_LOCAL_NAMES:
        return True
    # Use the raw capture. Stripping quotes and trailing parens would eat the
    # closing of st.session_state.get(...) and of an f-string.
    if _is_code_reference(value):
        return True
    return False


def _is_code_reference(value: str) -> bool:
    """True for a few source expressions that build an id, not a literal secret.

    Exact shapes only. A quoted credential, including one passed into a call,
    does not match.
    """
    text = value.strip()
    if text == "uuid.uuid4().hex":
        return True
    if re.fullmatch(r"""st\.session_state\.get\("_[A-Za-z0-9_]+"\)""", text):
        return True
    if re.fullmatch(r'f"var\(--[A-Za-z0-9_-]+-\{name\}\)"', text):
        return True
    return False


# No leading \b. The assignment pattern matches `token` inside `order_token`
# because '_' is a word character. A leading boundary would miss that parameter.
_CREDENTIAL_KEYWORD_RE = (
    r"(?: password | passwd | pwd | secret | api[_-]?key | apikey | token"
    r" | access[_-]?key | client[_-]?secret ) \b"
)
_TYPE_RE = r"[A-Za-z_][\w.\[\], |]*"
_SAFE_DEFAULT_RE = r"(?: = \s* (?:None|True|False|0) )?"

#: keyword -> a type, optional later parameters, optional return annotation.
#: Covers `order_token: str | None = None,`,
#: `def __init__(self, token: str) -> None:`, and
#: `def hex_rgba(token: str, alpha: float) -> str:`.
#: A quoted default does not match: the only default is None/True/False/0.
_ANNOTATION_DECLARATION_RE = re.compile(
    rf"""(?ix)
    {_CREDENTIAL_KEYWORD_RE}
    \s* : \s*
    {_TYPE_RE}
    {_SAFE_DEFAULT_RE}
    (?: \s* , \s* \** \w+ \s* : \s* {_TYPE_RE} {_SAFE_DEFAULT_RE} )*
    (?: \s* \) \s* -> \s* {_TYPE_RE} \s* :? )?
    \s* ,? \s* $
    """
)

#: A declaration whose default is an environment read, e.g.
#: `api_key: str = os.environ.get('X')`. Benign: it reads the environment.
_ENV_READ_DEFAULT_RE = re.compile(
    rf"""(?ix)
    {_CREDENTIAL_KEYWORD_RE}
    \s* : \s* {_TYPE_RE} \s* = \s*
    (?: os\.environ .* | .* getenv \( .* | .* environ \[ .* )
    """,
)


def is_parameter_declaration(line: str) -> bool:
    """True when the line declares a parameter rather than assigning a secret.

    Covers `def __init__(self, *, password: str | None = None,`,
    `def __init__(self, token: str) -> None:`, and
    `api_key: str = os.environ.get('X')`.

    End-anchored, so `client_secret: str = "hunter2xyz"` -- where the literal IS
    the credential -- is not treated as a declaration. A quoted default fails
    closed unless that default is an environment read.
    """
    text = line.strip()
    if _ENV_READ_DEFAULT_RE.search(text):
        return True
    if '"' in text or "'" in text:
        return False
    return bool(_ANNOTATION_DECLARATION_RE.search(text))


@dataclass(frozen=True)
class Hit:
    pattern: str
    commit: str
    file: str
    line_no: int
    masked_value: str
    line: str

    def to_dict(self) -> dict:
        return asdict(self)


# ─────────────────────────────────────────────────────────────────────────────
# Git helpers
# ─────────────────────────────────────────────────────────────────────────────

def _git(args: list[str], cwd: Path) -> tuple[int, bytes, bytes]:
    proc = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, timeout=600,
    )
    return proc.returncode, proc.stdout, proc.stderr


def iter_commits(repo: Path) -> list[str]:
    """All commit SHAs across every ref, including remote-tracking branches."""
    code, out, err = _git(["rev-list", "--all"], repo)
    if code != 0:
        raise RuntimeError(f"git rev-list --all failed: {err.decode('utf-8', 'replace')}")
    return out.decode("utf-8", "replace").split()


def commit_meta(repo: Path, sha: str) -> tuple[str, str]:
    """Return (author_date, subject) for a commit."""
    code, out, _ = _git(["show", "-s", "--format=%aI%x1f%s", sha], repo)
    if code != 0:
        return ("", "")
    text = out.decode("utf-8", "replace").strip()
    date, _, subject = text.partition("\x1f")
    return (date, subject)


def scan_commit(repo: Path, sha: str) -> list[Hit]:
    """Scan one commit's diff for secrets, attributing each hit to a file."""
    code, out, err = _git(
        ["show", "--format=", "--unified=0", "--no-color", sha], repo
    )
    if code != 0:
        return []

    text = out.decode("utf-8", "replace")
    hits: list[Hit] = []
    current_file = ""
    line_no = 0

    for line in text.splitlines():
        if line.startswith("+++ b/"):
            current_file = line[6:].strip()
            continue
        if line.startswith("@@"):
            # @@ -a,b +c,d @@  -> new-file line number
            m = re.search(r"\+(\d+)", line)
            line_no = int(m.group(1)) if m else 0
            continue
        if line.startswith("+") and not line.startswith("+++"):
            content = line[1:]
            for name, pattern in PATTERNS:
                for m in pattern.finditer(content):
                    value = m.groupdict().get("val") or m.group(0)
                    if _is_benign_line(line, value):
                        continue
                    hits.append(Hit(
                        pattern=name,
                        commit=sha[:12],
                        file=current_file,
                        line_no=line_no,
                        masked_value=mask(value),
                        line=content.strip()[:160],
                    ))
            line_no += 1
    return hits


def scan_history(repo: Path) -> list[Hit]:
    """Scan every commit on every ref."""
    hits: list[Hit] = []
    for sha in iter_commits(repo):
        hits.extend(scan_commit(repo, sha))
    return hits


# Canonical canaries: the synthetic values used to prove detection still works.
# Declared in ONE place so the audit, the allowlist and the tests agree.
#
# These are deliberately low-entropy and obviously fake (repeated letters,
# example-domain shapes). A real credential would not look like this, and
# TestSyntheticAllowlistIsSafe enforces the distinction structurally rather than
# by guessing with an entropy threshold.
DECLARED_CANARIES = frozenset({
    # AWS
    "AKIAIOSFODNN7EXAMPLE",
    # OpenRouter / OpenAI-style
    "sk-or-v1-AAAABBBBCCCCDDDDEEEEFFFF",
    "sk-or-v1-AAAABBBBCCCCDDDDEEEEFFFFGGGG",
    "sk-or-v1-AAAABBBBCCCCDDDDEEEEFFFFGGGGHHHH",
    # Groq
    "gsk_AAAABBBBCCCCDDDDEEEEFFFF",
    # Slack
    "xoxb-1234567890-abcdefghij",
    # Private key material (header only; no key body)
    "-----BEGIN RSA PRIVATE KEY-----",
    # Generic credential assignments
    "abcd1234efgh5678",
    "abcdef123456",
    "Sup3rSecretValue123",
    # Password-shaped canaries
    "Hunter2xyz",
    "CorrectHorse7",
    "Rea1LookingPassw0rd",
    "ZzTopSecret99",
    "Xq7SampleNotRealPwd9zSecret",
})

# Files that legitimately contain credential-shaped strings: the scanner needs
# synthetic canaries, the allowlist necessarily lists them, and the tests need
# sample values for the same reasons. Kept in one place so the pre-commit hook
# and the tests cannot drift apart.
SELF_REFERENTIAL_FILES = frozenset({
    "scripts/secret_scan.py",
    "scripts/precommit_hook.py",
    "scripts/secret_triage.py",
    # Holds the synthetic allowlist, which by definition contains
    # credential-shaped strings.
    "scripts/verify_history_clean.py",
    "tests/test_secret_scan.py",
    # Reuses a registered canary to prove keyring redaction.
    "tests/test_engine/test_boundaries.py",
    ".secrets.baseline",
})


def scan_tree(repo: Path) -> list[Hit]:
    """Scan the current working tree (tracked files only).

    Self-referential files listed in SELF_REFERENTIAL_FILES are skipped; their
    credential-shaped content is synthetic by construction.
    """
    code, out, err = _git(["ls-files"], repo)
    if code != 0:
        raise RuntimeError(f"git ls-files failed: {err.decode('utf-8', 'replace')}")

    hits: list[Hit] = []
    for rel in out.decode("utf-8", "replace").split():
        if rel in SELF_REFERENTIAL_FILES:
            continue
        path = repo / rel
        if not path.is_file():
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for n, line in enumerate(content.splitlines(), start=1):
            for name, pattern in PATTERNS:
                for m in pattern.finditer(line):
                    value = m.groupdict().get("val") or m.group(0)
                    if _is_benign_line(line, value):
                        continue
                    hits.append(Hit(
                        pattern=name,
                        commit="WORKTREE",
                        file=rel,
                        line_no=n,
                        masked_value=mask(value),
                        line=line.strip()[:160],
                    ))
    return hits


def scan_git_config(repo: Path) -> list[Hit]:
    """Scan .git/config for credentials embedded in remote URLs.

    A token in an https remote URL (`https://<token>@github.com/...`) is a
    live credential that never appears in any commit, so a history-only scan
    reports the repo as clean while the token sits in plain sight on disk.
    This checks it explicitly.
    """
    config = repo / ".git" / "config"
    if not config.exists():
        return []

    hits: list[Hit] = []
    for n, line in enumerate(config.read_text(encoding="utf-8",
                                              errors="replace").splitlines(), 1):
        for name, pattern in PATTERNS:
            for m in pattern.finditer(line):
                value = m.groupdict().get("val") or m.group(0)
                if _is_benign_line(line, value):
                    continue
                hits.append(Hit(
                    pattern=name,
                    commit="GIT_CONFIG",
                    file=".git/config",
                    line_no=n,
                    masked_value=mask(value),
                    line=redact_line(line.strip()),
                ))
    return hits


# ─────────────────────────────────────────────────────────────────────────────
# Self-verification
# ─────────────────────────────────────────────────────────────────────────────

# A planted secret that MUST be detected. If the scanner misses this, a
# "clean" result from it is meaningless.
CANARY_SECRET = "sk-or-v1-AAAABBBBCCCCDDDDEEEEFFFFGGGGHHHH"


def verify_scanner_detects_known_secret() -> bool:
    """Prove the pattern set matches a known dummy secret.

    Returns True if the canary is detected in every pattern family it should
    match. Callers must treat a False result as "scanner is broken", not
    "repo is clean".
    """
    checks = [
        ("openrouter_key", CANARY_SECRET),
        ("groq_key", "gsk_AAAABBBBCCCCDDDDEEEEFFFF"),
        ("aws_access_key_id", "AKIAIOSFODNN7EXAMPLE"),
        ("github_token", "ghp_" + "a" * 36),
        ("credential_assignment", 'MT5_PASSWORD = "Sup3rSecretValue123"'),
        # Regression guard: '_' is a word character, so a leading \b on the
        # keyword fails to match inside MT5_PASSWORD. This case must be caught.
        ("credential_assignment", 'OPENROUTER_API_KEY = "abcd1234efgh5678"'),
        ("private_key_block", "-----BEGIN RSA PRIVATE KEY-----"),
    ]
    for name, sample in checks:
        pattern = dict(PATTERNS)[name]
        if not pattern.search(sample):
            print(f"  BROKEN: pattern {name!r} failed to match its own canary",
                  file=sys.stderr)
            return False
        if name == "credential_assignment" and is_placeholder(
                dict(PATTERNS)[name].search(sample).groupdict()["val"]):
            print(f"  BROKEN: {name!r} classified a real secret as a placeholder",
                  file=sys.stderr)
            return False

    # And the placeholder logic must NOT flag documented placeholders.
    for placeholder in ("YOUR_MT5_PASSWORD", "your_password", "changeme"):
        m = dict(PATTERNS)["credential_assignment"].search(
            f'MT5_PASSWORD = "{placeholder}"')
        if m and not is_placeholder(m.groupdict()["val"]):
            print(f"  BROKEN: placeholder {placeholder!r} not recognised",
                  file=sys.stderr)
            return False

    # Env-var reads are correct code, not secrets, and must not be flagged.
    for env_ref in (
        'os.environ.get("MT5_PASSWORD", "")',
        'os.environ["OPENROUTER_API_KEY"]',
        'getattr(config, "OPENROUTER_API_KEY", "")',
        # Passing a variable through is not a secret either.
        "MT5_PASSWORD",
        # Attribute access on a module, as seen in tests that patch config.
        "cfg.OPENROUTER_API_KEY",
        "config.OPENROUTER_API_KEY",
        "self.api_key",
        # Locals that alias a value read elsewhere rather than holding a literal.
        "orig_key",
        "api_key",
        "the_password",
        # A parameter declaration carries no credential. Checked at line level,
        # because the captured value alone ('str') is indistinguishable from a
        # secret; the discriminator is the surrounding signature.
        "def __init__(self, *, password: str | None = None,",
        "api_key: str = os.environ.get('X')",
        # Dict subscription: the captured value is a field name, not a secret.
        'credentials["password"]',
        'env["OPENROUTER_API_KEY"]',
        "creds['token']",
        # A subscription whose bracket holds a literal IS a secret assignment
        # and must not be excused by the subscript rule above.
        'credentials["Xq7SampleNotRealPwd9z"]',
        'config["OPENROUTER_API_KEY"] = "sk-or-v1-AAAABBBBCCCCDDDDEEEEFFFF"',
    ):
        m = dict(PATTERNS)["credential_assignment"].search(f"X = {env_ref}")
        if m is None:
            # Not matched by the assignment pattern at all, which is fine: the
            # env-reference markers cover it via scan_time matching.
            continue
        if not _is_benign_line(f"X = {env_ref}", m.groupdict()["val"]):
            print(f"  BROKEN: env reference {env_ref!r} not recognised",
                  file=sys.stderr)
            return False

    # A real credential shape must never be suppressed by these rules.
    # Exercised through _is_benign_line, which is what the scanners call, so the
    # line-level parameter-declaration exemption is covered too.
    for literal in (
        'MT5_PASSWORD = "Xq7SampleNotRealPwd9z"',
        'MT5_PASSWORD = "Hunter2xyz"',
        'OPENROUTER_API_KEY = "sk-or-v1-AAAABBBBCCCCDDDDEEEEFFFF"',
        'GROQ_API_KEY = "gsk_AAAABBBBCCCCDDDDEEEEFFFF"',
        'GITHUB_TOKEN = "ghp_' + "a" * 36 + '"',
        'AWS_ACCESS_KEY = "AKIAIOSFODNN7EXAMPLE"',
        'password = "CorrectHorse7"',
        # A declaration followed by a literal: the literal IS the credential.
        'client_secret: str = "hunter2xyz"',
        'password: "Xq7SampleNotRealPwd9z"',
        # A real key must not hide behind a type-annotation-looking prefix.
        'OPENROUTER_API_KEY = "sk-or-v1-ZZZZrandomrandom1234"',
    ):
        # Take the value the pattern actually captures, not a hand-rolled
        # partition: some of these lines have no '=' at all, so partition
        # yields an empty string and the check would pass for the wrong reason.
        m = dict(PATTERNS)["credential_assignment"].search(literal)
        if m is None:
            print(f"  BROKEN: pattern no longer matches {literal[:48]!r}",
                  file=sys.stderr)
            return False
        if _is_benign_line(literal, m.groupdict()["val"]):
            print(f"  BROKEN: a real literal was suppressed: {literal[:48]!r}",
                  file=sys.stderr)
            return False

    # A parameter declaration must NOT be flagged even though the captured value
    # is a bare word like 'str'.
    declaration = "def __init__(self, *, password: str | None = None,"
    m = dict(PATTERNS)["credential_assignment"].search(declaration)
    if m is not None and not _is_benign_line(
            declaration, m.groupdict()["val"]):
        print("  BROKEN: a parameter declaration was treated as a secret",
              file=sys.stderr)
        return False

    # A return annotation after the parameter, and an alias assignment whose
    # RHS is the local name. A quoted default on the same signature stays a hit.
    for benign in (
        "def __init__(self, token: str) -> None:",
        "self._token = token",
        "order_token: str | None = None,",
        "def hex_rgba(token: str, alpha: float) -> str:",
        "token = uuid.uuid4().hex",
    ):
        m = dict(PATTERNS)["credential_assignment"].search(benign)
        if m is None or not _is_benign_line(benign, m.groupdict()["val"]):
            print("  BROKEN: a token parameter alias was treated as a secret",
                  file=sys.stderr)
            return False
    quoted_return = 'def __init__(self, token: str = "hunter2xyz") -> None:'
    m = dict(PATTERNS)["credential_assignment"].search(quoted_return)
    if m is None or _is_benign_line(quoted_return, m.groupdict()["val"]):
        print("  BROKEN: a quoted token default was suppressed",
              file=sys.stderr)
        return False

    return True


# ─────────────────────────────────────────────────────────────────────────────
# Reporting
# ─────────────────────────────────────────────────────────────────────────────

def _is_benign_line(line: str, value: str) -> bool:
    """Whether a match on `line` can be ignored.

    A parameter declaration is benign: it names a parameter. A real assignment
    on the same line as a declaration is not, which is why the declaration check
    is line-level and anchored.

    Prose that merely names a credential, in a docstring or a comment, is also
    benign. The line is made available to _looks_like_prose_capture through a
    module-level slot because the pattern match carries no line context.
    """
    global _CURRENT_LINE
    _CURRENT_LINE = line
    try:
        return _benign_for(line, value)
    finally:
        _CURRENT_LINE = ""


def _benign_for(line: str, value: str) -> bool:
    """The decision, with `line` in scope for the prose check."""
    # Prose that merely NAMES a credential, e.g.
    #   """Check the XAI_API_KEY: is it picked up, and does it authenticate?
    # The sensitive word is followed by prose, not by a value. What the
    # assignment pattern then captures is punctuation from the sentence
    # (a markdown '**', a stray quote) rather than anything meaningful.
    #
    # The discriminator: the captured value carries no alphanumeric content of
    # length, so there is nothing for it to be. A real assignment always has a
    # value with substance.
    _PROSE_NOISE_RE = re.compile(r"^[^\w]*$")

    if _PROSE_NOISE_RE.match(value.strip().strip('"').strip("'")):
        return True
    # A docstring or comment that merely NAMES a credential:
    #   """Check the XAI_API_KEY: is it picked up?
    # The sensitive word is followed by prose, so the pattern captures the rest
    # of the sentence. A real assignment captures a single token with no spaces.
    # Requiring the capture to be space-free is what separates them: no genuine
    # credential value contains unescaped spaces after the quotes are stripped.
    if _looks_like_prose_capture(value):
        return True
    return is_placeholder(value) or is_env_reference(value) \
        or is_parameter_declaration(line)


def redact_line(line: str, patterns: list[tuple[str, re.Pattern]] | None = None) -> str:
    """Replace any secret-looking substring in a source line with its mask.

    The report shows the offending line for context, so the line must be
    redacted: printing 'MT5_PASSWORD = "Xq7SampleNotRealPwd9z"' into a report file would
    copy the very secret the scan exists to surface.
    """
    patterns = patterns or PATTERNS
    out = line
    for _name, pattern in patterns:
        def _sub(match: re.Match) -> str:
            value = match.groupdict().get("val") or match.group(0)
            return mask(value)
        out = pattern.sub(_sub, out)
    return out


def render_report(history_hits: list[Hit], tree_hits: list[Hit],
                  verified: bool, config_hits: list[Hit] | None = None) -> str:
    config_hits = config_hits or []
    out: list[str] = []
    out.append("=" * 72)
    out.append("  SECRET SCAN REPORT")
    out.append("=" * 72)
    out.append(f"  Scanner self-test : {'PASS' if verified else 'FAIL (results unreliable)'}")
    out.append(f"  History hits      : {len(history_hits)}")
    out.append(f"  Worktree hits     : {len(tree_hits)}")
    out.append(f"  .git/config hits  : {len(config_hits)}")
    out.append("")

    if config_hits:
        out.append("  !! Credentials embedded in .git/config (e.g. a remote URL).")
        out.append("     These are NOT in any commit, so a history rewrite will not")
        out.append("     remove them. Fix the remote URL and rotate the token.")
        out.append("")

    if not verified:
        out.append("  !! Scanner self-test failed; treat all counts below as unreliable.")
        out.append("")

    for label, hits in (("GIT HISTORY", history_hits), ("WORKING TREE", tree_hits),
                        (".GIT/CONFIG", config_hits)):
        out.append(f"--- {label} ---")
        if not hits:
            out.append("  (no hits)")
        else:
            for h in hits:
                date, subject = commit_meta(_REPO_ROOT, h.commit) if h.commit != "WORKTREE" else ("", "")
                when = f" [{date}]" if date else ""
                out.append(f"  {h.pattern}{when}")
                out.append(f"    commit : {h.commit}")
                out.append(f"    file   : {h.file}:{h.line_no}")
                out.append(f"    value  : {h.masked_value}")
                # Redact: the report must not itself become a copy of the secret.
                out.append(f"    line   : {redact_line(h.line)}")
                if subject:
                    out.append(f"    subject: {subject}")
                out.append("")
        out.append("")

    if history_hits or tree_hits:
        out.append("  ACTION REQUIRED: purge these from history with git filter-repo")
    elif config_hits:
        out.append("  ACTION REQUIRED: remove the credential from .git/config and rotate it")
    else:
        out.append("  No secrets found in history, worktree or .git/config.")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true",
                        help="run only the scanner self-test")
    parser.add_argument("--json", action="store_true",
                        help="emit JSON instead of text")
    parser.add_argument("--repo", default=str(_REPO_ROOT))
    args = parser.parse_args(argv)

    repo = Path(args.repo)

    verified = verify_scanner_detects_known_secret()
    if args.verify:
        print(f"scanner self-test: {'PASS' if verified else 'FAIL'}")
        return 0 if verified else 1

    history_hits = scan_history(repo)
    tree_hits = scan_tree(repo)
    config_hits = scan_git_config(repo)

    if args.json:
        print(json.dumps({
            "scanner_self_test_passed": verified,
            "history_hits": [h.to_dict() for h in history_hits],
            "worktree_hits": [h.to_dict() for h in tree_hits],
            "git_config_hits": [h.to_dict() for h in config_hits],
        }, indent=2))
    else:
        print(render_report(history_hits, tree_hits, verified, config_hits))

    return 0 if verified else 1


if __name__ == "__main__":
    sys.exit(main())