# Hermes Foundation migration references

The versioned execution package for the Woobe Hermes Foundation migration is
[`v1.0/Woobe-Hermes-Foundation-Migration-v1.0.zip`](v1.0/Woobe-Hermes-Foundation-Migration-v1.0.zip).
Its SHA-256 is:

```text
3c6893345bbba7ba1d2cab223419d9de8f64f57c87e8296fb0eb5c09e1eba8fc
```

This is the byte-for-byte archive supplied for WHF-001. Its internal
`SHA256SUMS` manifest passed, and `tools/validate.py` reported 52 unique
tickets, 14 waves, 11 linked specs, and a valid dependency order. That script
checks package structure only; it does not validate Woobe behavior, Hermes
compatibility, or the decisions in `specs/00-DECISOES.md`.

Use the archive as the normative v1.0 input for this migration. Keep its
proposals distinct from owner-ratified decisions. The current inventory is in
[`../HERMES_FOUNDATION_BASELINE.md`](../HERMES_FOUNDATION_BASELINE.md).
