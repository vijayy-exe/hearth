"""Finds keys and passwords in text, so that none is sent to a cloud model.

It knows the public formats of common keys, and values that are named as a password, key or token. It can miss a secret
that has no known shape and no name beside it. A wrong hit costs little: the question is answered on this Mac.
"""

from __future__ import annotations

import re

# What it is, a part that is always in it, which is quick to look for, and its shape. (?<!..) stops a hit in the middle of
# a longer word.
SHAPES = [
    ("a private key", "PRIVATE KEY", r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY"),
    ("an Anthropic key", "sk-ant-", r"(?<![\w-])sk-ant-[\w-]{20,}"),
    ("an API key", "sk-", r"(?<![\w-])(?:sk-(?:proj|svcacct|admin|or)-[\w-]{20,}|sk-[A-Za-z0-9]{32,})"),
    ("a Groq key", "gsk_", r"(?<![\w-])gsk_[A-Za-z0-9]{40,}"),
    ("an xAI key", "xai-", r"(?<![\w-])xai-[A-Za-z0-9]{40,}"),
    ("a Google key", "AIza", r"(?<![\w-])AIza[\w-]{35}"),
    ("a Hugging Face token", "hf_", r"(?<![\w-])hf_[A-Za-z0-9]{30,}"),
    ("a GitHub token", "_", r"(?<![\w-])(?:gh[opusr]_[A-Za-z0-9]{36}|github_pat_\w{50,})"),
    ("a GitLab token", "glpat-", r"(?<![\w-])glpat-[\w-]{20}"),
    ("an AWS key", "IA", r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9])"),
    ("a Slack token", "xox", r"(?<![\w-])xox[abeprs]-[\w-]{20,}"),
    ("a Slack address", "hooks.slack.com", r"hooks\.slack\.com/services/\w+/\w+/\w{16,}"),
    ("a Stripe key", "_", r"(?<![\w-])(?:[sr]k_(?:live|test)|whsec)_[A-Za-z0-9]{20,}"),
    ("an npm token", "npm_", r"(?<![\w-])npm_[A-Za-z0-9]{36}"),
    ("a PyPI token", "pypi-", r"(?<![\w-])pypi-[\w-]{50,}"),
    ("a SendGrid key", "SG.", r"(?<![\w-])SG\.[\w-]{20,}\.[\w-]{40,}"),
    ("a Telegram bot token", ":AA", r"(?<![\w-])\d{8,10}:AA[\w-]{33}"),
    ("a sign in token", "eyJ", r"(?<![\w-])eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}"),
    ("a sign in token", "", r"(?i:\b(?:bearer|basic)) +(?=[A-Za-z._~+/=-]*\d)[A-Za-z0-9._~+/=-]{20,}"),
]
FORMATS = [(kind, part, re.compile(shape)) for kind, part, shape in SHAPES]
URL = re.compile(r"(?<![\w+.-])[A-Za-z][\w+.-]{1,20}://[^\s/:@]{0,100}:([^\s/@]{3,200})@")
NAMED = re.compile(
    r"""(pass(?:word|wd|phrase|code)|pwd|secret|token|api[_-]?key|access[_ -]?key|(?:api|secret|license)\ key)
        [\w-]{0,20}+ ["'`]?+ \s{0,3}+ (=>|:=|[:=]|is\b) \s{0,3}+ (["'`]?+)
        ([^\s"'`,;<>(){}\[\]]{6,300}+) (?![(\[])""",
    re.IGNORECASE | re.VERBOSE,
)
# Values that only stand for a secret: examples, variable names and fields of an object
STAND_IN = re.compile(
    r"your|example|placeholder|change.?me|dummy|redacted|x{4}|\*{3}|\.{3}|^\$[A-Za-z_{(]|\$\{|^%|^(?:pass(?:word|wd)?|pwd|secret)$",
    re.IGNORECASE,
)
VARIABLE = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")


def _named(hit: re.Match[str]) -> str | None:
    name, sign, quote, value = hit[1].lower(), hit[2].lower(), hit[3], hit[4].rstrip(".?!:")
    if STAND_IN.search(value) or (not quote and VARIABLE.fullmatch(value)):
        return None
    digit, letter = any(c.isdigit() for c in value), any(c.isalpha() for c in value)
    if name.startswith(("pass", "pwd")):
        return "a password" if len(value) >= 6 and (digit or any(c in "!@#$%^&*" for c in value)) else None
    if sign == "is" and name in ("secret", "token"):
        return None  # ordinary words, as in "the token is ..."
    return "a key or token" if len(value) >= 12 and digit and letter else None


def found(text: str) -> str | None:
    """What kind of secret is in the text, or None. Never says the secret itself."""
    for kind, part, shape in FORMATS:
        for hit in shape.finditer(text) if part in text else ():
            if len(hit[0]) > 80 or not STAND_IN.search(hit[0]):
                return kind
    if "://" in text and any(not STAND_IN.search(hit[1]) for hit in URL.finditer(text)):
        return "a password in an address"
    return next(filter(None, map(_named, NAMED.finditer(text))), None)
