---
title: Django service pattern - {{project}}
description: How a write works in {{project}}, from the view to the commit.
tags: [pattern, service, django, transaction]
---

# Pattern: Django service - {{project}}

**Use this when:** a user, a job or a command changes data.

```python
def invoice_accept(*, actor: User, invoice_id: UUID) -> Invoice:
    require_role(actor, Role.ACCOUNTS)
    with transaction.atomic():
        invoice = invoices_for(actor).select_for_update(of=("self",)).get(id=invoice_id)
        if invoice.status != Invoice.Status.CHECKED:
            raise InvalidState("The invoice changed. Load the page again.")

        invoice.status = Invoice.Status.ACCEPTED
        invoice.full_clean()
        invoice.save()
        audit_record(actor=actor, action="invoice.accept", target=invoice)
        payment_queue(invoice)  # a saved row or job, in the same transaction
    return invoice
```

## Key rules

- Arguments are named. The first is the person or job that acts.
- Start from the selector for that person, so other data cannot be reached.
- Lock, then check the state. The page the user saw may be old.
- The change, its audit record and its follow-up work commit together.
- No network call inside. A job sends the work later and saves the answer in a new
  transaction.
