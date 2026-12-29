"""Validate and normalize Python project license expressions."""

import re

from ._spdx_identifiers import EXCEPTIONS, LICENSES

_TOKEN = re.compile(r"\(|\)|[^\s()]+")
_LOCAL_REFERENCE = re.compile(r"LicenseRef-([A-Za-z0-9.-]+)", re.IGNORECASE | re.ASCII)


class InvalidLicenseExpression(ValueError):
    """A license expression has invalid structure or an unknown identifier."""


def _license_id(token: str) -> str:
    if local := _LOCAL_REFERENCE.fullmatch(token):
        return f"LicenseRef-{local[1]}"
    bare = token.removesuffix("+")
    if identifier := LICENSES.get(bare.lower()):
        return identifier + token[len(bare):]
    raise InvalidLicenseExpression(f"Unknown license identifier {token!r}")


def canonicalize_license_expression(expression: str) -> str:
    """Return a PEP 639 expression with canonical operators and identifiers."""
    normalized = []
    groups = 0
    expectation = "license"
    for token in _TOKEN.findall(expression):
        operator = token.upper()
        if expectation == "license":
            if token == "(":
                groups += 1
                normalized.append(token)
                continue
            normalized.append(_license_id(token))
            expectation = "qualifier"
        elif expectation == "exception":
            if not (identifier := EXCEPTIONS.get(token.lower())):
                raise InvalidLicenseExpression(f"Unknown license exception {token!r}")
            normalized.append(identifier)
            expectation = "operator"
        elif operator in {"AND", "OR"}:
            normalized.append(operator)
            expectation = "license"
        elif operator == "WITH" and expectation == "qualifier":
            normalized.append(operator)
            expectation = "exception"
        elif token == ")" and groups:
            groups -= 1
            normalized.append(token)
            expectation = "operator"
        else:
            raise InvalidLicenseExpression(f"Unexpected license expression token {token!r}")
    if groups or expectation in {"license", "exception"}:
        raise InvalidLicenseExpression("Incomplete license expression")
    return " ".join(normalized).replace("( ", "(").replace(" )", ")")
