import os
import sys
import time
import json
import pathlib
import requests
from dotenv import load_dotenv

load_dotenv()

API_KEY = os.getenv("ANAKIN_API_KEY")
BASE_URL = "https://api.anakin.io/v1"
REQUEST_TIMEOUT = 30  # seconds

HEADERS = {
    "X-API-Key": API_KEY,
    "Content-Type": "application/json",
}

# Retriable HTTP statuses (rate-limit + transient server errors)
RETRY_STATUSES = {429, 500, 502, 503, 504}


# ── HTTP with retry / backoff ────────────────────────────────────────────────

def http_request(method: str, url: str, **kwargs):
    kwargs.setdefault("timeout", REQUEST_TIMEOUT)
    max_attempts = 5
    base_delay = 1.0

    for attempt in range(1, max_attempts + 1):
        try:
            resp = requests.request(method, url, **kwargs)
        except (requests.ConnectionError, requests.Timeout) as e:
            if attempt == max_attempts:
                raise RuntimeError(f"Network error after {max_attempts} attempts: {e}")
            delay = min(30, base_delay * (2 ** (attempt - 1)))
            print(f"    network error ({type(e).__name__}), retrying in {delay:.0f}s...")
            time.sleep(delay)
            continue

        if resp.status_code in RETRY_STATUSES and attempt < max_attempts:
            retry_after = resp.headers.get("Retry-After")
            delay = float(retry_after) if retry_after else min(30, base_delay * (2 ** (attempt - 1)))
            print(f"    HTTP {resp.status_code}, retrying in {delay:.0f}s...")
            time.sleep(delay)
            continue

        return resp

    return resp


# ── API helpers ──────────────────────────────────────────────────────────────

def submit_task(action_id: str, params: dict) -> str:
    resp = http_request(
        "POST",
        f"{BASE_URL}/holocron/task",
        headers=HEADERS,
        json={"action_id": action_id, "params": params},
    )
    if not resp.ok:
        raise RuntimeError(f"submit_task failed: HTTP {resp.status_code} — {resp.text[:200]}")
    try:
        data = resp.json()
    except ValueError:
        raise RuntimeError(f"submit_task: non-JSON response: {resp.text[:200]}")
    job_id = data.get("jobId") or data.get("job_id") or data.get("id")
    if not job_id:
        raise RuntimeError(f"submit_task: no job id in response: {data}")
    return job_id


def poll_job(job_id: str, interval: int = 3, max_attempts: int = 40):
    for attempt in range(max_attempts):
        resp = http_request("GET", f"{BASE_URL}/holocron/jobs/{job_id}", headers=HEADERS)
        if not resp.ok:
            raise RuntimeError(f"poll_job HTTP {resp.status_code}: {resp.text[:200]}")
        try:
            data = resp.json()
        except ValueError:
            raise RuntimeError(f"poll_job non-JSON response: {resp.text[:200]}")

        status = data.get("status")

        if status == "completed":
            for key in ("result", "data", "output", "response"):
                if key in data and data[key] is not None:
                    return data[key]
            return data
        elif status == "failed":
            err = data.get("error", "no error detail")
            raise RuntimeError(f"Job failed: {err}")

        print(f"    [{attempt + 1}] status={status}, retrying in {interval}s...")
        time.sleep(interval)

    raise TimeoutError(f"Job {job_id} did not complete after {max_attempts} attempts")


# ── Storage ───────────────────────────────────────────────────────────────────

def save_json(folder: str, filename: str, data):
    path = pathlib.Path(folder) / filename
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            json.dump(data, f, indent=2, default=str)
    except OSError as e:
        print(f"  ⚠  Could not save {path}: {e}")


def load_json(folder: str, filename: str):
    path = pathlib.Path(folder) / filename
    if not path.exists():
        return None
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"  ⚠  Could not read {path} ({e}); treating as empty.")
        return None


# ── Step 1: Stargazers ────────────────────────────────────────────────────────

def extract_stargazers(result) -> list:
    if isinstance(result, list):
        return result
    if isinstance(result, dict):
        for key in ("stargazers", "users", "items", "results"):
            val = result.get(key)
            if isinstance(val, list):
                return val
        nested = result.get("data")
        if isinstance(nested, dict):
            return extract_stargazers(nested)
        if isinstance(nested, list):
            return nested
    return []


def fetch_one_page(owner: str, repo: str, per_page: int, page: int) -> list:
    job_id = submit_task("gh_repo_stargazers", {
        "owner": owner,
        "repo": repo,
        "per_page": per_page,
        "page": page,
        "include_starred_at": False,
    })
    print(f"    page {page} → job {job_id}")
    result = poll_job(job_id)
    return extract_stargazers(result)


def fetch_stargazers(owner: str, repo: str, per_page: int = 100,
                     start_page: int = 1, max_pages: int = 10000) -> list:
    existing = load_json(owner, "star.json") or []
    if not isinstance(existing, list):
        existing = []

    # Resume: skip pages we've already completed.
    # Each completed page added `per_page` entries except possibly the last.
    pages_done = len(existing) // per_page
    page = max(start_page, pages_done + 1)
    if pages_done > 0:
        print(f"Step 1 — Resuming pagination at page {page} "
              f"({len(existing)} stargazers already cached)")
    else:
        print(f"Step 1 — Fetching stargazers for {owner}/{repo} "
              f"(per_page={per_page}, starting at page {page})")

    pages_fetched = 0
    try:
        while pages_fetched < max_pages:
            try:
                batch = fetch_one_page(owner, repo, per_page, page)
            except (RuntimeError, TimeoutError) as e:
                print(f"    ✗ page {page} failed: {e}. Stopping pagination.")
                break

            if not batch:
                print(f"    page {page} returned 0 users — reached end.")
                break

            existing.extend(batch)
            save_json(owner, "star.json", existing)
            print(f"    +{len(batch)} (total {len(existing)})")

            if len(batch) < per_page:
                print(f"    last page reached (returned {len(batch)} < {per_page}).")
                break

            page += 1
            pages_fetched += 1

    except KeyboardInterrupt:
        save_json(owner, "star.json", existing)
        print(f"\n  ⏸  Interrupted at page {page}. Saved {len(existing)} stargazers.")
        print(f"  Re-run the script to resume pagination.")
        raise SystemExit(0)

    print(f"  Saved → {owner}/star.json ({len(existing)} users total)")
    return existing


# ── Step 2: User details (all appended to {owner}/user.json) ──────────────────

def fetch_user_details(username: str) -> dict:
    job_id = submit_task("gh_user_details", {"username": username})
    print(f"  [{username}] job submitted: {job_id}")
    return poll_job(job_id)


def fetch_all_user_details(owner: str, logins: list):
    existing = load_json(owner, "user.json") or []
    if not isinstance(existing, list):
        print(f"  ⚠  {owner}/user.json was not a list; starting fresh.")
        existing = []

    existing_logins = {
        u.get("login") for u in existing
        if isinstance(u, dict) and u.get("login")
    }
    remaining = [l for l in logins if l not in existing_logins]
    print(f"  {len(existing_logins)} already done, {len(remaining)} remaining.\n")

    user_file = pathlib.Path(owner) / "user.json"
    failed = []

    try:
        for i, username in enumerate(logins, 1):
            if username in existing_logins:
                print(f"  [{i}/{len(logins)}] {username} — cached, skipping")
                continue

            print(f"  [{i}/{len(logins)}] {username}")
            try:
                details = fetch_user_details(username)
            except (RuntimeError, TimeoutError) as e:
                print(f"    ✗ skipped ({e})")
                failed.append({"login": username, "error": str(e)})
                continue
            except Exception as e:
                print(f"    ✗ unexpected error ({type(e).__name__}: {e})")
                failed.append({"login": username, "error": f"{type(e).__name__}: {e}"})
                continue

            existing.append(details)
            existing_logins.add(username)
            save_json(owner, "user.json", existing)
            print(f"    appended to {user_file}")

    except KeyboardInterrupt:
        save_json(owner, "user.json", existing)
        done = len(existing_logins)
        print(f"\n\n  ⏸  Interrupted. Progress saved: {done}/{len(logins)} users in {user_file}")
        print(f"  Re-run the script to resume from user #{done + 1}.")
        raise SystemExit(0)

    if failed:
        save_json(owner, "user_failed.json", failed)
        print(f"\n  {len(failed)} user(s) failed → logged in {owner}/user_failed.json")

    return existing


# ── Input helpers ─────────────────────────────────────────────────────────────

def prompt_int(prompt: str, default: int) -> int:
    raw = input(prompt).strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        print(f"  ⚠  '{raw}' is not a number, using default {default}.")
        return default


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    if not API_KEY:
        raise SystemExit("Missing ANAKIN_API_KEY — copy .env.example to .env and set your key.")

    try:
        owner      = input("Repo owner   [Integuru-AI]: ").strip() or "Integuru-AI"
        repo       = input("Repo name    [Integuru]:    ").strip() or "Integuru"
        per_page   = prompt_int("Per page     [100]:         ", 100)
        start_page = prompt_int("Start page   [1]:           ", 1)
        max_pages  = prompt_int("Max pages    [10000]:       ", 10000)
    except (KeyboardInterrupt, EOFError):
        print("\n  Cancelled.")
        raise SystemExit(0)

    try:
        stargazers = fetch_stargazers(
            owner, repo,
            per_page=per_page,
            start_page=start_page,
            max_pages=max_pages,
        )
    except (RuntimeError, TimeoutError) as e:
        print(f"\n  ✗ Could not fetch stargazers: {e}")
        raise SystemExit(1)
    except KeyboardInterrupt:
        print("\n  Cancelled.")
        raise SystemExit(0)

    if not stargazers:
        print("No stargazers found.")
        return

    logins = [u.get("login") if isinstance(u, dict) else str(u) for u in stargazers]
    logins = [l for l in logins if l]
    print(f"\n  {len(logins)} stargazers found.\n")

    print(f"Step 2 — Fetching user details into {owner}/user.json")
    print(f"{'─' * 50}")
    users = fetch_all_user_details(owner, logins)

    print(f"\n{'─' * 50}")
    print(f"Done. {len(users)} users saved in {owner}/user.json")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        print(f"\n  ✗ Fatal: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
