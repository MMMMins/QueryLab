from decimal import Decimal
from sqlalchemy import BigInteger, String, DECIMAL, Integer, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.models.base import Base


class ProductOption(Base):
    __tablename__ = "product_options"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("products.id"), nullable=False
    )
    option_name: Mapped[str] = mapped_column(String(50), nullable=False)
    option_value: Mapped[str] = mapped_column(String(100), nullable=False)
    additional_price: Mapped[Decimal] = mapped_column(
        DECIMAL(12, 2), nullable=False, default=Decimal("0.00")
    )
    stock: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    product: Mapped["Product"] = relationship(back_populates="options")
