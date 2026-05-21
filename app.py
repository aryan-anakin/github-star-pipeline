import json
import pathlib

import pandas as pd
import streamlit as st

from main import (
    API_KEY,
    extract_stargazers,
    fetch_one_page,
    fetch_user_details,
    load_json,
    save_json,
)

st.set_page_config(page_title="GitHub Reachout", page_icon="⭐", layout="wide")
st.title("⭐ GitHub Reachout")
st.caption("Powered by Anakin Wire — `gh_repo_stargazers` + `gh_user_details`")

if not API_KEY:
    st.error("Missing `ANAKIN_API_KEY`. Copy `.env.example` → `.env` and set your key.")
    st.stop()


# ── Sidebar: settings ─────────────────────────────────────────────────────────

with st.sidebar:
    st.header("Repo")
    owner = st.text_input("Owner", "Integuru-AI")
    repo  = st.text_input("Repo",  "Integuru")

    st.header("Pagination")
    per_page   = st.number_input("Per page",   1,    100,    100)
    start_page = st.number_input("Start page", 1,    100000, 1)
    max_pages  = st.number_input("Max pages",  1,    100000, 10)

    st.divider()
    if st.button("🗑  Delete cache for this owner", type="secondary"):
        for fname in ("star.json", "user.json", "user_failed.json"):
            p = pathlib.Path(owner) / fname
            if p.exists():
                p.unlink()
        st.success(f"Cleared cache for {owner}/")
        st.rerun()


# ── Top metrics ───────────────────────────────────────────────────────────────

stars = load_json(owner, "star.json") or []
users = load_json(owner, "user.json") or []
failed = load_json(owner, "user_failed.json") or []

c1, c2, c3, c4 = st.columns(4)
c1.metric("Stargazers cached", len(stars))
c2.metric("User details cached", len(users))
c3.metric("Remaining", max(0, len(stars) - len(users)))
c4.metric("Failed", len(failed))


# ── Tabs ──────────────────────────────────────────────────────────────────────

tab_fetch, tab_stars, tab_users, tab_failed = st.tabs(
    ["🔄 Fetch", "⭐ Stargazers", "👤 User Details", "⚠ Failed"]
)


def _user_logins(stargazers):
    return [
        s.get("login") for s in stargazers
        if isinstance(s, dict) and s.get("login")
    ]


# ── Tab: Fetch ────────────────────────────────────────────────────────────────

with tab_fetch:
    col_a, col_b = st.columns(2)

    # ---- Step 1: stargazers ----
    with col_a:
        st.subheader("Step 1 — Stargazers")
        st.write(f"Will fetch from `{owner}/{repo}` and save to `{owner}/star.json`")

        if st.button("Fetch stargazers", type="primary", use_container_width=True):
            existing = load_json(owner, "star.json") or []
            pages_done = len(existing) // per_page
            page = max(int(start_page), pages_done + 1)

            if pages_done > 0:
                st.info(f"Resuming from page {page} ({len(existing)} cached).")

            progress = st.progress(0.0)
            status   = st.empty()
            log      = st.container(height=200)

            for i in range(int(max_pages)):
                status.text(f"Page {page} — total so far: {len(existing)}")
                try:
                    batch = fetch_one_page(owner, repo, int(per_page), page)
                except Exception as e:
                    log.error(f"page {page} failed: {e}")
                    break

                if not batch:
                    log.success(f"Page {page}: 0 users — reached end.")
                    break

                existing.extend(batch)
                save_json(owner, "star.json", existing)
                log.write(f"page {page}: +{len(batch)} (total {len(existing)})")
                progress.progress((i + 1) / int(max_pages))

                if len(batch) < int(per_page):
                    log.success(f"Last page reached at {page}.")
                    break

                page += 1

            st.success(f"Done. {len(existing)} stargazers in `{owner}/star.json`")
            st.rerun()

    # ---- Step 2: user details ----
    with col_b:
        st.subheader("Step 2 — User details")
        st.write(f"Loops every stargazer login through `gh_user_details`.")

        logins = _user_logins(stars)
        existing_user_logins = {
            u.get("login") for u in users
            if isinstance(u, dict) and u.get("login")
        }
        remaining = [l for l in logins if l not in existing_user_logins]

        st.write(f"**{len(remaining)}** users remaining to fetch.")

        limit = st.number_input(
            "How many to fetch in this run?",
            min_value=1, max_value=max(1, len(remaining) or 1),
            value=min(50, len(remaining) or 1),
            key="user_limit",
        )

        if st.button(
            "Fetch user details",
            type="primary",
            use_container_width=True,
            disabled=not remaining,
        ):
            user_list = list(users)
            failed_list = list(failed)
            failed_logins = {f.get("login") for f in failed_list if isinstance(f, dict)}
            to_fetch = remaining[: int(limit)]

            progress = st.progress(0.0)
            status   = st.empty()
            log      = st.container(height=300)

            for i, username in enumerate(to_fetch, 1):
                status.text(f"[{i}/{len(to_fetch)}] {username}")
                try:
                    details = fetch_user_details(username)
                    user_list.append(details)
                    save_json(owner, "user.json", user_list)
                    log.write(f"✓ {username}")
                except Exception as e:
                    log.error(f"✗ {username}: {e}")
                    failed_list.append({"login": username, "error": str(e)})
                    failed_logins.add(username)
                    save_json(owner, "user_failed.json", failed_list)

                progress.progress(i / len(to_fetch))

            st.success(f"Done. {len(user_list)} users saved.")
            st.rerun()


# ── Tab: Stargazers ───────────────────────────────────────────────────────────

with tab_stars:
    if not stars:
        st.info("No stargazers cached yet. Use the Fetch tab.")
    else:
        st.subheader(f"{len(stars)} stargazers")
        df = pd.json_normalize(stars)
        cols_pref = [c for c in ("login", "id", "type", "html_url", "avatar_url") if c in df.columns]
        st.dataframe(df[cols_pref] if cols_pref else df, use_container_width=True, height=500)
        st.download_button(
            "⬇ Download star.json",
            data=json.dumps(stars, indent=2),
            file_name=f"{owner}_star.json",
            mime="application/json",
        )


# ── Tab: User Details ─────────────────────────────────────────────────────────

with tab_users:
    if not users:
        st.info("No user details fetched yet. Use the Fetch tab.")
    else:
        st.subheader(f"{len(users)} users")
        df = pd.json_normalize(users)
        cols_pref = [
            c for c in (
                "login", "name", "company", "location", "email",
                "blog", "public_repos", "followers", "following", "html_url",
            ) if c in df.columns
        ]
        st.dataframe(df[cols_pref] if cols_pref else df, use_container_width=True, height=500)

        with st.expander("Raw JSON (first 5)"):
            st.json(users[:5])

        st.download_button(
            "⬇ Download user.json",
            data=json.dumps(users, indent=2),
            file_name=f"{owner}_user.json",
            mime="application/json",
        )


# ── Tab: Failed ───────────────────────────────────────────────────────────────

with tab_failed:
    if not failed:
        st.success("No failed users.")
    else:
        st.subheader(f"{len(failed)} failed")
        df = pd.json_normalize(failed)
        st.dataframe(df, use_container_width=True)
        if st.button("Retry failed", type="primary"):
            failed_logins = [f.get("login") for f in failed if isinstance(f, dict) and f.get("login")]
            user_list = list(users)
            still_failed = []

            progress = st.progress(0.0)
            log = st.container(height=200)

            for i, username in enumerate(failed_logins, 1):
                try:
                    details = fetch_user_details(username)
                    user_list.append(details)
                    save_json(owner, "user.json", user_list)
                    log.write(f"✓ {username}")
                except Exception as e:
                    log.error(f"✗ {username}: {e}")
                    still_failed.append({"login": username, "error": str(e)})
                progress.progress(i / len(failed_logins))

            save_json(owner, "user_failed.json", still_failed)
            st.rerun()
