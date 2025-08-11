import os
import sys
import time
import yaml
import requests
from datetime import datetime, timezone
from github import Github, GithubException

# =========================
# Config
# =========================
CORTEX_TOKEN = os.getenv("CORTEX_TOKEN", "<cortex-api-key>")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "<github-token>")
MONOREPO = os.getenv("MONOREPO", "<owner>/<repo>")  # example: my-org/cortex-monorepo
CORTEX_API_BASE = os.getenv("CORTEX_API_BASE", "https://api.getcortexapp.com/api/v1")
GITHUB_API_URL  = os.getenv("GITHUB_API_URL", "https://api.github.com")  # set to https://<ghe>/api/v3 for Enterprise

# Where to put files in the monorepo
DIR_CATALOG = ".cortex/catalog"   # catch-all for non-domain/non-team entities
DIR_DOMAINS = ".cortex/domain"
DIR_TEAMS   = ".cortex/team"

# Fail fast if config is missing
for name, val in [("CORTEX_TOKEN", CORTEX_TOKEN), ("GITHUB_TOKEN", GITHUB_TOKEN), ("MONOREPO", MONOREPO)]:
    if not val or val.startswith("<"):
        print(f"Please set {name}.")
        sys.exit(1)

# =========================
# Helpers
# =========================
def gh_get_default_branch(repo):
    try:
        return repo.default_branch
    except Exception as e:
        print("Could not detect default branch on repo. Falling back to 'main'.", e)
        return "main"

def cortex_headers():
    return {
        "Accept": "application/json",
        "Authorization": f"Bearer {CORTEX_TOKEN}",
    }

def fetch_all_entities():
    """
    Fetch all entities from Cortex.

    If your org has many entities and the API paginates, extend this to follow pagination.
    """
    url = f"{CORTEX_API_BASE}/catalog"
    resp = requests.get(url, headers=cortex_headers(), timeout=60)
    resp.raise_for_status()
    data = resp.json()
    return data.get("entities", [])

def fetch_entity_yaml(tag):
    """
    Get the OpenAPI YAML for a given entity tag.
    """
    url = f"{CORTEX_API_BASE}/catalog/{tag}/openapi?yaml=true"
    resp = requests.get(url, headers=cortex_headers(), timeout=60)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.text

def _normalize_type(val):
    if not isinstance(val, str):
        return None
    return val.strip().lower()

def detect_entity_kind(entity, parsed_yaml):
    """
    Return one of: 'domain', 'team', 'catalog'.

    Only 'domain' and 'team' are special. Everything else goes to 'catalog'.
    """
    info = (parsed_yaml or {}).get("info", {}) or {}
    yaml_type = _normalize_type(
        info.get("x-cortex-type")
        or info.get("x-cortex-entity-type")
        or (parsed_yaml or {}).get("x-cortex-type")
        or (parsed_yaml or {}).get("x-cortex-entity-type")
    )
    api_type = _normalize_type(
        entity.get("entityType") or entity.get("type") or entity.get("kind")
    )

    t = yaml_type or api_type
    if t == "domain":
        return "domain"
    if t == "team":
        return "team"
    return "catalog"

def target_dir_for_kind(kind):
    if kind == "domain":
        return DIR_DOMAINS
    if kind == "team":
        return DIR_TEAMS
    return DIR_CATALOG

def ensure_branch(repo, base_branch, new_branch):
    """
    Create a new branch from base_branch if it does not exist.
    """
    # If it already exists, return
    try:
        repo.get_branch(new_branch)
        return
    except GithubException:
        pass

    base_ref = repo.get_git_ref(f"heads/{base_branch}")
    repo.create_git_ref(ref=f"refs/heads/{new_branch}", sha=base_ref.object.sha)

def upsert_file(repo, branch, path, content_str, commit_message):
    """
    Create or update a file at path on branch.
    """
    try:
        existing = repo.get_contents(path, ref=branch)
        repo.update_file(
            path=path,
            message=commit_message,
            content=content_str,
            sha=existing.sha,
            branch=branch
        )
        action = "updated"
    except GithubException as ge:
        if ge.status == 404:
            repo.create_file(
                path=path,
                message=commit_message,
                content=content_str,
                branch=branch
            )
            action = "created"
        else:
            raise
    return action

# =========================
# Main
# =========================
def main():
    gh = Github(login_or_token=GITHUB_TOKEN, base_url=GITHUB_API_URL)
    print(f"Using MONOREPO={MONOREPO}")
    repo = gh.get_repo(MONOREPO)
    base_branch = gh_get_default_branch(repo)

    # timezone-aware timestamp to silence deprecation warning
    branch_suffix = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    work_branch = f"cortex-entity-descriptors-{branch_suffix}"

    ensure_branch(repo, base_branch, work_branch)

    entities = fetch_all_entities()
    if not entities:
        print("No entities returned from Cortex.")
        sys.exit(0)

    created = 0
    updated = 0
    skipped = 0
    errors  = 0

    for entity in entities:
        tag = entity.get("tag")
        if not tag:
            print("Skipping entity without tag.")
            skipped += 1
            continue

        # Pull YAML
        try:
            raw_yaml = fetch_entity_yaml(tag)
            if not raw_yaml:
                print(f"Skipping {tag}. No YAML returned.")
                skipped += 1
                continue
        except Exception as e:
            print(f"Failed to fetch YAML for {tag}: {e}")
            errors += 1
            continue

        # Parse to detect type and to confirm tag if present in YAML
        try:
            parsed = yaml.safe_load(raw_yaml) or {}
        except Exception as e:
            print(f"Invalid YAML for {tag}: {e}")
            errors += 1
            continue

        kind = detect_entity_kind(entity, parsed)
        target_dir = target_dir_for_kind(kind)

        # File name prefers info.x-cortex-tag when present, else API tag
        filename_tag = tag
        try:
            info = (parsed or {}).get("info", {}) or {}
            yaml_tag = info.get("x-cortex-tag")
            if isinstance(yaml_tag, str) and yaml_tag.strip():
                filename_tag = yaml_tag.strip()
        except Exception:
            pass

        rel_path = f"{target_dir}/{filename_tag}.yaml"

        # Helpful log
        src_type = (parsed.get("info", {}) or {}).get("x-cortex-type") or entity.get("entityType") or "unknown"
        if kind == "catalog":
            print(f"[route] {tag} -> {rel_path} (type={src_type})")

        try:
            action = upsert_file(
                repo=repo,
                branch=work_branch,
                path=rel_path,
                content_str=raw_yaml,
                commit_message=f"Add or update Cortex descriptor for {filename_tag}"
            )
            if action == "created":
                created += 1
            else:
                updated += 1
            print(f"{action.capitalize()}: {rel_path}")
        except Exception as e:
            print(f"Failed to write {rel_path}: {e}")
            errors += 1

        # Be gentle on API limits
        time.sleep(0.2)

    if created == 0 and updated == 0:
        print("Nothing to commit. Exiting without PR.")
        sys.exit(0)

    # Open a PR
    try:
        pr_title = "Add Cortex entity descriptors to monorepo"
        pr_body = (
            f"Created: {created}\n"
            f"Updated: {updated}\n"
            f"Skipped: {skipped}\n"
            f"Errors: {errors}\n\n"
            f"Files are organized by kind:\n"
            f"- Catalog (non-domain/non-team) -> {DIR_CATALOG}\n"
            f"- Domains                      -> {DIR_DOMAINS}\n"
            f"- Teams                        -> {DIR_TEAMS}\n"
        )
        repo.create_pull(
            title=pr_title,
            body=pr_body,
            base=base_branch,
            head=work_branch
        )
        print("Pull request opened.")
    except Exception as e:
        print(f"Created branch {work_branch} but failed to open PR: {e}")
        print("You can open a PR manually in GitHub.")

if __name__ == "__main__":
    main()
