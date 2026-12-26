"""
CLI utility to download and efficiently preprocess the official
UCI ElectricityLoadDiagrams2011-2014 dataset into SQLite.

Usage:
    py import_dataset.py
    py import_dataset.py --clients MT_001,MT_002,MT_003 --keep-zip
"""

import argparse
import os

from app import create_app
from utils.dataset_loader import (
    DEFAULT_UCI_CLIENTS,
    download_uci_dataset,
    ingest_uci_zip,
)


def main():
    parser = argparse.ArgumentParser(
        description="Download & ingest UCI ElectricityLoadDiagrams2011-2014 into SQLite."
    )
    parser.add_argument(
        "--clients",
        type=str,
        default=",".join(DEFAULT_UCI_CLIENTS),
        help="Comma-separated meter IDs to import (e.g. MT_001,MT_002,MT_003)",
    )
    parser.add_argument(
        "--zip-path",
        type=str,
        default="",
        help="Optional path to an already-downloaded LD2011_2014.txt.zip archive",
    )
    parser.add_argument(
        "--keep-zip",
        action="store_true",
        help="Keep the downloaded raw ZIP file on disk after ingestion",
    )
    args = parser.parse_args()

    selected = [c.strip().upper() for c in args.clients.split(",") if c.strip()]
    raw_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "raw")

    if args.zip_path:
        zip_path = args.zip_path
    else:
        zip_path = download_uci_dataset(raw_dir, progress_cb=print)

    app = create_app()
    with app.app_context():
        result = ingest_uci_zip(
            zip_path,
            selected_clients=selected,
            skip_zero_leading_days=True,
            progress_cb=print,
        )
        print("\n=== Import Summary ===")
        print(f"15-min rows processed : {result['rows_processed']:,}")
        print(f"Rows skipped          : {result['rows_skipped']:,}")
        print(f"Clients imported ({len(result['clients_imported'])}): {', '.join(result['clients_imported'])}")

    if not args.zip_path and not args.keep_zip and os.path.exists(zip_path):
        os.remove(zip_path)
        print(f"Removed temporary raw archive to save disk space: {zip_path}")


if __name__ == "__main__":
    main()
