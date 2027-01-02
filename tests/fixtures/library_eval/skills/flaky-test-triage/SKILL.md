---
name: flaky-test-triage
description: "Find why a test passes and fails with no code change: timing, shared state, test order, time zones or the network."
---
# Flaky test triage

1. Run the test many times and count the failures.
2. Run it alone and in a random order.
3. Look for sleeps, clocks, shared files and network calls.
