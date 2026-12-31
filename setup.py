"""Build hook: keep in-package tests (test_*.py, conftest.py) out of built distributions.

They live beside the code so pytest finds them in a checkout, but are not part of the
installed package. setuptools has no declarative option for excluding modules, only packages.
"""

from setuptools import setup
from setuptools.command.build_py import build_py as _build_py


class build_py(_build_py):
    def find_package_modules(self, package, package_dir):
        return [
            entry
            for entry in super().find_package_modules(package, package_dir)
            if not (entry[1].startswith("test_") or entry[1] == "conftest")
        ]


setup(cmdclass={"build_py": build_py})
