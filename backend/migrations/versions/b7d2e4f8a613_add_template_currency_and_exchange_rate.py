"""add invoice_templates.currency, last_exchange_rate and invoices.exchange_rate

Revision ID: b7d2e4f8a613
Revises: a3c9e7d15b42
Create Date: 2026-12-01 13:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "b7d2e4f8a613"
down_revision: Union[str, Sequence[str], None] = "a3c9e7d15b42"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

currency = postgresql.ENUM("ARS", "USD", name="currency")


def upgrade() -> None:
    """Un modelo puede tener los precios en dólares; la factura sale igual en pesos.

    `currency` entra con server_default 'ARS', que es lo que eran todos los modelos hasta
    hoy. `last_exchange_rate` es solo la propuesta para la próxima emisión, y
    `invoices.exchange_rate` es la cotización con la que se convirtió una factura ya emitida
    (NULL si el modelo estaba en pesos). Ver `Currency` en `enums.py`.
    """
    currency.create(op.get_bind(), checkfirst=True)
    op.add_column(
        "invoice_templates",
        sa.Column(
            "currency",
            postgresql.ENUM("ARS", "USD", name="currency", create_type=False),
            server_default="ARS",
            nullable=False,
        ),
    )
    op.add_column(
        "invoice_templates",
        sa.Column("last_exchange_rate", sa.Numeric(precision=18, scale=4), nullable=True),
    )
    op.add_column(
        "invoices",
        sa.Column("exchange_rate", sa.Numeric(precision=18, scale=4), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("invoices", "exchange_rate")
    op.drop_column("invoice_templates", "last_exchange_rate")
    op.drop_column("invoice_templates", "currency")
    currency.drop(op.get_bind(), checkfirst=True)
