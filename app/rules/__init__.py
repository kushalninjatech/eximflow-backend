"""Deterministic trade-rule engines (ADR 0032): required documents, document checks, LC terms.

Pure code: no database, no network, no clock reads, no vendor SDKs. Services feed them data and
persist what they return. Same input, same output, always in the same order.
"""
