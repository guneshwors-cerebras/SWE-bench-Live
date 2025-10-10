import requests
import json
import time
import itertools
import threading
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import deque

# Thread-safe file writing
write_lock = threading.Lock()


def make_headers(token):
    return {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
    }


def fetch_pr_comments(repo, pr_number, headers):
    """Fetch PR review comments from GitHub API."""
    url = f"https://api.github.com/repos/{repo}/pulls/{pr_number}/comments"

    try:
        resp = requests.get(url, headers=headers, timeout=15)

        if resp.status_code == 200:
            return resp.json()
        elif resp.status_code == 403:
            # Rate limit, will be handled by caller
            return None
        else:
            print(f"⚠️ Failed to fetch comments for {repo}#{pr_number}: {resp.status_code}")
            return []

    except Exception as e:
        print(f"⚠️ Error fetching comments for {repo}#{pr_number}: {e}")
        return []


def fetch_pr_info(record, token_cycle):
    """Fetch PR info and review comments from GitHub API and merge into record."""
    repo = record["repo"]
    pr_number = record["pull_number"]
    pr_url = f"https://api.github.com/repos/{repo}/pulls/{pr_number}"

    for attempt in range(5):  # retry up to 5 times
        token = next(token_cycle)
        headers = make_headers(token)

        try:
            # Fetch PR info
            resp = requests.get(pr_url, headers=headers, timeout=15)

            # Handle rate limiting
            if resp.status_code == 403 and "X-RateLimit-Remaining" in resp.headers:
                remaining = resp.headers.get("X-RateLimit-Remaining")
                reset = resp.headers.get("X-RateLimit-Reset")
                wait_time = int(reset) - int(time.time()) + 5 if reset else 60
                print(f"⏳ Rate limited on token, waiting {wait_time}s")
                time.sleep(max(wait_time, 5))
                continue

            # Success - fetch both PR data and comments
            if resp.status_code == 200:
                record["github_pr"] = resp.json()

                # Fetch review comments using same token
                comments = fetch_pr_comments(repo, pr_number, headers)
                if comments is None:  # Rate limited on comments request
                    # Wait and retry the whole thing
                    time.sleep(5)
                    continue

                record["review_comments"] = comments
                return record

            # Other errors - log warning and skip this record
            print(f"⚠️ Failed to fetch PR {repo}#{pr_number}: HTTP {resp.status_code} - {resp.text[:200]}")
            return None  # Skip this record

        except Exception as e:
            print(f"⚠️ Exception fetching PR {repo}#{pr_number}: {e}")
            # Continue to next attempt

    # If all retries fail - log warning and skip
    print(f"❌ Failed to fetch PR {repo}#{pr_number} after {5} attempts - skipping record")
    return None


def write_record(record, outfile):
    """Thread-safe write of a single record"""
    with write_lock:
        outfile.write(json.dumps(record) + "\n")
        outfile.flush()  # Ensure immediate write to disk


def main():
    parser = argparse.ArgumentParser(description="Append PR metadata to JSONL file")
    parser.add_argument("--input_file", required=True, help="Input JSONL file path")
    parser.add_argument("--output_file", required=True, help="Output JSONL file path")
    parser.add_argument("--tokens_file", default="tokens.txt",
                       help="File containing GitHub tokens (one per line) (default: tokens.txt)")
    parser.add_argument("--max_workers", type=int, default=15,
                       help="Maximum number of worker threads (default: 15)")
    parser.add_argument("--batch_size", type=int, default=50,
                       help="Batch size for processing (default: 50)")

    args = parser.parse_args()

    # Read tokens from file
    with open(args.tokens_file, "r") as f:
        tokens = [line.strip() for line in f if line.strip()]

    if not tokens:
        raise ValueError(f"No tokens found in {args.tokens_file}")

    # Cycle through tokens in round-robin
    token_cycle = itertools.cycle(tokens)

    completed_count = 0
    skipped_count = 0

    print(f"📋 Starting streaming processing (fetching PR data + review comments)...")
    print(f"📂 Input: {args.input_file}")
    print(f"📂 Output: {args.output_file}")
    print(f"🔑 Tokens: {args.tokens_file} ({len(tokens)} tokens)")

    with open(args.input_file, "r") as infile, open(args.output_file, "w") as outfile:
        with ThreadPoolExecutor(max_workers=args.max_workers) as executor:
            futures = deque()

            # Stream records from input file
            for line_no, line in enumerate(infile, 1):
                try:
                    record = json.loads(line.strip())

                    # Submit task to executor
                    future = executor.submit(fetch_pr_info, record, token_cycle)
                    futures.append(future)

                    # Process completed futures when batch is full
                    while len(futures) >= args.batch_size:
                        # Wait for the oldest future to complete
                        future = futures.popleft()
                        try:
                            result = future.result()
                            if result is not None:  # Only write successful records
                                write_record(result, outfile)
                                completed_count += 1
                            else:
                                skipped_count += 1

                            # Progress update
                            if (completed_count + skipped_count) % 100 == 0:
                                print(f"✅ Processed {completed_count + skipped_count} records: {completed_count} completed, {skipped_count} skipped (current line: {line_no})")

                        except Exception as e:
                            print(f"❌ Unexpected error processing record: {e}")
                            skipped_count += 1

                except json.JSONDecodeError as e:
                    print(f"⚠️ Skipping invalid JSON on line {line_no}: {e}")
                    skipped_count += 1
                    continue
                except Exception as e:
                    print(f"⚠️ Error reading line {line_no}: {e}")
                    skipped_count += 1
                    continue

            # Process remaining futures
            print(f"🔄 Processing remaining {len(futures)} tasks...")
            while futures:
                future = futures.popleft()
                try:
                    result = future.result()
                    if result is not None:
                        write_record(result, outfile)
                        completed_count += 1
                    else:
                        skipped_count += 1

                    if (completed_count + skipped_count) % 10 == 0:
                        print(f"✅ Processed {completed_count + skipped_count} records: {completed_count} completed, {skipped_count} skipped (finishing up)")

                except Exception as e:
                    print(f"❌ Unexpected error processing final record: {e}")
                    skipped_count += 1

    print(f"🎉 Finished! Successfully processed {completed_count} records, skipped {skipped_count} → {args.output_file}")


if __name__ == "__main__":
    main()
