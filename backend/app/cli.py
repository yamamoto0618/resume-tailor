"""CLI:  python -m app.cli <job-url>    or    python -m app.cli --text-file job.txt"""
import argparse
import json

from .service import generate


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?")
    ap.add_argument("--text-file")
    a = ap.parse_args()
    text = open(a.text_file, encoding="utf-8").read() if a.text_file else None
    r = generate(a.url, text, progress=lambda s: print("…", s, flush=True))
    print("PDF:", r["pdf_path"])
    print("tokens:", r["usage"])
    if r["drive"]:
        print("Google Drive (PDF):", r["drive"]["file_url"])
        print("Google Drive (folder):", r["drive"]["folder_url"])
    print(json.dumps([f'{c["level"]} {c["requirement"]}' for c in r["requirement_checks"]], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
