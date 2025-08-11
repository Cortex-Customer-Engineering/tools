# Cortex Monorepo Maker

This script pulls all entities from your [Cortex](https://www.cortex.io) catalog, fetches their YAML definitions, and commits them into a **single monorepo** under a `.cortex/` folder structure.

## Folder Structure

- `.cortex/catalog/` → **Everything** that is not a domain or team (services, resources, infra, libraries, custom types, etc.)
- `.cortex/domain/` → Domains
- `.cortex/team/` → Teams

Each file is named after the entity’s `x-cortex-tag` (or `tag` from the API if that is missing).

## Features

- Organizes entities by kind automatically
- Creates or updates one YAML file per entity
- Works in a **single branch + PR** for all changes
- Supports public or private GitHub repos
- GitHub Enterprise support via `GITHUB_API_URL`

---

## Requirements

- Python **3.9+** (tested up to 3.13)
- Cortex API token with catalog read access
- GitHub token with **write** access to the target repo

Python dependencies:

```bash
PyGithub
PyYAML
requests
