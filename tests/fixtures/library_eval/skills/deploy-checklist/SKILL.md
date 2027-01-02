---
name: deploy-checklist
description: "The checks to run before and after a production deploy: migrations applied, health checks green, error rate steady, and when to roll back."
---
# Deploy checklist

1. Confirm the migrations ran and the health checks pass.
2. Watch the error rate and latency for 15 minutes.
3. Roll back if either is worse than before the deploy.
