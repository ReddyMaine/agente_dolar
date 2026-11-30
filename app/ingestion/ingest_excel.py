from pathlib import Path
import sys
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from database.supabase import db
from ingestion.lead_processor import process_and_save_lead

UPLOADS_DIR = BASE_DIR / "uploads"


def ingest_excel_file(excel_path: Path, force: bool = False) -> dict:
    filename = excel_path.name
    if not force and db.is_file_processed(filename):
        return {
            "filename": filename,
            "skipped_file": True,
            "total": 0,
            "inserted": 0,
            "duplicates": 0,
            "relevant": 0,
        }

    if excel_path.suffix.lower() == ".csv":
        df = pd.read_csv(excel_path)
    else:
        df = pd.read_excel(excel_path)

    settings = db.get_settings()
    inserted = 0
    duplicates = 0
    relevant = 0

    for _, row in df.iterrows():
        res = process_and_save_lead(row.to_dict(), source=f"excel:{filename}", settings=settings)
        if res.get("inserted"):
            inserted += 1
        else:
            duplicates += 1
        if res.get("relevant"):
            relevant += 1

    db.mark_file_processed(filename, len(df), inserted)
    return {
        "filename": filename,
        "skipped_file": False,
        "total": len(df),
        "inserted": inserted,
        "duplicates": duplicates,
        "relevant": relevant,
    }


def ingest_all_pending_uploads(force: bool = False) -> dict:
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted(
        list(UPLOADS_DIR.glob("*.xlsx")) + list(UPLOADS_DIR.glob("*.csv"))
    )

    summary = {
        "files_processed": 0,
        "total_rows": 0,
        "inserted": 0,
        "duplicates": 0,
        "relevant": 0,
        "details": [],
    }

    for f in files:
        if f.name.startswith("~$"):
            continue
        res = ingest_excel_file(f, force=force)
        if not res["skipped_file"]:
            summary["files_processed"] += 1
            summary["total_rows"] += res["total"]
            summary["inserted"] += res["inserted"]
            summary["duplicates"] += res["duplicates"]
            summary["relevant"] += res["relevant"]
            summary["details"].append(res)

    return summary


if __name__ == "__main__":
    result = ingest_all_pending_uploads(force=False)
    print("================================")
    print("IMPORTAÇÃO AUTOMÁTICA FINALIZADA")
    print("================================")
    print(f"Arquivos processados: {result['files_processed']}")
    print(f"Linhas lidas:         {result['total_rows']}")
    print(f"Leads inseridos:      {result['inserted']}")
    print(f"Duplicados/Ignorados: {result['duplicates']}")
    print(f"Leads relevantes:     {result['relevant']}")
