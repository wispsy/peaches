"""Compare installed SPDX validation with Packaging 26.4."""

from importlib.metadata import version

from packaging.licenses import canonicalize_license_expression as reference

from peaches._spdx_identifiers import EXCEPTIONS, LICENSES, SPDX_VERSION
from peaches.spdx import canonicalize_license_expression

_EXPRESSIONS = (
    "mit and (Apache-2.0 or BSD-2-Clause)", "GPL-2.0+", "MIT+", "MIT +",
    "(MIT) WITH LLVM-exception", "MIT with llvm-exception", "MIT WITH LLVM-exception+",
    "LicenseRef-Foo+", "LICENSEREF-Foo", "LicenseRef-", "LicenseRef-.",
    "DocumentRef-x:LicenseRef-y", "MIT AND(MIT OR 0BSD)", "NONE",
    "MIT AND Apache-2.0 OR BSD-2-Clause", "MIT WITH Classpath-exception-2.0",
    "MIT AND MIT", "(MIT WITH LLVM-exception)", "MIT+ WITH LLVM-exception",
    "LicenseRef-X WITH LLVM-exception", "MIT(AND Apache-2.0)", "((MIT))",
    "MIT AND\nApache-2.0", "MIT AND OR BSD-2-Clause", "MIT AND ( )",
    "MIT\u00a0AND\u00a00BSD", "MIT WITH (LLVM-exception)", "LicenseRef-X LicenseRef-Y",
    "MIT OR unknown", "MIT AND (Apache-2.0", ")(MIT)", "",
)


def outcome(normalize, expression):
    try:
        return normalize(expression)
    except ValueError:
        return None


def main():
    if version("packaging") != "26.4":
        raise SystemExit("Expected Packaging 26.4")
    cases = (*LICENSES, *(f"MIT with {identifier}" for identifier in EXCEPTIONS), *_EXPRESSIONS)
    for expression in cases:
        expected = outcome(reference, expression)
        actual = outcome(canonicalize_license_expression, expression)
        if actual != expected:
            raise SystemExit(f"{expression!r}: Peaches {actual!r}, Packaging {expected!r}")
    print(f"Matched {len(cases)} expressions against Packaging 26.4 and SPDX {SPDX_VERSION}")


if __name__ == "__main__":
    main()
