"""
Compare column headers across delimited files. Caret-seperated is the default delimiter.

Usage:
  uv run compare_cols.py                        # compare all txt files in cwd (caret-delimited)
  uv run compare_cols.py file_a.txt file_b.txt  # compare two specific files
  uv run compare_cols.py *.txt --sep tab        # explicit separator
  uv run compare_cols.py *.txt --caaspp         # only caaspp files
  uv run compare_cols.py *.txt --elpac          # only elpac files
"""

import argparse
import sys
from itertools import combinations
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


# ── helpers ──────────────────────────────────────────────────────────────────


def load_columns(path: str, sep: str) -> set[str]:
    try:
        df = pd.read_csv(path, sep=sep, nrows=0, encoding="latin-1")
        return set(df.columns)
    except FileNotFoundError:
        console.print(f"[bold red]Error:[/] file not found: {path}")
        sys.exit(1)


def resolve_sep(raw: str) -> str:
    mapping = {"caret": "^", "tab": "\t", "comma": ",", "pipe": "|"}
    return mapping.get(raw.lower(), raw)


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

    # 3. Try progressive joins from the left
    for i in range(len(args) - 1, 0, -1):
        candidate = Path(" ".join(args[:i]))
        if candidate.is_dir():
            return candidate

    return None


def short_name(path: str) -> str:
    return Path(path).name


def column_union(all_cols: dict[str, set[str]]) -> list[str]:
    union: set[str] = set()
    for cols in all_cols.values():
        union |= cols
    return sorted(union)


# ── display ──────────────────────────────────────────────────────────────────


def render_pairwise(
    file_a: str, file_b: str, cols_a: set[str], cols_b: set[str]
) -> None:
    name_a = short_name(file_a)
    name_b = short_name(file_b)

    only_a = sorted(cols_a - cols_b)
    only_b = sorted(cols_b - cols_a)
    common = sorted(cols_a & cols_b)

    title = f"[bold cyan]{name_a}[/]  [dim]vs[/]  [bold magenta]{name_b}[/]"
    console.print(Rule(title))

    # summary counts
    summary = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
    summary.add_column(justify="right", style="dim")
    summary.add_column(justify="left")
    summary.add_row("shared", f"[green]{len(common)}[/]")
    summary.add_row(f"only in {name_a}", f"[yellow]{len(only_a)}[/]")
    summary.add_row(f"only in {name_b}", f"[blue]{len(only_b)}[/]")
    console.print(summary)

    # side-by-side diff panels
    def col_list(cols: list[str], style: str) -> Text:
        if not cols:
            return Text("(none)", style="dim italic")
        t = Text()
        for i, c in enumerate(cols):
            if i:
                t.append("\n")
            t.append(f"  {c}", style=style)
        return t

    panels = [
        Panel(
            col_list(only_a, "yellow"),
            title=f"[yellow]Only in {name_a}[/]",
            border_style="yellow",
        ),
        Panel(
            col_list(only_b, "blue"),
            title=f"[blue]Only in {name_b}[/]",
            border_style="blue",
        ),
    ]
    console.print(Columns(panels, equal=True))

    if common:
        ct = Table(
            title="[green]Shared Columns[/]", box=box.SIMPLE_HEAD, show_lines=False
        )
        ct.add_column("Column", style="green")
        for c in common:
            ct.add_row(c)
        console.print(ct)

    console.print()


def render_matrix(files: list[str], all_cols: dict[str, set[str]]) -> None:
    """Shared-column count matrix across all files."""
    names = [short_name(f) for f in files]

    t = Table(
        title="[bold]Shared Column Count Matrix[/]", box=box.ROUNDED, show_lines=True
    )
    t.add_column("", style="dim")
    for n in names:
        t.add_column(n, justify="center")

    for i, fa in enumerate(files):
        row = [names[i]]
        for j, fb in enumerate(files):
            if i == j:
                row.append(f"[dim]{len(all_cols[fa])}[/]")
            else:
                shared = len(all_cols[fa] & all_cols[fb])
                total = len(all_cols[fa] | all_cols[fb])
                pct = shared / total * 100 if total else 0
                color = "green" if pct >= 75 else "yellow" if pct >= 40 else "red"
                row.append(f"[{color}]{shared}[/]")
        t.add_row(*row)

    console.print(t)
    console.print(
        "[dim]  Diagonal = total columns in that file. Off-diagonal = shared count.[/]\n"
    )


def render_universal(all_cols: dict[str, set[str]]) -> None:
    """Columns present in every file."""
    files = list(all_cols)
    universal = sorted(set.intersection(*all_cols.values()))

    if universal:
        t = Table(
            title=f"[bold green]Universal Columns[/] [dim](in all {len(files)} files)[/]",
            box=box.SIMPLE_HEAD,
        )
        t.add_column("Column", style="green")
        for c in universal:
            t.add_row(c)
        console.print(t)
    else:
        console.print(
            Panel(
                "[dim]No columns are shared across all files.[/]",
                title="Universal Columns",
            )
        )

    console.print()


def render_presence_matrix(files: list[str], all_cols: dict[str, set[str]]) -> None:
    """Full column x file presence grid."""
    all_column_names = column_union(all_cols)
    names = [short_name(f) for f in files]

    t = Table(
        title="[bold]Column Presence Matrix[/]",
        box=box.SIMPLE_HEAD,
        show_lines=False,
    )
    t.add_column("Column", style="white", no_wrap=True)
    for n in names:
        t.add_column(n, justify="center")

    for col in all_column_names:
        presence = [all_cols[f] for f in files]
        row_vals = ["[green]✓[/]" if col in p else "[dim]·[/]" for p in presence]
        has_all = all(col in p for p in presence)
        label_style = "white" if has_all else "yellow"
        t.add_row(Text(col, style=label_style), *row_vals)

    console.print(t)
    console.print()


# ── assessment directory sets ─────────────────────────────────────────────────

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


def collect_files(root: Path, filter_fn=None) -> list[str]:
    """Gather *all_csv_v1*.txt from root and one level of subdirectories.

    filter_fn, if provided, is called with each subdirectory Path and must
    return True for that directory to be included.
    """
    found: list[Path] = []

    # cwd itself
    found.extend(root.glob("*all_csv_v1*.txt"))

    # one level deep
    for subdir in sorted(root.iterdir()):
        if not subdir.is_dir():
            continue
        if filter_fn is not None and not filter_fn(subdir):
            continue
        found.extend(subdir.glob("*all_csv_v1*.txt"))

    return sorted(str(p) for p in found)


# ── main ─────────────────────────────────────────────────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare column headers across delimited files.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "files",
        nargs="*",
        help="Files or a directory to compare. Omit to scan cwd and one level deep.",
    )
    parser.add_argument(
        "--sep",
        default="caret",
        help="Delimiter: caret (default), tab, comma, pipe, or a literal character.",
    )
    parser.add_argument(
        "--no-pairwise",
        action="store_true",
        help="Skip pairwise diff sections (useful when comparing many files).",
    )
    parser.add_argument(
        "--no-presence",
        action="store_true",
        help="Skip the full column x file presence matrix.",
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

    # resolve file list
    if args.files:
        search_dir = _resolve_dir(args.files)
        if search_dir is not None:
            files = collect_files(search_dir, filter_fn)
            if not files:
                console.print(
                    f"[red]No *all_csv_v1*.txt files found under {search_dir}[/]"
                )
                sys.exit(1)
            console.print(
                f"[dim]Scanning {search_dir} (+ 1 level deep, {filter_label} filter)"
                f" — found {len(files)} file(s).[/]\n"
            )
        else:
            # explicit file list — use as-is, filter flags ignored
            if args.caaspp or args.elpac:
                console.print(
                    "[yellow]Note:[/] --caaspp/--elpac flags are ignored when explicit files are provided.\n"
                )
            files = args.files
    else:
        files = collect_files(Path("."), filter_fn)
        if not files:
            console.print(
                "[red]No *all_csv_v1*.txt files found in cwd or subdirectories.[/]"
            )
            sys.exit(1)
        console.print(
            f"[dim]Scanning cwd + 1 level deep ({filter_label} filter)"
            f" — found {len(files)} file(s).[/]\n"
        )

    if len(files) < 2:
        console.print("[red]Need at least 2 files to compare.[/]")
        sys.exit(1)

    # load all headers
    all_cols: dict[str, set[str]] = {f: load_columns(f, sep) for f in files}

    console.print(
        Panel(
            f"[bold]{len(files)} files[/]  ·  separator: [cyan]{sep!r}[/]  ·  filter: {filter_label}",
            title="[bold white]Column Comparison[/]",
            border_style="bright_black",
        )
    )
    console.print()

    render_matrix(files, all_cols)
    render_universal(all_cols)

    if not args.no_pairwise:
        for fa, fb in combinations(files, 2):
            render_pairwise(fa, fb, all_cols[fa], all_cols[fb])

    if not args.no_presence:
        render_presence_matrix(files, all_cols)


if __name__ == "__main__":
    main()
