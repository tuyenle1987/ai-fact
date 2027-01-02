---
name: ci-build-fix
description: "Fix a red CI build: read the failing job's log, rerun the step locally, and fix the config, cache or tool version that broke it."
---
# Ci build fix

1. Read the log of the first failing job.
2. Run the same step on your machine.
3. Fix what broke and rerun the pipeline.
