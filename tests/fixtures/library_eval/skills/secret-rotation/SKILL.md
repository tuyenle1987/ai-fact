---
name: secret-rotation
description: "Rotate a leaked or expiring secret: issue a new key or password, update every service that uses it, then revoke the old one."
---
# Secret rotation

1. Issue the new secret.
2. Update every service and job that reads the old one.
3. Revoke the old one and check nothing still uses it.
