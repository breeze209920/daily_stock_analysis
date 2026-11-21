---
applyTo: "static/**,docs/deployment.md"
---

# Client Instructions

- The Web frontend (`apps/dsa-web`) and Electron desktop (`apps/dsa-desktop`) sources have been removed from this repository.
- Do not add new frontend or desktop build steps. Extend user-facing capabilities through the FastAPI backend.
- If a prebuilt Web bundle is placed under `static/`, verify that the API static hosting and `/docs` fallback still work.
