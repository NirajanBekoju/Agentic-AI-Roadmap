# Python SDK
Install with `pip install acme-payments`.

## Creating a charge
```python
import acme
acme.api_key = "sk_test_..."
charge = acme.charges.create(amount=2000, currency="usd", source="tok_visa")
print(charge.id, charge.status)
```
Amounts are in the smallest currency unit, so 2000 means 20.00 USD.

## Refunds
Call `acme.refunds.create(charge=charge.id)` to refund a charge in full, or pass `amount` for a partial refund.
