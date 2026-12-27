"""What the tests share."""

import os

# As the image runs (Dockerfile): with OpenBLAS's threads, Parakeet's score
# for a wake word comes out a few thousandths different, which is enough to
# turn a verdict right at a threshold. Set before anything imports numpy.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")


def pytest_terminal_summary(terminalreporter) -> None:
    """Every wake word clip's verdict in one table (``test_wake_audio.py``),
    so that a run says which reports the verifier now gets right, and not
    only which it does not."""
    rows = sorted(
        (
            value
            for reports in terminalreporter.stats.values()
            for report in reports
            if getattr(report, "when", None) == "call"
            for name, value in getattr(report, "user_properties", ())
            if name == "wake_audio"
        ),
        key=lambda row: row["clip"],
    )
    if not rows:
        return

    columns = ("result", "clip", "now", "scores", "was")
    widths = {
        column: max(len(column), *(len(str(row[column])) for row in rows))
        for column in columns
    }
    terminalreporter.section("wake word audio")
    for row in ({column: column for column in columns}, *rows):
        terminalreporter.write_line(
            "  ".join(f"{row[column]!s:<{widths[column]}}" for column in columns).rstrip()
        )

    counts: dict[str, int] = {}
    for row in rows:
        counts[row["result"]] = counts.get(row["result"], 0) + 1
    terminalreporter.write_line(
        ", ".join(f"{count} {result}" for result, count in sorted(counts.items()))
    )
