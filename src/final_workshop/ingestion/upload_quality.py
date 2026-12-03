"""Compatibility entry point; quality tools live in ingestion_quality."""
from final_workshop.ingestion.ingestion_quality.upload_quality import *  # noqa: F403
from final_workshop.ingestion.ingestion_quality.upload_quality import main

if __name__ == "__main__":
    raise SystemExit(main())
