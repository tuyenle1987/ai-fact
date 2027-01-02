---
name: security-review
description: "Look for security holes in a change: input validation, injection, secrets in code, missing auth checks and unsafe file paths."
---
# Security review

1. Follow every input from the request to where it is used.
2. Check each new route for an auth check.
3. Search the diff for keys and passwords.
