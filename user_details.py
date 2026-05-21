import os
import time
import json
import pathlib
import requests
from dotenv import load_dotenv

load_dotenv()

API_KEY = os.getenv("ANAKIN_API_KEY")
BASE_URL = "https://api.anakin.io/v1"

HEADERS = {
    "X-API-Key": API_KEY,
    "Content-Type": "application/json",
}


def submit_task(action_id: str, params: dict) -> str:
    resp = requests.post(
        f"{BASE_URL}/holocron/task",
        headers=HEADERS,
        json={"action_id": action_id, "params": params},
    )
    resp.raise_for_status()
    data = resp.json()
    return data.get("jobId") or data.get("job_id") or data.get("id")


def poll_job(job_id: str, interval: int = 3, max_attempts: int = 40):
    for attempt in range(max_attempts):
        resp = requests.get(f"{BASE_URL}/holocron/jobs/{job_id}", headers=HEADERS)
        resp.raise_for_status()
        data = resp.json()
        status = data.get("status")

        if status == "completed":
            for key in ("result", "data", "output", "response"):
                if key in data and data[key] is not None:
                    return data[key]
            return data
        elif status == "failed":
            raise RuntimeError(f"Job failed: {data.get('error')}")

        print(f"  [{attempt + 1}] status={status}, retrying in {interval}s...")
        time.sleep(interval)

    raise TimeoutError(f"Job {job_id} did not complete after {max_attempts} attempts")


def save_json(username: str, data):
    path = pathlib.Path(username) / "star.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=2, default=str)
    print(f"  Saved → {path}")


def print_user_details(details):
    if not isinstance(details, dict):
        print(json.dumps(details, indent=2, default=str))
        return

    fields = [
        ("login",            "Username"),
        ("name",             "Name"),
        ("bio",              "Bio"),
        ("company",          "Company"),
        ("location",         "Location"),
        ("email",            "Email"),
        ("blog",             "Website"),
        ("twitter_username", "Twitter"),
        ("public_repos",     "Public repos"),
        ("followers",        "Followers"),
        ("following",        "Following"),
        ("created_at",       "Member since"),
        ("html_url",         "Profile URL"),
    ]
    print(f"\n{'─' * 50}")
    for key, label in fields:
        val = details.get(key)
        if val:
            print(f"  {label:<14}: {val}")
    print(f"{'─' * 50}\n")


def main():
    if not API_KEY:
        raise SystemExit("Missing ANAKIN_API_KEY — copy .env.example to .env and set your key.")

    username = input("GitHub username: ").strip()
    if not username:
        raise SystemExit("Username cannot be empty.")

    cache_path = pathlib.Path(username) / "star.json"
    if cache_path.exists():
        print(f"Loading from cache: {cache_path}")
        with open(cache_path) as f:
            details = json.load(f)
    else:
        print(f"Fetching details for: {username}")
        job_id = submit_task("gh_user_details", {"username": username})
        print(f"  Job submitted: {job_id}")
        details = poll_job(job_id)
        save_json(username, details)

    print_user_details(details)


if __name__ == "__main__":
    main()
