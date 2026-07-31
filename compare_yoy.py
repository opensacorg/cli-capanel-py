"""
Compare column headers year-over-year.

Usage:
  uv run compare_yoy.py                          # auto-scan cwd, compare 2024↔2025
  uv run compare_yoy.py /path/to/dir             # scan a directory
  uv run compare_yoy.py /path/to/dir --years 2023 2024
  uv run compare_yoy.py file_a.txt file_b.txt … # explicit file list (auto-pairs)
  uv run compare_yoy.py --sep tab                # override delimiter
"""

import argparse
import re
import sys
from pathlib import Path

import pandas as pd
from rich import box
from rich.columns import Columns
from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

console = Console()


# ── helpers ───────────────────────────────────────────────────────────────────


def resolve_sep(raw: str) -> str:
    return {"caret": "^", "tab": "\t", "comma": ",", "pipe": "|"}.get(raw.lower(), raw)


def load_columns(path: Path, sep: str) -> list[str]:
    """Return columns in original order (not a set — order matters for change detection)."""
    try:
        df = pd.read_csv(path, sep=sep, nrows=0, encoding="latin-1")
        return list(df.columns)
    except FileNotFoundError:
        console.print(f"[bold red]Error:[/] file not found: {path}")
        sys.exit(1)


def _resolve_dir(args: list[str]) -> Path | None:
    """Try to detect a directory from positional args.

    Handles the case where the shell word-splits a path with spaces or
    special characters (parentheses, etc.) into multiple argv entries.
    """
    # 1. Single-arg fast path
    if len(args) == 1:
        p = Path(args[0])
        if p.is_dir():
            return p

    # 2. Try joining all args as one path (handles shell word-splitting)
    joined = Path(" ".join(args))
    if joined.is_dir():
        return joined

    # 3. Try progressive joins from the left  —  maybe the first N args
    #    form a directory and the rest are files.
    for i in range(len(args) - 1, 0, -1):
        candidate = Path(" ".join(args[:i]))
        if candidate.is_dir():
            return candidate

    return None


ELPAC_DIRS = {
    "initial elpac",
    "initial alternate elpac",
    "summative elpac",
    "summative alternate elpac",
}

CAASPP_DIRS = {
    "california alternate assessments ela and mathematics",
    "california alternate assessments science",
    "california science test (cast)",
    "california spanish assessment (csa)",
    "smarter balanced summative assessments ela and mathematics",
}


def _is_elpac_dir(p: Path) -> bool:
    return p.name.lower() in ELPAC_DIRS


def _is_caaspp_dir(p: Path) -> bool:
    return p.name.lower() in CAASPP_DIRS


def collect_files(root: Path, filter_fn=None) -> list[Path]:
    """Gather *all_csv_v1*.txt from root and one level of subdirectories.

    filter_fn, if provided, is called with each subdirectory Path and must
    return True for that directory to be included.
    """
    found: list[Path] = []
    found.extend(root.glob("*all_csv_v1*.txt"))

    for subdir in sorted(root.iterdir()):
        if not subdir.is_dir():
            continue
        if filter_fn is not None and not filter_fn(subdir):
            continue
        found.extend(subdir.glob("*all_csv_v1*.txt"))

    return sorted(found)


def year_key(name: str, year: str) -> str:
    """Replace the year token with a placeholder to produce a pairing key."""
    return re.sub(re.escape(year), "YEAR", name)


def find_pairs(
    files: list[Path], year_a: str, year_b: str
) -> list[tuple[Path, Path, str]]:
    """
    Match files that differ only in the year token.
    Returns list of (file_a, file_b, label) sorted by label.
    """
    by_year: dict[str, dict[str, Path]] = {year_a: {}, year_b: {}}

    for f in files:
        for yr in (year_a, year_b):
            if yr in f.name:
                key = year_key(f.name, yr)
                by_year[yr][key] = f
                break

    common_keys = sorted(set(by_year[year_a]) & set(by_year[year_b]))

    if not common_keys:
        console.print(
            f"[red]No matching pairs found between {year_a} and {year_b} files.[/]"
        )
        sys.exit(1)

    pairs = []
    for key in common_keys:
        # Build a human label: strip the placeholder back out
        label = (
            key.replace("YEAR_", "").replace("_YEAR", "").replace("YEAR", "").strip("_")
        )
        # Clean up common suffixes/prefixes that are just file boilerplate
        label = re.sub(r"_all_csv_v\d+\.txt$", "", label)
        label = re.sub(r"_ca_", "_", label)
        label = re.sub(r"^ca_", "", label)
        pairs.append((by_year[year_a][key], by_year[year_b][key], label or key))

    return pairs


# ── display ───────────────────────────────────────────────────────────────────


def col_text(cols: list[str], style: str) -> Text:
    if not cols:
        return Text("(none)", style="dim italic")
    t = Text()
    for i, c in enumerate(cols):
        if i:
            t.append("\n")
        t.append(f"  {c}", style=style)
    return t


def render_pair(
    label: str,
    path_a: Path,
    path_b: Path,
    cols_a: list[str],
    cols_b: list[str],
    year_a: str,
    year_b: str,
) -> None:
    set_a, set_b = set(cols_a), set(cols_b)
    added = sorted(set_b - set_a)  # in b but not a  → new in year_b
    removed = sorted(set_a - set_b)  # in a but not b  → dropped in year_b
    common = sorted(set_a & set_b)

    # Check for reordering among shared columns
    common_order_a = [c for c in cols_a if c in set_b]
    common_order_b = [c for c in cols_b if c in set_a]
    reordered = common_order_a != common_order_b

    title = (
        f"[bold white]{label}[/]  "
        f"[dim cyan]{year_a}[/] [dim]→[/] [dim magenta]{year_b}[/]"
    )
    console.print(Rule(title))

    # File names
    console.print(
        f"  [dim]{path_a.name}[/]\n  [dim]{path_b.name}[/]",
        highlight=False,
    )
    console.print()

    # Summary row
    summary = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
    summary.add_column(justify="right", style="dim")
    summary.add_column(justify="left")
    summary.add_row("shared", f"[green]{len(common)}[/]")
    summary.add_row(
        f"added in {year_b}", f"[magenta]{len(added)}[/]" if added else "[dim]0[/]"
    )
    summary.add_row(
        f"removed in {year_b}", f"[yellow]{len(removed)}[/]" if removed else "[dim]0[/]"
    )
    summary.add_row(
        "column order changed", "[red]yes[/]" if reordered else "[dim]no[/]"
    )
    console.print(summary)

    # Side-by-side added / removed
    if added or removed:
        panels = [
            Panel(
                col_text(added, "magenta"),
                title=f"[magenta]Added in {year_b}[/]",
                border_style="magenta",
            ),
            Panel(
                col_text(removed, "yellow"),
                title=f"[yellow]Removed in {year_b}[/]",
                border_style="yellow",
            ),
        ]
        console.print(Columns(panels, equal=True))
    else:
        console.print(
            Panel(
                "[green]Column set identical — no additions or removals.[/]",
                border_style="green",
            )
        )

    # Reorder detail
    if reordered:
        console.print()
        rt = Table(
            title="[red]Column Order Changes (shared columns)[/]",
            box=box.SIMPLE_HEAD,
        )
        rt.add_column(f"{year_a} position", justify="right", style="dim cyan")
        rt.add_column("Column", style="white")
        rt.add_column(f"{year_b} position", justify="right", style="dim magenta")
        rt.add_column("Δ", justify="right")

        pos_a = {c: i + 1 for i, c in enumerate(common_order_a)}
        pos_b = {c: i + 1 for i, c in enumerate(common_order_b)}
        moved = [
            (c, pos_a[c], pos_b[c]) for c in common_order_a if pos_a[c] != pos_b[c]
        ]

        if moved:
            for c, pa, pb in moved:
                delta = pb - pa
                sign = "+" if delta > 0 else ""
                color = "red" if abs(delta) > 5 else "yellow"
                rt.add_row(str(pa), c, str(pb), f"[{color}]{sign}{delta}[/]")
            console.print(rt)
        else:
            console.print("[dim]  (shared columns in same relative order)[/]")

    console.print()


def render_summary_table(
    pairs: list[tuple[Path, Path, str]],
    all_results: list[dict],
    year_a: str,
    year_b: str,
) -> None:
    t = Table(
        title=f"[bold]Year-over-Year Summary  {year_a} → {year_b}[/]",
        box=box.ROUNDED,
        show_lines=True,
    )
    t.add_column("Assessment", style="white", no_wrap=True)
    t.add_column(f"{year_a} cols", justify="right", style="dim cyan")
    t.add_column(f"{year_b} cols", justify="right", style="dim magenta")
    t.add_column("Added", justify="right")
    t.add_column("Removed", justify="right")
    t.add_column("Reordered", justify="center")

    for r in all_results:
        added_s = f"[magenta]{r['added']}[/]" if r["added"] else "[dim]0[/]"
        removed_s = f"[yellow]{r['removed']}[/]" if r["removed"] else "[dim]0[/]"
        reorder_s = "[red]yes[/]" if r["reordered"] else "[dim]no[/]"
        t.add_row(
            r["label"],
            str(r["cols_a"]),
            str(r["cols_b"]),
            added_s,
            removed_s,
            reorder_s,
        )

    console.print(t)
    console.print()


# ── main ──────────────────────────────────────────────────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare column headers between matching year-over-year assessment files.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "files",
        nargs="*",
        help="Files or a single directory to scan. Omit to scan cwd and one level deep.",
    )
    parser.add_argument(
        "--years",
        nargs=2,
        metavar=("YEAR_A", "YEAR_B"),
        default=["2024", "2025"],
        help="Two years to compare (default: 2024 2025).",
    )
    parser.add_argument(
        "--sep",
        default="caret",
        help="Delimiter: caret (default), tab, comma, pipe, or literal character.",
    )
    parser.add_argument(
        "--no-detail",
        action="store_true",
        help="Print only the summary table, skip per-pair detail.",
    )

    assess_group = parser.add_mutually_exclusive_group()
    assess_group.add_argument(
        "--caaspp",
        action="store_true",
        help="Only scan CAASPP assessment subdirectories.",
    )
    assess_group.add_argument(
        "--elpac",
        action="store_true",
        help="Only scan ELPAC assessment subdirectories.",
    )

    args = parser.parse_args()
    sep = resolve_sep(args.sep)
    year_a, year_b = args.years

    # determine subdirectory filter
    if args.caaspp:
        filter_fn = _is_caaspp_dir
        filter_label = "[cyan]CAASPP[/]"
    elif args.elpac:
        filter_fn = _is_elpac_dir
        filter_label = "[cyan]ELPAC[/]"
    else:
        filter_fn = None
        filter_label = "[cyan]all[/]"

    # Resolve file list
    if not args.files:
        files = collect_files(Path("."), filter_fn)
        console.print(
            f"[dim]Scanning cwd + 1 level deep ({filter_label} filter)"
            f" — found {len(files)} file(s).[/]\n"
        )
    else:
        search_dir = _resolve_dir(args.files)
        if search_dir is not None:
            files = collect_files(search_dir, filter_fn)
            console.print(
                f"[dim]Scanning {search_dir} (+ 1 level deep, {filter_label} filter)"
                f" — found {len(files)} file(s).[/]\n"
            )
        else:
            if args.caaspp or args.elpac:
                console.print(
                    "[yellow]Note:[/] --caaspp/--elpac flags are ignored when explicit files are provided.\n"
                )
            files = [Path(f) for f in args.files]

    if not files:
        console.print("[red]No files found.[/]")
        sys.exit(1)

    pairs = find_pairs(files, year_a, year_b)

    console.print(
        Panel(
            f"[bold]{len(pairs)} matched pair(s)[/]  ·  "
            f"[cyan]{year_a}[/] [dim]→[/] [magenta]{year_b}[/]  ·  "
            f"separator: [cyan]{sep!r}[/]  ·  filter: {filter_label}",
            title="[bold white]Year-over-Year Column Comparison[/]",
            border_style="bright_black",
        )
    )
    console.print()

    all_results = []

    for path_a, path_b, label in pairs:
        cols_a = load_columns(path_a, sep)
        cols_b = load_columns(path_b, sep)

        set_a, set_b = set(cols_a), set(cols_b)
        added = sorted(set_b - set_a)
        removed = sorted(set_a - set_b)
        common_order_a = [c for c in cols_a if c in set_b]
        common_order_b = [c for c in cols_b if c in set_a]
        reordered = common_order_a != common_order_b

        all_results.append(
            {
                "label": label,
                "cols_a": len(cols_a),
                "cols_b": len(cols_b),
                "added": len(added),
                "removed": len(removed),
                "reordered": reordered,
            }
        )

        if not args.no_detail:
            render_pair(label, path_a, path_b, cols_a, cols_b, year_a, year_b)

    render_summary_table(pairs, all_results, year_a, year_b)


if __name__ == "__main__":
    main()
