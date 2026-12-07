# Cómo contribuir

## `main` y `dev` solo reciben cambios por Pull Request

Nadie hace commits ni sube directo a `main` o `dev`. Está impuesto en dos capas:

1. **GitHub (la que manda):** los rulesets "main protection" y "dev protection" exigen un PR y prohíben borrar la
   rama y el force-push, sin bypass (tampoco para administradores). Para cambiarlos: Settings → Rules → Rulesets.
2. **Local (avisa antes de llegar a GitHub):** los hooks de `.githooks/`.
   - `pre-commit` bloquea commits en `main` y `dev`.
   - `pre-push` bloquea subir a `refs/heads/main` o `refs/heads/dev` desde **cualquier** rama local, aunque su
     upstream sea `origin/dev`.
   - Se pueden saltar con `--no-verify`; por eso la protección real es la de GitHub.

## Configuración, una sola vez tras clonar

```bash
git config core.hooksPath .githooks
git config branch.autoSetupMerge simple   # una rama nueva no hereda origin/dev como upstream
```

El segundo ajuste evita la causa del incidente del 07/12/2026: una rama creada con `git switch -c x origin/dev`
tenía `origin/dev` como upstream y un "Sync"/"Push" del IDE subió sus commits directo a `dev`.

## Flujo

1. Crea tu rama desde `dev`: `git switch -c feat/lo-que-sea origin/dev` (o `fix/…`).
2. Súbela con su propio nombre: `git push -u origin feat/lo-que-sea`.
3. Abre un PR hacia `dev`. Para un release, un PR de `dev` a `main` (sube `version.py` y escribe
   `release-notes/<versión>.md` antes).
