"""CSV de-duplication CLI. See SPEC.md."""
import sys


def dedupe(rows, keys, keep="first", ignore_case=False):
    raise NotImplementedError


def main(argv=None) -> int:
    raise NotImplementedError


if __name__ == "__main__":
    sys.exit(main())
