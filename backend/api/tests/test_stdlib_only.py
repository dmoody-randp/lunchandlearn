"""Lambda code must use only stdlib + boto3/botocore (SPEC section 2)."""

import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCES = [
    os.path.join(HERE, "..", "handler.py"),
    *[
        os.path.join(HERE, "..", "..", "common", f)
        for f in os.listdir(os.path.join(HERE, "..", "..", "common"))
        if f.endswith(".py")
    ],
]
ALLOWED_THIRD_PARTY = {"boto3", "botocore", "common"}


def _imported_roots(path):
    tree = ast.parse(open(path).read())
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            roots.add(node.module.split(".")[0])
    return roots


def test_only_stdlib_boto3_and_local_common_imported():
    for path in SOURCES:
        for root in _imported_roots(path):
            assert root in sys.stdlib_module_names or root in ALLOWED_THIRD_PARTY, (path, root)
