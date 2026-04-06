from sqlalchemy import BigInteger, String, DECIMAL, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship
from decimal import Decimal
from app.models.base import Base


class Seller(Base):
    __tablename__ = "sellers"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    business_number: Mapped[str] = mapped_column(String(20), nullable=False)
    region_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("seller_regions.id"), nullable=False
    )
    rating: Mapped[Decimal] = mapped_column(
        DECIMAL(3, 2), nullable=False, default=Decimal("0.00")
    )

    region: Mapped["SellerRegion"] = relationship(back_populates="sellers")
    products: Mapped[list["Product"]] = relationship(back_populates="seller")
