"""CSV de-duplication CLI. See SPEC.md."""
import argparse
import csv
import sys


def _norm(value, ignore_case):
    value = (value or "").strip()
    return value.lower() if ignore_case else value


def dedupe(rows, keys, keep="first", ignore_case=False):
    if keep not in ("first", "last"):
        raise ValueError("keep must be 'first' or 'last'")
    chosen = {}
    for index, row in enumerate(rows):
        ident = tuple(_norm(row.get(k), ignore_case) for k in keys)
        if keep == "last" or ident not in chosen:
            chosen[ident] = index
    return [rows[i] for i in sorted(chosen.values())]


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, f"csvdedup: error: {message}\n")


def _fail(message):
    print(f"csvdedup: error: {message}", file=sys.stderr)
    return 2


def _write(out, fieldnames, rows):
    writer = csv.DictWriter(out, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)


def main(argv=None) -> int:
    parser = _Parser(prog="csvdedup", description="De-duplicate a CSV file.")
    parser.add_argument("input")
    parser.add_argument("--key", action="append", default=[])
    parser.add_argument("--output")
    parser.add_argument("--keep", choices=["first", "last"], default="first")
    parser.add_argument("--ignore-case", action="store_true")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if not args.key:
        return _fail("at least one --key is required")
    try:
        with open(args.input, newline="") as fh:
            reader = csv.DictReader(fh)
            fieldnames = reader.fieldnames or []
            rows = list(reader)
    except OSError as exc:
        return _fail(f"cannot read {args.input}: {exc.strerror}")
    missing = [k for k in args.key if k not in fieldnames]
    if missing:
        return _fail(f"unknown column(s): {', '.join(missing)}")

    # DictReader files surplus fields under the None key; refuse before writing anything.
    for number, row in enumerate(rows, start=2):
        if None in row:
            return _fail(f"{args.input}: row {number} has more fields than the header")

    kept = dedupe(rows, args.key, keep=args.keep, ignore_case=args.ignore_case)
    if args.output:
        try:
            with open(args.output, "w", newline="") as out:
                _write(out, fieldnames, kept)
        except OSError as exc:
            return _fail(f"cannot write {args.output}: {exc.strerror or exc}")
    else:
        _write(sys.stdout, fieldnames, kept)
    print(f"kept {len(kept)}, dropped {len(rows) - len(kept)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
