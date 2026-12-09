"""Plain data objects returned by the service modules."""

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class Customer:
    id: int
    name: str
    email: Optional[str]
    notes: Optional[str]
    created_at: str

    @classmethod
    def from_row(cls, row):
        return cls(
            id=row["id"],
            name=row["name"],
            email=row["email"],
            notes=row["notes"],
            created_at=row["created_at"],
        )

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "email": self.email,
            "notes": self.notes,
            "created_at": self.created_at,
        }


@dataclass
class LineItem:
    description: str
    quantity: int
    unit_price_cents: int
    position: int = 0

    @property
    def total_cents(self):
        return self.quantity * self.unit_price_cents

    def to_dict(self):
        return {
            "description": self.description,
            "quantity": self.quantity,
            "unit_price_cents": self.unit_price_cents,
            "total_cents": self.total_cents,
        }


@dataclass
class Invoice:
    id: int
    number: str
    customer_id: int
    status: str
    currency: str
    tax_bps: int
    notes: Optional[str]
    created_at: str
    issued_at: Optional[str]
    voided_at: Optional[str]
    lines: List[LineItem] = field(default_factory=list)
    paid_cents: int = 0

    @property
    def subtotal_cents(self):
        return sum(line.total_cents for line in self.lines)

    @property
    def tax_cents(self):
        # imported here to keep models free of service-module imports
        from ledgerly.money import apply_bps

        return apply_bps(self.subtotal_cents, self.tax_bps)

    @property
    def total_cents(self):
        return self.subtotal_cents + self.tax_cents

    @property
    def balance_cents(self):
        if self.status == "void":
            return 0
        return self.total_cents - self.paid_cents

    def to_dict(self):
        return {
            "id": self.id,
            "number": self.number,
            "customer_id": self.customer_id,
            "status": self.status,
            "currency": self.currency,
            "tax_bps": self.tax_bps,
            "notes": self.notes,
            "created_at": self.created_at,
            "issued_at": self.issued_at,
            "voided_at": self.voided_at,
            "lines": [line.to_dict() for line in self.lines],
            "subtotal_cents": self.subtotal_cents,
            "tax_cents": self.tax_cents,
            "total_cents": self.total_cents,
            "paid_cents": self.paid_cents,
            "balance_cents": self.balance_cents,
        }


@dataclass
class Payment:
    id: int
    invoice_id: int
    amount_cents: int
    method: str
    reference: Optional[str]
    received_at: str

    @classmethod
    def from_row(cls, row):
        return cls(
            id=row["id"],
            invoice_id=row["invoice_id"],
            amount_cents=row["amount_cents"],
            method=row["method"],
            reference=row["reference"],
            received_at=row["received_at"],
        )

    def to_dict(self):
        return {
            "id": self.id,
            "invoice_id": self.invoice_id,
            "amount_cents": self.amount_cents,
            "method": self.method,
            "reference": self.reference,
            "received_at": self.received_at,
        }


@dataclass
class ApiKey:
    id: int
    prefix: str
    name: str
    role: str
    created_at: str
    last_used_at: Optional[str]
    revoked_at: Optional[str]

    @classmethod
    def from_row(cls, row):
        return cls(
            id=row["id"],
            prefix=row["prefix"],
            name=row["name"],
            role=row["role"],
            created_at=row["created_at"],
            last_used_at=row["last_used_at"],
            revoked_at=row["revoked_at"],
        )

    @property
    def actor(self):
        """How this key shows up in the audit log."""
        return "key:%s" % self.prefix

    def to_dict(self):
        return {
            "prefix": self.prefix,
            "name": self.name,
            "role": self.role,
            "created_at": self.created_at,
            "last_used_at": self.last_used_at,
            "revoked_at": self.revoked_at,
        }
