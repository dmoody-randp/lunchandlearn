# csvdedup — CSV de-duplication CLI

Implement `csvdedup.py` (stub provided) so that

    python csvdedup.py INPUT.csv --key COL [--key COL ...] [--output OUT.csv] [--keep first|last] [--ignore-case]

behaves as follows.

1. Reads `INPUT.csv` (first row is the header, standard CSV quoting).
2. Two rows are duplicates when their values in **all** `--key` columns are equal.
   Values are compared after stripping leading/trailing whitespace; with
   `--ignore-case` the comparison is also case-insensitive. The values written
   to the output are left untouched.
3. `--keep first` (default) keeps the first row of each duplicate group,
   `--keep last` keeps the last one. Surviving rows are written in their
   original input order. The header row is always written.
4. Output goes to `--output` if given, otherwise to stdout.
5. A one-line summary `kept N, dropped M` is printed to **stderr**.
6. Errors exit with status 2 and print a message to stderr (nothing on stdout):
   unknown `--key` column, missing input file, or no `--key` given.
7. The module also exposes `dedupe(rows, keys, keep="first", ignore_case=False)`
   operating on a list of dicts (as produced by `csv.DictReader`) and returning
   the surviving list of dicts (it raises `ValueError` if `keep` is neither `"first"` nor
   `"last"`), and `main(argv=None) -> int` returning the exit status.
