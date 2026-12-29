"""Command-line interface for running the ETL outside FME."""
import argparse
from pathlib import Path
import sys

from .pipeline import InputError, run_pipeline, verify_reference
from .reporting import export_result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Harmonise and validate German and Romanian store master data.")
    parser.add_argument("--data-dir", type=Path, default=Path("data"), help="Input folder containing the three source files (default: data)")
    parser.add_argument("--output-dir", type=Path, default=Path("output"), help="Folder for the five deliverables (default: output)")
    parser.add_argument("--verify-reference", type=Path, help="Optional known-answer rejects CSV; compare exact ID/rule/reason counts before export")
    args = parser.parse_args(argv)
    try:
        result = run_pipeline(args.data_dir)
        if args.verify_reference:
            verify_reference(result, args.verify_reference)
        export_result(result, args.output_dir)
    except (InputError, ValueError, OSError, RuntimeError) as exc:
        print(f"ETL failed: {exc}", file=sys.stderr)
        return 1
    m = result.metrics
    print(f"Logical records: {m['logical_records']} | valid: {m['valid']} | rejected: {m['rejected']} | valid share: {m['valid_share_percent']:.1f}%")
    if args.verify_reference:
        print("Reference check: PASS (reject IDs, rules, reasons and multiplicity match)")
    print(f"Outputs: {args.output_dir.resolve()}")
    return 0
