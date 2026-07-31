"""Export the application-required assessment families without database access."""

import csv
import json
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT = Path.home() / "Downloads" / "capanel-assessment-handoff-20260729-3f7b"
FAMILIES = {
    "sb": (
        "Smarter Balanced Summative Assessments ELA and Mathematics",
        "sb_ca*_all_csv_*.txt",
    ),
    "cast": ("California Science Test (CAST)", "cast_ca*_all_csv_*.txt"),
    "ia_elpac": ("Initial ELPAC", "ia_elpac*_all_csv_*.txt"),
}


def cds_code(row: dict[str, str]) -> str:
    """Create a CDS code from source components, including aggregate rows."""

    def component(name: str, width: int) -> str:
        value = row.get(name, row.get(name.replace(" ", ""), "")).strip()
        if value and not value.isdigit():
            raise ValueError(f"{name} is not numeric: {value!r}")
        return value.zfill(width) if value else "0" * width

    return "".join(
        (
            component("County Code", 2),
            component("District Code", 5),
            component("School Code", 7),
        )
    )


def source_files(directory: str, pattern: str) -> Iterable[Path]:
    return sorted((ROOT / directory).glob(pattern))


def export_family(name: str, directory: str, pattern: str) -> dict[str, int]:
    destination = OUTPUT / f"{name}.csv"
    temporary = destination.with_suffix(".csv.part")
    temporary.unlink(missing_ok=True)
    rows = 0
    files = 0
    header: list[str] | None = None
    with temporary.open("w", newline="", encoding="utf-8") as target:
        writer: csv.DictWriter | None = None
        for source in source_files(directory, pattern):
            with source.open(newline="", encoding="utf-8-sig", errors="replace") as raw:
                reader = csv.DictReader(raw, delimiter="^")
                if reader.fieldnames is None:
                    continue
                if header is None:
                    header = [*reader.fieldnames, "cds_code"]
                    writer = csv.DictWriter(target, fieldnames=header)
                    writer.writeheader()
                elif reader.fieldnames != header[:-1]:
                    raise ValueError(f"Schema mismatch in {source}")
                assert writer is not None
                for row in reader:
                    row["cds_code"] = cds_code(row)
                    writer.writerow({column: row.get(column, "") for column in header})
                    rows += 1
            files += 1
    temporary.replace(destination)
    return {"files": files, "rows": rows}


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    manifest = {"schema_version": 1, "families": {}}
    for name, (directory, pattern) in FAMILIES.items():
        manifest["families"][name] = export_family(name, directory, pattern)
    manifest_path = OUTPUT / "manifest.json"
    manifest_temporary = manifest_path.with_suffix(".json.part")
    manifest_temporary.write_text(json.dumps(manifest, indent=2) + "\n")
    manifest_temporary.replace(manifest_path)


if __name__ == "__main__":
    main()
