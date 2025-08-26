#!/usr/bin/env python3
"""
grobid_extract_from_json_mp.py

Usage examples:
    python grobid_extract_from_json_mp.py --input /mnt/data/out.jsonl --output results.json --workers 4 --grobid_url http://localhost:8070

This script reads a JSON or JSONL file, extracts PDF URLs/paths from each record,
sends each PDF to Grobid to get TEI, parses citation contexts, and saves results as JSON.
"""
import argparse
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import List, Dict, Any
import traceback
from tqdm import tqdm

# IMPORTS USED IN WORKER
# Note: requests, lxml, nltk imported inside worker to avoid unnecessary overhead in main process
# and to ensure each worker can download nltk data if missing.

# ----------------------------- Worker functions -----------------------------
def ensure_punkt_tab():
    """Ensure NLTK punkt_tab tokenizer is available in worker process."""
    try:
        import nltk
        nltk.data.find("tokenizers/punkt_tab")
    except Exception:
        # Attempt to download (will be quiet if already present)
        try:
            import nltk
            nltk.download("punkt_tab", quiet=True)
        except Exception:
            # if download fails, we'll still attempt to continue and will likely error on tokenization
            pass

def process_pdf_and_extract(args_tuple):
    """
    Worker function run in a separate process.

    args_tuple: (pdf_ref, pdf_url_or_path, grobid_url, author, year, timeout)
    Returns dict with keys:
      - source: pdf_ref (information linking to original record)
      - pdf: pdf_url_or_path
      - contexts: list of sentences (may be empty)
      - error: None or string
    """
    pdf_ref, pdf_path, grobid_url, author, year, timeout = args_tuple
    result = []
    try:
        # imports inside worker
        import requests
        from lxml import etree
        from nltk.tokenize import sent_tokenize
        # import nltk
        # nltk_data_path = "./nltk_data"  # thư mục local trong project
        # nltk.data.path.append(nltk_data_path)

        # try:
        #     nltk.data.find("tokenizers/punkt_tab")
        # except LookupError:
        #     nltk.download("punkt_tab", download_dir=nltk_data_path, quiet=True)
        import spacy

        nlp = spacy.load("en_core_web_sm")


        # prepare file bytes or file handle
        files = None
        if str(pdf_path).startswith(("http://", "https://")):
            r = requests.get(pdf_path, headers={"User-Agent": "Mozilla/5.0"}, timeout=timeout)
            r.raise_for_status()
            pdf_content = r.content
            filename = os.path.basename(pdf_path.split("?")[0]) or "paper.pdf"
            files = {"input": (filename, pdf_content, "application/pdf")}
        else:
            if not os.path.exists(pdf_path):
                raise FileNotFoundError(f"Local PDF not found: {pdf_path}")
            fobj = open(pdf_path, "rb")
            files = {"input": fobj}

        # call grobid
        data = {"consolidate_citations": "1"}
        url = f"{grobid_url.rstrip('/')}/api/processFulltextDocument"
        try:
            resp = requests.post(url, files=files, data=data, timeout=timeout)
            if resp.status_code != 200:
                raise Exception(f"Grobid returned status {resp.status_code}: {resp.text[:500]}")
            tei_xml = resp.text
        finally:
            # close file handle if opened
            if files and "input" in files:
                inp = files["input"]
                if hasattr(inp, "close"):
                    try:
                        inp.close()
                    except Exception:
                        pass

        # parse TEI and extract paragraphs with bibr refs
        try:
            tree = etree.fromstring(tei_xml.encode("utf-8") if isinstance(tei_xml, str) else tei_xml)
        except Exception as e:
            raise Exception("Failed to parse TEI XML: " + str(e))
        ns = {"tei": "http://www.tei-c.org/ns/1.0"}
        refs = tree.xpath('//tei:text//tei:ref[@type="bibr"]', namespaces=ns)
        bibl_map = {}
        for b in tree.xpath('//tei:biblStruct', namespaces=ns):
            xml_id_key = '{http://www.w3.org/XML/1998/namespace}id'
            xml_id_value = b.get(xml_id_key)
            bibl_map[xml_id_value] = b
        # print(bibl_map)
        for ref in refs:
            contexts = []
            ref_data =  {"source": pdf_ref, "pdf": pdf_path, "contexts": [], "error": None, "target_pdf": None}
            paragraph_text = "".join(ref.getparent().itertext())
            sentences = [sent.text for sent in nlp(paragraph_text).sents]
            ref_text = "".join(ref.itertext()) 
            for sent_idx, sent in enumerate(sentences):
                if ref_text in sent:
                    if sent_idx > 0:
                        contexts.append(sentences[sent_idx - 1].strip())
                    else:
                        contexts.append("")
                    contexts.append(sent.strip())
                    if sent_idx < len(sentences) - 1:
                        contexts.append(sentences[sent_idx + 1].strip())
                    else:
                        contexts.append("")
                    break 
                previous_sentence = sent
            target_id = ref.attrib.get("target", "").lstrip("#")
            bibl = bibl_map.get(target_id)
            if bibl is not None:
                # ví dụ lấy title và author
                title_el = bibl.find(".//tei:title", namespaces=ns)
                title = title_el.text if title_el is not None else ""
                ref_data["target_pdf"] = title
            ref_data["contexts"] = contexts
            result.append(ref_data)
    except Exception as e:
        result.append({"source": pdf_ref, "pdf": pdf_path, "contexts": [], "error": str(e), "target_pdf": None})
    return result

# ----------------------------- Input parsing helpers -----------------------------
def load_input_records(input_path: str) -> List[Dict[str, Any]]:
    """
    Load JSON or JSONL input:
     - If file extension is .jsonl or .ndjson, read line by line (each line is a JSON object).
     - If file extension is .json, parse whole file (should be a list or dict).
    Returns list of dicts (records).
    """
    p = Path(input_path)
    if not p.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")
    records = []
    suffix = p.suffix.lower()
    if suffix in [".jsonl", ".ndjson", ".txt"]:
        with p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        records.append(obj)
                except json.JSONDecodeError:
                    # ignore invalid lines
                    continue
    elif suffix == ".json":
        with p.open("r", encoding="utf-8") as fh:
            obj = json.load(fh)
            if isinstance(obj, list):
                for item in obj:
                    if isinstance(item, dict):
                        records.append(item)
            elif isinstance(obj, dict):
                # if top-level dict, wrap it
                records.append(obj)
    else:
        # fallback: try reading as jsonl anyway
        with p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        records.append(obj)
                except json.JSONDecodeError:
                    continue
    return records

def extract_pdf_entries_from_records(records: List[Dict[str, Any]], max_items: int = None) -> List[tuple]:
    """
    From each input record, extract zero or more pdf entries.
    Returns list of tuples (pdf_ref, pdf_url_or_path) where pdf_ref helps trace back to original record:
      - pdf_ref can be {'record_index': i, 'record': <maybe small preview or id>}
    """
    entries = []
    for idx, rec in enumerate(records):
        # Try common keys:
        candidates = []
        if isinstance(rec, dict):
            # if record contains 'pdf_urls' as list
            if rec.get("pdf_urls") and isinstance(rec.get("pdf_urls"), list):
                candidates.extend(rec.get("pdf_urls"))
            # direct single URL
            for k in ("pdf_url", "url", "input", "pdf", "link"):
                if rec.get(k):
                    # if value is list treat each element, else single
                    v = rec.get(k)
                    if isinstance(v, list):
                        candidates.extend(v)
                    else:
                        candidates.append(v)
        # normalize and filter
        for c in candidates:
            if not c:
                continue
            c_str = str(c).strip()
            if not c_str:
                continue
            entries.append(({"openalex_id": rec.get("openalex_id")}, c_str))
            if max_items and len(entries) >= max_items:
                return entries
    return entries

# ----------------------------- CLI + Orchestration -----------------------------
def main():
    parser = argparse.ArgumentParser(description="Batch Grobid citation-context extraction from JSON/JSONL input (multiprocess).")
    parser.add_argument("--input", "-i", required=True, help="Input JSON or JSONL file path")
    parser.add_argument("--output", "-o", required=True, help="Output JSON file path (array of results)")
    parser.add_argument("--grobid_url", default="http://localhost:8070", help="Grobid base URL")
    parser.add_argument("--author", help="Author string filter (optional)")
    parser.add_argument("--year", help="Year string filter (optional)")
    parser.add_argument("--workers", "-w", type=int, default=None, help="Number of worker processes (default: CPU count)")
    parser.add_argument("--timeout", type=int, default=120, help="HTTP request timeout in seconds")
    parser.add_argument("--max_items", type=int, default=None, help="Maximum number of PDF entries to process (optional)")
    args = parser.parse_args()
    import nltk
    
    # ensure tokenizer
    try:
        nltk.data.find("tokenizers/punkt_tab")
    except LookupError:
        try:
            nltk.download("punkt_tab", quiet=True)
        except Exception:
            pass
    try:
        records = load_input_records(args.input)
    except Exception as e:
        print(f"Failed to load input: {e}", file=sys.stderr)
        sys.exit(1)

    entries = extract_pdf_entries_from_records(records, max_items=args.max_items)
    if not entries:
        print("No PDF entries found in input file.", file=sys.stderr)
        sys.exit(0)

    print(f"Discovered {len(entries)} PDF entries to process. Using Grobid at {args.grobid_url}")
    tasks = []
    for pdf_ref, pdf_path in entries[:5000]:
        tasks.append((pdf_ref, pdf_path, args.grobid_url, args.author, args.year, args.timeout))

    results = []
    # Use ProcessPoolExecutor for multi-process
    max_workers = args.workers
    from multiprocessing import cpu_count
    if max_workers is None:
        max_workers = min(32, (cpu_count() or 1))
    try:
        with ProcessPoolExecutor(max_workers=max_workers) as exe:
            futures = {exe.submit(process_pdf_and_extract, t): t for t in tasks}
            for fut in tqdm(as_completed(futures), total=len(futures), desc="Processing PDFs"):
                try:
                    res = fut.result()
                except Exception as e:
                    # This should be rare because worker captures exceptions, but just in case:
                    task_t = futures.get(fut)
                    res = [{"source": (task_t[0] if task_t else None), "pdf": (task_t[1] if task_t else None),
                           "contexts": [], "error": f"Worker crashed: {e}\n{traceback.format_exc()}"}]
                results = results + res
    except KeyboardInterrupt:
        print("Interrupted by user. Exiting.", file=sys.stderr)
        sys.exit(1)

    # Save results as JSON array
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with out_path.open("w", encoding="utf-8") as fh:
            json.dump(results, fh, ensure_ascii=False, indent=2)
        print(f"Saved {len(results)} result objects to {out_path.resolve()}")
    except Exception as e:
        print(f"Failed to save output: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
