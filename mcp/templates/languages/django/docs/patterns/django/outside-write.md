---
title: Write to an outside system - {{project}}
description: How {{project}} sends a write that must happen exactly once.
tags: [pattern, integration, outbox, retry]
---

# Pattern: Write to an outside system - {{project}}

**Use this when:** another system must receive something once, such as a payment or an
order.

| Step | What happens | Transaction |
| --- | --- | --- |
| 1. Save the intent | A row with a fixed reference and the full content | With the business change |
| 2. Claim it | A job takes the row with a lock and an expiry | Its own, short |
| 3. Send it | The call, with the reference and a timeout | None |
| 4. Save the result | Confirmed, refused or unknown | A new one |

## Key rules

- One reference for the life of the intent. A retry never makes a new one.
- **No answer is not a failure.** Mark it unknown. Look the reference up in the other
  system before you send again.
- Confirm only with proof from the other system, never from our own state.
- Refused work goes to a person. Do not send changed content under the same reference.
- Compare our confirmed rows with the other system regularly. The two lists must match.
