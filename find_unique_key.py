from pathlib import Path

import pandas as pd


def normalize(name):
    """Normalize column names to lowercase without spaces/underscores for matching."""
    return "".join(name.split()).replace("_", "").lower()


# The logic we are looking for (normalized)
TARGETS = [
    "countycode",
    "districtcode",
    "schoolcode",
    "testyear",
    "studentgroupid",
    "testid",
    "grade",
]


def find_unique_key(file_path: str):
    print(f"\n--- Analyzing: {file_path} ---")

    try:
        # Read the first few rows
        df = pd.read_csv(file_path, sep="^", engine="python", nrows=5000)

        # Create a map of { normalized_name: original_name }
        col_map = {normalize(col): col for col in df.columns}

        # Find which of our targets exist in this specific file
        available_cols = [col_map[t] for t in TARGETS if t in col_map]

        if not available_cols:
            print(f"❌ Could not map any target columns. Found: {list(df.columns[:3])}")
            return

        # Test for uniqueness
        if df.duplicated(subset=available_cols).any():
            print(f"❌ Key {available_cols} is NOT unique.")
            # Try adding 'Test Type' if it exists (common in SBAC files)
            for col in df.columns:
                if col not in available_cols:
                    test_cols = available_cols + [col]
                    if not df.duplicated(subset=test_cols).any():
                        print(f"✅ Unique Key Found by adding '{col}':\n{test_cols}")
                        return
        else:
            print(f"✅ Unique Key Found:\n{available_cols}")

    except (pd.errors.ParserError, FileNotFoundError, KeyError, ValueError) as e:
        print(f"Error: {e}")


# Run against all your result files
base_path = Path(".")
for file in base_path.rglob("*all_csv*.txt"):
    find_unique_key(str(file))
