#!/usr/bin/env python3
import os
import json
import requests
import argparse
import threading
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from tqdm import tqdm
from urllib3.util.retry import Retry
from requests.adapters import HTTPAdapter

# ---------- Helpers ----------
def setup_session(retries=3, backoff_factor=0.3, status_forcelist=(500, 502, 503, 504), user_agent=None):
    s = requests.Session()
    retries = Retry(
        total=retries,
        backoff_factor=backoff_factor,
        status_forcelist=status_forcelist,
        allowed_methods=["GET", "POST"]
    )
    adapter = HTTPAdapter(max_retries=retries)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    headers = {}
    if user_agent:
        headers["User-Agent"] = user_agent
    s.headers.update(headers)
    return s

# ---------- 1) Trích OpenAlex IDs từ .jsonl files ----------
def extract_openalex_ids_from_dir(input_dir_path, recursive=True, max_ids=None):
    """
    Quét thư mục input_dir_path để tìm file .jsonl, parse từng dòng JSON,
    lấy value của key 'OpenAlex_ID' (nếu có) -> tách phần id cuối cùng.
    Trả về list các ID không trùng (unique order preserved).
    """
    input_dir = Path(input_dir_path)
    if not input_dir.exists() or not input_dir.is_dir():
        raise FileNotFoundError(f"Input directory not found: {input_dir_path}")

    openalex_ids = []
    seen = set()
    # tìm tất cả file .jsonl (có thể đệ quy)
    if recursive:
        jsonl_files = sorted(input_dir.rglob("*.jsonl"))
    else:
        jsonl_files = sorted(input_dir.glob("*.jsonl"))

    for file_path in jsonl_files:
        try:
            with file_path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    # check keys: accept 'OpenAlex_ID' or other variants
                    for possible_key in ("OpenAlex_ID", "openalex_id", "openalexId", "openalex", "open_alex_id"):
                        if possible_key in item and item[possible_key]:
                            raw = str(item[possible_key]).strip()
                            # If it's a URL, take the last component; else take as-is
                            work_id = raw.split("/")[-1]
                            if work_id and work_id not in seen:
                                seen.add(work_id)
                                openalex_ids.append(work_id)
                            break
                    # allow optional early stop if max_ids specified
                    if max_ids and len(openalex_ids) >= max_ids:
                        return openalex_ids
        except Exception:
            # ignore file read errors but continue
            continue

    return openalex_ids

# ---------- 2) Fetch pdf_urls for a single work_id ----------
def fetch_pdf_urls_from_api(work_id, session: requests.Session, rate_limit_ms=0, timeout=30, api_filter_template=None):
    """
    Gọi OpenAlex API để lấy works (filter có thể thay đổi).
    Trả về list các pdf_url không null.
    """
    # Default behavior: search works that cite the given work_id (same as original)
    if api_filter_template:
        api_url = api_filter_template.format(work_id=work_id)
    else:
        api_url = f"https://api.openalex.org/works?filter=cites:{work_id}&per_page=200"
    pdf_urls = []
    try:
        resp = session.get(api_url, timeout=timeout)
        print(resp.status_code)
        if resp.status_code != 200:
            # return empty, caller can log
            return {"work_id": work_id, "pdf_urls": [], "error": f"Status {resp.status_code}"}
        data = resp.json()
        for result in [i["primary_location"] for i in data.get("results", []) if i.get("primary_location")]:
            # OpenAlex sometimes nests 'best_oa_location' with url_for_pdf; check common keys
            # check direct 'pdf_url' first, then try 'open_access_pdf' keys
            if result.get("pdf_url"):
                pdf_urls.append(result["pdf_url"])
            elif result.get("open_access") and result["open_access"].get("oa_url"):
                pdf_urls.append(result["open_access"]["oa_url"])
                
        # deduplicate preserving order
        seen = set()
        uniq = []
        for u in pdf_urls:
            if u not in seen:
                seen.add(u)
                uniq.append(u)
        # rate limit per-call if requested (ms)
        if rate_limit_ms and rate_limit_ms > 0:
            time.sleep(rate_limit_ms / 1000.0)
        return {"work_id": work_id, "pdf_urls": uniq, "error": None}
    except requests.RequestException as e:
        print(e)
        return {"work_id": work_id, "pdf_urls": [], "error": str(e)}
    except Exception as e:
        print(e)
        return {"work_id": work_id, "pdf_urls": [], "error": str(e)}

# ---------- 3) Main orchestration ----------
def main():
    parser = argparse.ArgumentParser(description="Extract OpenAlex IDs from .jsonl files and fetch pdf URLs from OpenAlex API (multi-threaded).")
    parser.add_argument("--input_dir", "-i", required=True, help="Input directory containing .jsonl files")
    parser.add_argument("--output", "-o", default="output.jsonl", help="Output JSONL file path")
    parser.add_argument("--workers", "-w", type=int, default=8, help="Number of worker threads (default 8)")
    parser.add_argument("--limit", "-n", type=int, default=None, help="Max number of OpenAlex IDs to process (optional)")
    parser.add_argument("--recursive", action="store_true", help="Recursively search for .jsonl files")
    parser.add_argument("--rate_limit_ms", type=int, default=0, help="Rate limit between requests in ms (per call)")
    parser.add_argument("--timeout", type=int, default=30, help="Timeout for HTTP requests (seconds)")
    parser.add_argument("--email", type=str, default=None, help="Email to include in User-Agent header (recommended)")
    parser.add_argument("--api_filter", type=str, default=None, help="Custom API filter template, use {work_id} as placeholder. Example: 'https://api.openalex.org/works?filter=doi:{work_id}'")
    args = parser.parse_args()

    # 1) Extract IDs
    try:
        ids = extract_openalex_ids_from_dir(args.input_dir, recursive=args.recursive, max_ids=args.limit)
    except FileNotFoundError as e:
        print(f"ERROR: {e}")
        return

    if not ids:
        print("No OpenAlex IDs found. Exiting.")
        return

    if args.limit:
        ids = ids[:args.limit]

    print(f"Found {len(ids)} unique OpenAlex IDs. Starting API fetch with {args.workers} workers...")

    # session + headers + retry
    user_agent = None
    if args.email:
        user_agent = f"mailto:{args.email} (OpenAlex-fetch-script)"
    session = setup_session(user_agent=user_agent)

    output_path = Path(args.output)
    # ensure parent exists
    if output_path.parent and not output_path.parent.exists():
        output_path.parent.mkdir(parents=True, exist_ok=True)

    # Lock for thread-safe file writes
    write_lock = threading.Lock()

    # Write header or just append lines; we will append JSONL lines
    with ThreadPoolExecutor(max_workers=args.workers) as exe:
        futures = {}
        for work_id in ids:
            fut = exe.submit(fetch_pdf_urls_from_api, work_id, session, args.rate_limit_ms, args.timeout, args.api_filter)
            futures[fut] = work_id

        # Use tqdm for progress
        with open(output_path, "w", encoding="utf-8") as fout:
            for fut in tqdm(as_completed(futures), total=len(futures), desc="Fetching OpenAlex"):
                work_id = futures[fut]
                try:
                    res = fut.result()
                except Exception as e:
                    res = {"work_id": work_id, "pdf_urls": [], "error": f"Worker error: {e}"}
                # Write only if have pdf_urls or optionally always write (here we write only when found or if error)
                # To write everything, remove condition and always dump res
                if res.get("pdf_urls"):
                    out_obj = {"openalex_id": res["work_id"], "pdf_urls": res["pdf_urls"]}
                    with write_lock:
                        fout.write(json.dumps(out_obj, ensure_ascii=False) + "\n")
                elif res.get("error"):
                    # optional: log errors to a separate file or stdout
                    print(f"[ERROR] {res['work_id']}: {res['error']}")
                # otherwise silent if no pdfs and no error

    print(f"Done. Results saved to {output_path.resolve()}")

if __name__ == "__main__":
    main()
