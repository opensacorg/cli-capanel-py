"""
Python script to load CA assessment data into Postgres 16.
Uses psycopg3 and type hints compatible with modern Python 3/mypy.

CSA note: 2024 and earlier CSA files use an incompatible schema (Range 1/2/3
terminology, no domain/composite breakdown). Those files are intentionally
skipped — only CSA 2025+ is loaded into csaResults.
"""

import csv
import glob
import os
import re
import uuid
from typing import Any

import psycopg
from psycopg import sql


def load_env() -> None:
    if os.path.exists(".env"):
        with open(".env", "r", encoding="utf-8") as f:
            for line in f:
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.strip().split("=", 1)
                    os.environ[k] = v.strip("\"'")


def normalize(text: str) -> str:
    """Normalize string to alphanumeric lowercase for robust matching."""
    return "".join(re.findall(r"[a-zA-Z0-9]+", text)).lower()


def pad_numeric_id(val: str | None, length: int) -> str | None:
    """Pad string with leading zeros if it's numeric and shorter than length."""
    if val is None:
        return None
    s = val.strip()
    if s.isdigit() and len(s) < length:
        return s.zfill(length)
    return s


def extract_year(filepath: str) -> int | None:
    """Extract the 4-digit year from a filename like sb_ca2024_all_csv_v1.txt."""
    match = re.search(r"ca(\d{4})_", os.path.basename(filepath).lower())
    return int(match.group(1)) if match else None


def get_actual_table_name(conn: psycopg.Connection[Any], table_name: str) -> str | None:
    """Resolve the actual table name as stored in pg_class (preserves case)."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT relname FROM pg_class WHERE relkind = 'r' AND lower(relname) = lower(%s)",
            (table_name,),
        )
        row = cur.fetchone()
        return str(row[0]) if row else None


def process_file(
    conn: psycopg.Connection[Any], file_path: str, table_name: str
) -> None:
    # Resolve the real table name as Postgres stored it
    actual_table = get_actual_table_name(conn, table_name)
    if actual_table is None:
        print(f"Skipping {file_path}: table '{table_name}' not found in database.")
        return

    print(f"Loading {file_path} into {actual_table}...")

    with open(file_path, "r", encoding="utf-8-sig", errors="replace") as f:
        reader = csv.reader(f, delimiter="^")
        headers: list[str] | None = next(reader, None)
        if not headers:
            print("Empty file or no headers.")
            return

        # Fetch actual column names from pg_attribute
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT attname
                FROM pg_attribute
                JOIN pg_class ON pg_attribute.attrelid = pg_class.oid
                WHERE pg_class.relname = %s
                  AND pg_attribute.attnum > 0
                  AND NOT pg_attribute.attisdropped
                """,
                (actual_table,),
            )
            rows = cur.fetchall()

        db_cols = [str(r[0]) for r in rows]
        # Map normalized -> actual stored name
        valid_cols_map: dict[str, str] = {normalize(c): c for c in db_cols}

        if not valid_cols_map:
            print(f"Skipping {file_path}: could not read columns for '{actual_table}'.")
            return

        header_map = {normalize(h): i for i, h in enumerate(headers)}
        load_cols: list[str] = []
        load_idx: list[int] = []
        for i, h in enumerate(headers):
            norm_h = normalize(h)
            if norm_h in valid_cols_map:
                col_name = valid_cols_map[norm_h]
                if col_name not in load_cols:  # Avoid duplicates
                    load_cols.append(col_name)
                    load_idx.append(i)

        # Handle 'id' column if it exists in DB but not in file
        gen_uuid = False
        if "id" in valid_cols_map and "id" not in [c.lower() for c in load_cols]:
            load_cols.append(valid_cols_map["id"])
            gen_uuid = True

        # Synthesis/Indices for entities specific logic
        c_idx: int | None = header_map.get(normalize("County Code"))
        d_idx: int | None = header_map.get(normalize("District Code"))
        s_idx: int | None = header_map.get(normalize("School Code"))

        # Synthesize cds_code for entities if missing but components exist
        if actual_table.lower() == "entities" and "cds_code" not in [
            c.lower() for c in load_cols
        ]:
            if c_idx is not None and d_idx is not None and s_idx is not None:
                load_cols.append("cds_code")
            else:
                c_idx = d_idx = s_idx = None
        elif actual_table.lower() != "entities":
            c_idx = d_idx = s_idx = None

        if not load_cols:
            print(f"Skipping {file_path}: no matching columns found.")
            return

        print(f"  Matched {len(load_cols)} columns (Generating UUIDs: {gen_uuid})")

        # Lookup tables need ON CONFLICT DO NOTHING
        has_pk = actual_table.lower() in (
            "entities",
            "caaspp_tests",
            "elpac_tests",
            "caaspp_student_groups",
            "elpac_student_groups",
        )

        with conn.cursor() as cur:
            if has_pk:
                placeholders = sql.SQL(", ").join(sql.Placeholder() * len(load_cols))
                insert_query = sql.SQL(
                    "INSERT INTO {} ({}) VALUES ({}) ON CONFLICT DO NOTHING"
                ).format(
                    sql.Identifier(actual_table),
                    sql.SQL(", ").join(sql.Identifier(c) for c in load_cols),
                    placeholders,
                )

                rows_to_insert: list[list[Any]] = []
                for row in reader:
                    row_data: list[Any] = []
                    for i_lc, idx in enumerate(load_idx):
                        if idx < len(row):
                            val = row[idx].strip()
                            # Auto-padding logic
                            c_name = load_cols[i_lc].lower()
                            if c_name in ("student_group_id", "demographic_id"):
                                val = str(pad_numeric_id(val, 3) or "")
                            elif c_name == "cds_code":
                                val = str(pad_numeric_id(val, 14) or "")

                            row_data.append(None if val in ("", "*") else val)
                        else:
                            row_data.append(None)

                    # Synthesis or check cds_code
                    if actual_table.lower() == "entities":
                        # If we are synthesizing (cds_code was not in load_idx)
                        if (
                            c_idx is not None
                            and d_idx is not None
                            and s_idx is not None
                        ):
                            val_c = row[c_idx].strip() if c_idx < len(row) else ""
                            val_d = row[d_idx].strip() if d_idx < len(row) else ""
                            val_s = row[s_idx].strip() if s_idx < len(row) else ""
                            if not val_c and not val_d and not val_s:
                                row_data.append("00000000000000")
                            else:
                                # Pad synthesized components
                                row_data.append(
                                    f"{val_c.zfill(2)}{val_d.zfill(5)}{val_s.zfill(7)}"
                                )
                        else:
                            # If cds_code was already in load_cols, ensure it's not null for state
                            try:
                                cds_pos = [c.lower() for c in load_cols].index(
                                    "cds_code"
                                )
                                if row_data[cds_pos] is None:
                                    # Fallback to check components if they exist even if we didn't synthesize
                                    c_idx_f = header_map.get(normalize("County Code"))
                                    d_idx_f = header_map.get(normalize("District Code"))
                                    s_idx_f = header_map.get(normalize("School Code"))
                                    if (
                                        c_idx_f is not None
                                        and d_idx_f is not None
                                        and s_idx_f is not None
                                    ):
                                        val_c = (
                                            row[c_idx_f].strip()
                                            if c_idx_f < len(row)
                                            else ""
                                        )
                                        val_d = (
                                            row[d_idx_f].strip()
                                            if d_idx_f < len(row)
                                            else ""
                                        )
                                        val_s = (
                                            row[s_idx_f].strip()
                                            if s_idx_f < len(row)
                                            else ""
                                        )
                                        if not val_c and not val_d and not val_s:
                                            row_data[cds_pos] = "00000000000000"
                            except ValueError, IndexError:
                                pass

                    if gen_uuid:
                        row_data.append(str(uuid.uuid4()))

                    if any(x is not None for x in row_data):
                        rows_to_insert.append(row_data)

                if rows_to_insert:
                    cur.executemany(insert_query, rows_to_insert)
                    print(f"  Inserted {len(rows_to_insert)} rows.")
            else:
                copy_query = sql.SQL("COPY {} ({}) FROM STDIN").format(
                    sql.Identifier(actual_table),
                    sql.SQL(", ").join(sql.Identifier(c) for c in load_cols),
                )
                row_count = 0
                with cur.copy(copy_query) as copy_op:
                    for row in reader:
                        row_data_copy: list[Any] = []
                        for i_lc, idx in enumerate(load_idx):
                            if idx < len(row):
                                val = row[idx].strip()
                                # Auto-padding logic
                                c_name = load_cols[i_lc].lower()
                                if c_name in ("student_group_id", "demographic_id"):
                                    val = str(pad_numeric_id(val, 3) or "")
                                elif c_name == "cds_code":
                                    val = str(pad_numeric_id(val, 14) or "")

                                row_data_copy.append(None if val in ("", "*") else val)
                            else:
                                row_data_copy.append(None)

                        # Logic check for entities
                        if actual_table.lower() == "entities":
                            if (
                                c_idx is not None
                                and d_idx is not None
                                and s_idx is not None
                            ):
                                val_c = row[c_idx].strip() if c_idx < len(row) else ""
                                val_d = row[d_idx].strip() if d_idx < len(row) else ""
                                val_s = row[s_idx].strip() if s_idx < len(row) else ""
                                if not val_c and not val_d and not val_s:
                                    row_data_copy.append("00000000000000")
                                else:
                                    # Pad synthesized components
                                    row_data_copy.append(
                                        f"{val_c.zfill(2)}{val_d.zfill(5)}{val_s.zfill(7)}"
                                    )
                            else:
                                # ... existing cds_code check ...
                                try:
                                    cds_pos = [c.lower() for c in load_cols].index(
                                        "cds_code"
                                    )
                                    if row_data_copy[cds_pos] is None:
                                        c_idx_f = header_map.get(
                                            normalize("County Code")
                                        )
                                        d_idx_f = header_map.get(
                                            normalize("District Code")
                                        )
                                        s_idx_f = header_map.get(
                                            normalize("School Code")
                                        )
                                        if (
                                            c_idx_f is not None
                                            and d_idx_f is not None
                                            and s_idx_f is not None
                                        ):
                                            val_c = (
                                                row[c_idx_f].strip()
                                                if c_idx_f < len(row)
                                                else ""
                                            )
                                            val_d = (
                                                row[d_idx_f].strip()
                                                if d_idx_f < len(row)
                                                else ""
                                            )
                                            val_s = (
                                                row[s_idx_f].strip()
                                                if s_idx_f < len(row)
                                                else ""
                                            )
                                            if not val_c and not val_d and not val_s:
                                                row_data_copy[cds_pos] = (
                                                    "00000000000000"
                                                )
                                except ValueError, IndexError:
                                    pass

                        if gen_uuid:
                            row_data_copy.append(str(uuid.uuid4()))

                        if any(x is not None for x in row_data_copy):
                            copy_op.write_row(row_data_copy)
                            row_count += 1

                print(f"  Copied {row_count} rows.")

        conn.commit()
    print(f"Finished {file_path}.")


def main() -> None:
    load_env()
    conn_str = " ".join(
        [
            f"host={os.environ.get('POSTGRES_SERVER', 'localhost')}",
            f"port={os.environ.get('POSTGRES_PORT', '5432')}",
            f"dbname={os.environ.get('POSTGRES_DB', '')}",
            f"user={os.environ.get('POSTGRES_USER', '')}",
            f"password={os.environ.get('POSTGRES_PASSWORD', '')}",
        ]
    )

    with psycopg.connect(conn_str) as conn:
        # Load Lookup tables
        if os.path.exists("Tests_caaspp.txt"):
            process_file(conn, "Tests_caaspp.txt", "caaspp_tests")
        if os.path.exists("Tests_elpac.txt"):
            process_file(conn, "Tests_elpac.txt", "elpac_tests")

        if os.path.exists("StudentGroups_caaspp.txt"):
            process_file(conn, "StudentGroups_caaspp.txt", "caaspp_student_groups")
        if os.path.exists("StudentGroups_elpac.txt"):
            process_file(conn, "StudentGroups_elpac.txt", "elpac_student_groups")

        for filepath in glob.glob("**/*entities_csv*.txt", recursive=True):
            process_file(conn, filepath, "entities")

        for filepath in glob.glob(
            "**/*_ca[0-9][0-9][0-9][0-9]_all_*.txt", recursive=True
        ):
            basename = os.path.basename(filepath).lower()
            year = extract_year(filepath)

            if "caa_" in basename:
                process_file(conn, filepath, "caa_results")
            elif "caas_" in basename:
                process_file(conn, filepath, "caas_results")
            elif "cast_" in basename:
                process_file(conn, filepath, "cast_results")
            elif "csa_" in basename:
                if year is None or year < 2025:
                    print(
                        f"Skipping {os.path.basename(filepath)}: CSA schema changed in 2025, only 2025+ is loaded."
                    )
                    continue
                process_file(conn, filepath, "csa_results")
            elif "sb_" in basename:
                process_file(conn, filepath, "sb_results")

        for filepath in glob.glob(
            "**/*_elpac[0-9][0-9][0-9][0-9]_all_*.txt", recursive=True
        ):
            basename = os.path.basename(filepath).lower()
            if "altia_elpac" in basename:
                process_file(conn, filepath, "altia_elpac_results")
            elif "ia_elpac" in basename:
                process_file(conn, filepath, "ia_elpac_results")
            elif "altsa_elpac" in basename:
                process_file(conn, filepath, "altsa_elpac_results")
            elif "sa_elpac" in basename:
                process_file(conn, filepath, "sa_elpac_results")


if __name__ == "__main__":
    main()
