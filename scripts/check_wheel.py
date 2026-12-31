"""Assert the built wheel ships the web assets and demo data and no test modules."""

import glob
import sys
import zipfile

REQUIRED = [
    "meridian/web/index.html",
    "meridian/web/app.js",
    "meridian/web/styles.css",
    "meridian/demo/export-hidden-failure/walkthrough.md",
    "meridian/demo/payment-retry-success/junit-payments.xml",
]


def main() -> int:
    wheels = glob.glob("dist/*.whl")
    if len(wheels) != 1:
        print(f"expected exactly one wheel in dist/, found {wheels}")
        return 1
    names = zipfile.ZipFile(wheels[0]).namelist()
    missing = [n for n in REQUIRED if n not in names]
    tests = [
        n for n in names if n.rsplit("/", 1)[-1].startswith("test_") or n.endswith("/conftest.py")
    ]
    if missing or tests:
        print(f"wheel is missing {missing}; wheel contains test files {tests}")
        return 1
    print(f"wheel ok: {len(names)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
