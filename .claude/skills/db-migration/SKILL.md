---
name: db-migration
description: Change the server database schema with an Alembic migration. Use when you add, rename or remove a model, column, index or constraint in server/src/pcserver/models.py.
---

# Database migration

1. Edit `server/src/pcserver/models.py`. Update `docs/data-model.md` if the meaning changes.
2. Generate the next revision against a fresh DB at head (from `server/`; `NNNN` = next number, for example `0002`):
   ```sh
   rm -f /tmp/pc-mig.db
   uv run python -c "from alembic import command; from pcserver.migrate import alembic_config as c; command.upgrade(c('sqlite:////tmp/pc-mig.db'), 'head'); command.revision(c('sqlite:////tmp/pc-mig.db'), message='add x', autogenerate=True, rev_id='NNNN')"
   ```
3. Read the new file in `migrations/versions/`. SQLite needs batch mode for column changes (`render_as_batch` is on). Add data moves by hand if needed.
4. `make -C server fmt test lint`. `test_migrations_match_models` fails when the models and migrations differ.
5. Commit the model, the migration and docs together. Never edit a committed migration: add a new one.
