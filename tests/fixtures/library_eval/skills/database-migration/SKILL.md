---
name: database-migration
description: "Change a database schema safely: write the migration, estimate lock times on big tables, keep a rollback path, and try it on a copy first."
---
# Database migration

1. Write the migration and its rollback.
2. Measure how long it locks a table the size of production.
3. Run both on a copy before production.
