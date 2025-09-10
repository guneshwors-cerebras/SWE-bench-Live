import requests
from bs4 import BeautifulSoup
import re
import time
import csv

# Config
BASE_SIMPLE = "https://pypi.org/simple/"
OUTPUT_FILE = "pypi_github.csv"
REQUEST_DELAY = 0 #0.01  # seconds between requests (0.1 = 10/sec, keep polite)
TIMEOUT = 10

# Regex to extract owner/repo from GitHub URLs
GITHUB_RE = re.compile(r"github\.com/([^/]+/[^/#]+)")

def get_all_packages():
    print("Fetching package list from PyPI simple index...")
    resp = requests.get(BASE_SIMPLE, timeout=TIMEOUT)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    return [a.text.strip() for a in soup.find_all("a")]

def get_github_repo(package):
    url = f"https://pypi.org/pypi/{package}/json"
    try:
        resp = requests.get(url, timeout=TIMEOUT)
        resp.raise_for_status()
        info = resp.json()["info"]

        # Collect URLs
        urls = []
        if info.get("project_urls"):
            urls.extend(info["project_urls"].values())
        if info.get("home_page"):
            urls.append(info["home_page"])

        # Look for GitHub link
        for u in urls:
            if u and "github.com" in u.lower():
                m = GITHUB_RE.search(u)
                if m:
                    return m.group(1)
    except Exception as e:
        print(f"[WARN] {package}: {e}")
    return None

def main():
    packages = get_all_packages()
    print(f"Found {len(packages)} packages.")

    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["package", "github_repo"])

        for i, pkg in enumerate(packages, 1):
            repo = get_github_repo(pkg)
            if repo:
                writer.writerow([pkg, repo])
                print(f"[{i}/{len(packages)}] {pkg} → {repo}")
            else:
                print(f"[{i}/{len(packages)}] {pkg} → no GitHub repo found")
            time.sleep(REQUEST_DELAY)

    print(f"Done. Saved to {OUTPUT_FILE}")

if __name__ == "__main__":
    main()

